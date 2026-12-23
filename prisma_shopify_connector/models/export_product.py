from odoo import _, api, models
from odoo.tools import plaintext2html

from ..lib import queries as Q
from .shopify_job import JobError

DEFAULT_OPTION = ('Title', 'Default Title')


class ShopifyProductExport(models.AbstractModel):
    _name = 'shopify.product.export'
    _description = 'Shopify product export'

    def _option_lines(self, template):
        return template.attribute_line_ids.filtered(lambda l: l.attribute_id.create_variant != 'no_variant')

    def _variant_options(self, product, lines):
        values = []
        for line in lines:
            ptav = product.product_template_attribute_value_ids.filtered(lambda v: v.attribute_line_id == line)[:1]
            if ptav:
                values.append({'optionName': line.attribute_id.name, 'name': ptav.product_attribute_value_id.name})
        return values

    def _inventory_item(self, product):
        item = {
            'tracked': bool(product.is_storable),
            'requiresShipping': product.type != 'service',
            'cost': round(product.standard_price, 2),
        }
        if product.weight:
            item['measurement'] = {'weight': {'value': product.weight, 'unit': 'KILOGRAMS'}}
        return item

    def _product_input(self, template, status, store=None):
        lines = self._option_lines(template)
        variants = template.product_variant_ids
        product_input = {
            'title': template.name,
            'status': status,
            'descriptionHtml': plaintext2html(template.description_sale) if template.description_sale else '',
        }
        if store:
            product_input['vendor'] = store.export_vendor or store.company_id.name
            if store.export_type_from_category and template.categ_id:
                product_input['productType'] = template.categ_id.name
        variant_inputs = []
        if lines:
            options = []
            for line in lines:
                used = variants.product_template_attribute_value_ids.filtered(
                    lambda v: v.attribute_line_id == line).product_attribute_value_id
                options.append({'name': line.attribute_id.name, 'values': [{'name': v.name} for v in used]})
            product_input['productOptions'] = options
        else:
            product_input['productOptions'] = [{'name': DEFAULT_OPTION[0], 'values': [{'name': DEFAULT_OPTION[1]}]}]
        for product in variants:
            option_values = self._variant_options(product, lines) if lines else \
                [{'optionName': DEFAULT_OPTION[0], 'name': DEFAULT_OPTION[1]}]
            vin = {
                'optionValues': option_values,
                'price': round(product.lst_price, 2),
                'inventoryItem': self._inventory_item(product),
            }
            if product.default_code:
                vin['sku'] = product.default_code
            if product.barcode:
                vin['barcode'] = product.barcode
            variant_inputs.append(vin)
        product_input['variants'] = variant_inputs
        return product_input

    @api.model
    def export_templates(self, store, templates, status=None, update_existing=True):
        """Create new Shopify products, or update linked ones. Returns (created, updated)."""
        status = status or store.export_status
        client = store._client()
        created = updated = 0
        for template in templates:
            binding = template.shopify_binding_ids.filtered(lambda b: b.store_id == store)[:1]
            if binding:
                if update_existing:
                    self._update(client, store, binding)
                    updated += 1
                continue
            result = client.mutate(Q.PRODUCT_SET, {'input': self._product_input(template, status, store)}, 'productSet')
            node = result.get('product') or {}
            if not node.get('id'):
                raise JobError(_('Shopify did not return the new product for %s.', template.name), kind='rejected')
            self._link(store, template, node)
            created += 1
        return created, updated

    def _link(self, store, template, node):
        binding = self.env['shopify.product.binding'].create({
            'store_id': store.id, 'product_tmpl_id': template.id, 'shopify_id': node['id'],
            'shopify_status': node.get('status'),
        })
        lines = self._option_lines(template)
        for vnode in (node.get('variants') or {}).get('nodes') or []:
            wanted = {(o['name'], o['value']) for o in vnode.get('selectedOptions') or [] if
                      (o['name'], o['value']) != DEFAULT_OPTION}
            match = self.env['product.product']
            for product in template.product_variant_ids:
                have = {(v['optionName'], v['name']) for v in self._variant_options(product, lines)}
                if have == wanted:
                    match = product
                    break
            if not match:
                continue
            self.env['shopify.variant.binding'].create({
                'store_id': store.id, 'product_binding_id': binding.id, 'product_id': match.id,
                'shopify_id': vnode['id'], 'inventory_item_id': (vnode.get('inventoryItem') or {}).get('id'),
                'sku': vnode.get('sku'), 'barcode': vnode.get('barcode'), 'price': match.lst_price,
                'requires_shipping': match.type != 'service', 'tracked': bool(match.is_storable),
            })
        return binding

    def _update(self, client, store, binding):
        variants = []
        for vb in binding.variant_ids:
            product = vb.product_id
            entry = {'id': vb.shopify_id, 'price': round(product.lst_price, 2),
                     'inventoryItem': {'cost': round(product.standard_price, 2)}}
            if product.default_code:
                entry['inventoryItem']['sku'] = product.default_code
            if product.barcode:
                entry['barcode'] = product.barcode
            variants.append(entry)
        if not variants:
            return
        client.mutate(Q.VARIANTS_BULK_UPDATE, {'productId': binding.shopify_id, 'variants': variants},
                      'productVariantsBulkUpdate')
        for vb in binding.variant_ids:
            vb.write({'price': vb.product_id.lst_price, 'sku': vb.product_id.default_code,
                      'barcode': vb.product_id.barcode})

    @api.model
    def export_prices(self, store, bindings=None):
        """Send prices from the store pricelist (and compare-at prices) for linked variants.

        Only prices that differ from what was last sent are sent. Returns the number of variants updated.
        """
        if not store.price_pricelist_id:
            raise JobError(_('Choose a price list for Shopify prices on the store first.'), kind='config')
        client = store._client()
        bindings = bindings or self.env['shopify.product.binding'].search([('store_id', '=', store.id)])
        sent = 0
        for binding in bindings:
            variants = []
            for vb in binding.variant_ids:
                product = vb.product_id
                price = round(store.price_pricelist_id._get_product_price(product, 1.0), 2)
                compare = 0.0
                if store.compare_pricelist_id:
                    compare = round(store.compare_pricelist_id._get_product_price(product, 1.0), 2)
                    if compare <= price:
                        compare = 0.0
                if abs(price - vb.price) < 0.005 and abs(compare - vb.compare_at_price) < 0.005:
                    continue
                variants.append((vb, price, compare))
            if not variants:
                continue
            payload = [{'id': vb.shopify_id, 'price': price, 'compareAtPrice': compare or None}
                       for vb, price, compare in variants]
            client.mutate(Q.VARIANTS_BULK_UPDATE, {'productId': binding.shopify_id, 'variants': payload},
                          'productVariantsBulkUpdate')
            for vb, price, compare in variants:
                vb.write({'price': price, 'compare_at_price': compare})
            sent += len(variants)
        return sent
