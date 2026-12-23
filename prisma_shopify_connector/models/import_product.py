import base64
import hashlib
import json
import logging

import requests

from odoo import _, api, fields, models

from ..lib import queries as Q
from ..lib.client import make_gid
from .shopify_job import JobError

_logger = logging.getLogger(__name__)

WEIGHT_TO_KG = {'GRAMS': 0.001, 'KILOGRAMS': 1.0, 'OUNCES': 0.028349523125, 'POUNDS': 0.45359237}
DEFAULT_OPTION = ('Title', 'Default Title')


def _float(value):
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _metafields(node):
    out = {}
    for mf in ((node.get('metafields') or {}).get('nodes') or []):
        out[f"{mf['namespace']}.{mf['key']}"] = mf.get('value')
    return out


def _real_options(node):
    """Options that create variants, leaving out Shopify's placeholder 'Title / Default Title'."""
    options = []
    for opt in sorted(node.get('options') or [], key=lambda o: o.get('position') or 0):
        values = [v['name'] for v in opt.get('optionValues') or []]
        if opt.get('name') == DEFAULT_OPTION[0] and values in ([], [DEFAULT_OPTION[1]]):
            continue
        options.append((opt['name'], values))
    return options


class ShopifyProductImport(models.AbstractModel):
    _name = 'shopify.product.import'
    _description = 'Shopify product import'

    # ------------------------------------------------------------------ queue
    @api.model
    def queue_products(self, store, since=None):
        """Read products changed since the last run and queue one job each."""
        store.ensure_one()
        started = fields.Datetime.now()
        since = since or store.last_product_sync
        query = f"updated_at:>='{since.strftime('%Y-%m-%dT%H:%M:%SZ')}'" if since else None
        variables = {'query': query, 'metafieldKeys': store._metafield_keys()}
        count = 0
        Job = self.env['shopify.job']
        for node in store._client().paginate(Q.PRODUCTS, variables, ['products']):
            Job.enqueue(store, 'product', node['id'], payload=node, reference=node.get('title'))
            count += 1
        store.last_product_sync = started
        return count

    @api.model
    def _process_job(self, job):
        store = job.store_id
        node = job.payload_data() or self._fetch(store, job.shopify_id)
        if not node:
            return self._gone(store, job.shopify_id)
        binding, changes = self._import_node(store, node)
        job.link_record(binding.product_tmpl_id)
        return '; '.join(changes) if changes else _('No change')

    def _gone(self, store, shopify_id):
        binding = self.env['shopify.product.binding'].search(
            [('store_id', '=', store.id), ('shopify_id', '=', shopify_id)], limit=1)
        if not binding:
            return _('The product no longer exists in Shopify.')
        binding.shopify_status = 'ARCHIVED'
        if store.archive_deleted and binding.product_tmpl_id.active:
            binding.product_tmpl_id.active = False
            return _('Deleted in Shopify: %s archived in Odoo.', binding.product_tmpl_id.name)
        return _('Deleted in Shopify; the Odoo product is kept.')

    @api.model
    def sync_one(self, store, shopify_id):
        node = self._fetch(store, shopify_id)
        if not node:
            raise JobError(_('The product no longer exists in Shopify.'), kind='rejected')
        _binding, changes = self._import_node(store, node, force=True)
        return changes

    def _fetch(self, store, shopify_id):
        data = store._client().execute(Q.PRODUCT, {'id': make_gid('Product', shopify_id),
                                                   'metafieldKeys': store._metafield_keys()})
        return data.get('product')

    def _all_variants(self, store, node):
        conn = node.get('variants') or {}
        variants = list(conn.get('nodes') or [])
        info = conn.get('pageInfo') or {}
        cursor = info.get('endCursor')
        while info.get('hasNextPage'):
            data = store._client().execute(Q.PRODUCT_VARIANTS_PAGE, {
                'id': node['id'], 'after': cursor, 'metafieldKeys': store._metafield_keys()})
            conn = ((data.get('product') or {}).get('variants')) or {}
            variants += conn.get('nodes') or []
            info = conn.get('pageInfo') or {}
            cursor = info.get('endCursor')
        return variants

    # ------------------------------------------------------------------ import
    @api.model
    def _import_node(self, store, node, force=False):
        """Create or update the Odoo product for one Shopify product node.

        Returns (product binding, list of human readable changes).
        """
        variants = self._all_variants(store, node)
        digest = hashlib.sha1(json.dumps([node, variants], sort_keys=True, default=str).encode()).hexdigest()
        PB = self.env['shopify.product.binding']
        binding = PB.search([('store_id', '=', store.id), ('shopify_id', '=', node['id'])], limit=1)
        if binding and binding.payload_hash == digest and not force:
            return binding, []

        options = _real_options(node)
        changes = []
        template = binding.product_tmpl_id or self._match_template(store, variants)
        created = False
        if not template:
            template = self._create_template(store, node, variants, options)
            created = True
            changes.append(_('created in Odoo'))
        elif store.upd_name and template.name != node.get('title') and node.get('title'):
            changes.append(_('name %(old)s -> %(new)s', old=template.name, new=node['title']))
            template.name = node['title']

        if not binding:
            binding = PB.create({'store_id': store.id, 'product_tmpl_id': template.id, 'shopify_id': node['id']})
        binding.write({
            'handle': node.get('handle'),
            'shopify_status': node.get('status'),
            'vendor': node.get('vendor'),
            'shopify_type': node.get('productType'),
            'tags': ', '.join(node.get('tags') or []),
            'shopify_updated_at': self._dt(node.get('updatedAt')),
            'metafields': json.dumps(_metafields(node)) if _metafields(node) else False,
            'payload_hash': digest,
            'last_sync': fields.Datetime.now(),
        })

        if not created and options and len(template.product_variant_ids) == 1 and len(variants) > 1:
            # an existing simple product matched by SKU, but Shopify has options: add them
            self._ensure_attributes(template, options)

        unmatched = []
        for vnode in variants:
            product = self._match_variant(store, template, vnode, options)
            if not product:
                unmatched.append(vnode.get('sku') or vnode.get('title'))
                continue
            changes += self._update_variant(store, binding, product, vnode, len(variants) == 1)
        if created:
            changes = [_('created in Odoo')]
        if unmatched:
            changes.append(_('variants not matched in Odoo: %s', ', '.join(unmatched)))
        if created and store.import_images:
            self._set_image(template, node)
        self._template_extras(store, template, node, created, changes)
        self.env['shopify.field.map'].apply(store, 'product', template, node)
        if node.get('status') == 'ARCHIVED' and store.archive_deleted and template.active:
            template.active = False
            changes.append(_('archived (archived in Shopify)'))
        return binding, changes

    def _template_extras(self, store, template, node, created, changes):
        if store.import_tags and node.get('tags'):
            Tag = self.env['product.tag']
            tags = Tag
            for name in node['tags']:
                name = (name or '').strip()
                if name:
                    tags |= Tag.search([('name', '=ilike', name)], limit=1) or Tag.create({'name': name})
            new = tags - template.product_tag_ids
            if new:
                template.product_tag_ids = [(4, t.id) for t in new]
                if not created:
                    changes.append(_('tags added: %s', ', '.join(new.mapped('name'))))
        if store.category_from_type and node.get('productType'):
            Category = self.env['product.category']
            parent = store.product_category_id
            category = Category.search([('name', '=', node['productType']), ('parent_id', '=', parent.id or False)], limit=1) \
                or Category.create({'name': node['productType'], 'parent_id': parent.id or False})
            if template.categ_id != category:
                template.categ_id = category
        if store.upd_description and node.get('descriptionHtml') and not created:
            text = self._plain(node['descriptionHtml'])
            if text != (template.description_sale or ''):
                template.description_sale = text
                changes.append(_('description updated'))

    def _dt(self, value):
        if not value:
            return False
        return fields.Datetime.to_datetime(value.replace('T', ' ').replace('Z', '')[:19])

    def _match_template(self, store, variants):
        """Find an Odoo template already holding these variants (by link, SKU or barcode)."""
        Product = self.env['product.product'].with_context(active_test=False)
        templates = self.env['product.template']
        for vnode in variants:
            product = self._find_product(store, vnode, Product)
            if product:
                templates |= product.product_tmpl_id
        return templates[:1]

    def _find_product(self, store, vnode, Product=None):
        Product = Product or self.env['product.product'].with_context(active_test=False)
        link = self.env['shopify.variant.binding'].search(
            [('store_id', '=', store.id), ('shopify_id', '=', vnode['id'])], limit=1)
        if link:
            return link.product_id
        company_domain = [('company_id', 'in', (False, store.company_id.id))]
        if store.product_match == 'none':
            return Product
        if vnode.get('sku') and store.product_match in ('sku_barcode', 'sku'):
            product = Product.search([('default_code', '=', vnode['sku'])] + company_domain, limit=2)
            if len(product) == 1:
                return product
        if vnode.get('barcode') and store.product_match in ('sku_barcode', 'barcode'):
            product = Product.search([('barcode', '=', vnode['barcode'])] + company_domain, limit=1)
            if product:
                return product
        return Product

    def _product_type_vals(self, variants, store=None):
        ships = any((v.get('inventoryItem') or {}).get('requiresShipping', True) for v in variants)
        tracked = any((v.get('inventoryItem') or {}).get('tracked') for v in variants)
        if not ships:
            return {'type': 'service'}
        mode = store.track_inventory if store else 'shopify'
        if mode != 'shopify':
            tracked = mode == 'always'
        return {'type': 'consu', 'is_storable': bool(tracked)}

    def _create_template(self, store, node, variants, options):
        prices = [_float(v.get('price')) for v in variants] or [0.0]
        vals = {
            'name': node.get('title') or _('Shopify product'),
            'list_price': min(prices),
            'sale_ok': True,
            'company_id': False,
            **self._product_type_vals(variants, store),
        }
        if node.get('descriptionHtml'):
            vals['description_sale'] = self._plain(node['descriptionHtml'])
        template = self.env['product.template'].create(vals)
        if options:
            self._ensure_attributes(template, options)
        return template

    def _plain(self, html):
        from odoo.tools import html2plaintext
        return html2plaintext(html or '').strip()

    def _ensure_attributes(self, template, options):
        Attribute = self.env['product.attribute']
        Value = self.env['product.attribute.value']
        for name, values in options:
            attribute = Attribute.search([('name', '=ilike', name)], limit=1) or \
                Attribute.create({'name': name, 'create_variant': 'always'})
            value_ids = []
            for value_name in values:
                value = Value.search([('attribute_id', '=', attribute.id), ('name', '=ilike', value_name)], limit=1) \
                    or Value.create({'attribute_id': attribute.id, 'name': value_name})
                value_ids.append(value.id)
            line = template.attribute_line_ids.filtered(lambda l: l.attribute_id == attribute)
            if line:
                missing = [v for v in value_ids if v not in line.value_ids.ids]
                if missing:
                    line.value_ids = [(4, v) for v in missing]
            else:
                template.attribute_line_ids = [(0, 0, {'attribute_id': attribute.id, 'value_ids': [(6, 0, value_ids)]})]

    def _match_variant(self, store, template, vnode, options):
        product = self._find_product(store, vnode)
        if product and product.product_tmpl_id == template:
            return product
        variants = template.with_context(active_test=False).product_variant_ids
        if len(variants) == 1 and not options:
            return variants
        wanted = {(o['name'].lower(), o['value'].lower()) for o in vnode.get('selectedOptions') or []
                  if (o['name'], o['value']) != DEFAULT_OPTION}
        for variant in variants:
            have = {(ptav.attribute_id.name.lower(), ptav.product_attribute_value_id.name.lower())
                    for ptav in variant.product_template_attribute_value_ids}
            if have == wanted:
                return variant
        return self.env['product.product']

    def _update_variant(self, store, binding, product, vnode, single):
        changes = []
        item = vnode.get('inventoryItem') or {}
        VB = self.env['shopify.variant.binding']
        vb = VB.search([('store_id', '=', store.id), ('shopify_id', '=', vnode['id'])], limit=1)
        label = product.default_code or product.display_name
        price = _float(vnode.get('price'))
        if vb and abs(vb.price - price) > 0.00001:
            changes.append(_('%(p)s price %(old).2f -> %(new).2f', p=label, old=vb.price, new=price))
        vals = {}
        sku = vnode.get('sku') or False
        if sku and store.upd_sku and product.default_code != sku:
            changes.append(_('%(p)s SKU %(old)s -> %(new)s', p=label, old=product.default_code or '-', new=sku))
            vals['default_code'] = sku
        barcode = vnode.get('barcode') or False
        if barcode and store.upd_barcode and product.barcode != barcode:
            taken = self.env['product.product'].with_context(active_test=False).search_count(
                [('barcode', '=', barcode), ('id', '!=', product.id)])
            if taken:
                changes.append(_('%(p)s barcode %(b)s already used by another product, left unchanged', p=label, b=barcode))
            else:
                changes.append(_('%(p)s barcode %(old)s -> %(new)s', p=label, old=product.barcode or '-', new=barcode))
                vals['barcode'] = barcode
        cost = (item.get('unitCost') or {}).get('amount')
        if cost is not None and store.upd_cost and abs(product.standard_price - _float(cost)) > 0.00001:
            changes.append(_('%(p)s cost %(old).2f -> %(new).2f', p=label, old=product.standard_price, new=_float(cost)))
            vals['standard_price'] = _float(cost)
        weight = ((item.get('measurement') or {}).get('weight')) or {}
        if weight.get('value') is not None and store.upd_weight:
            digits = self.env['decimal.precision'].precision_get('Stock Weight')
            kg = round(_float(weight['value']) * WEIGHT_TO_KG.get(weight.get('unit'), 1.0), digits)
            if abs(product.weight - kg) > 0.1 ** (digits + 1):
                changes.append(_('%(p)s weight %(old)s -> %(new)s kg', p=label, old=product.weight, new=kg))
                vals['weight'] = kg
        if vals:
            product.write(vals)
        if single and store.upd_price and abs(product.product_tmpl_id.list_price - price) > 0.00001:
            product.product_tmpl_id.list_price = price

        ships = item.get('requiresShipping', True)
        if not ships and store.upd_type and product.type != 'service':
            moved = self.env['stock.move'].search_count([('product_id', 'in', product.product_tmpl_id.product_variant_ids.ids)])
            if moved:
                changes.append(_('%s does not need shipping in Shopify but has stock moves in Odoo; '
                                 'type left as goods', label))
            else:
                product.product_tmpl_id.write({'type': 'service', 'is_storable': False})
                changes.append(_('%s is now a service (no shipping needed)', label))

        bvals = {
            'store_id': store.id, 'product_binding_id': binding.id, 'product_id': product.id,
            'shopify_id': vnode['id'], 'inventory_item_id': item.get('id'), 'sku': sku,
            'barcode': barcode, 'price': price, 'compare_at_price': _float(vnode.get('compareAtPrice')),
            'requires_shipping': bool(ships), 'tracked': bool(item.get('tracked')),
            'metafields': json.dumps(_metafields(vnode)) if _metafields(vnode) else False,
        }
        if vb:
            vb.write(bvals)
        else:
            VB.create(bvals)
        self.env['shopify.field.map'].apply(store, 'variant', product, vnode)
        return changes

    def _set_image(self, template, node):
        url = (((node.get('featuredMedia') or {}).get('image')) or {}).get('url')
        if not url:
            return
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200 and resp.content:
                template.image_1920 = base64.b64encode(resp.content)
        except requests.RequestException as exc:
            _logger.info('Shopify image for %s not downloaded: %s', template.name, exc)
