import json

from odoo import api, fields, models

from ..lib.client import gid_to_id


class ShopifyProductBinding(models.Model):
    _name = 'shopify.product.binding'
    _description = 'Shopify Product Link'
    _order = 'store_id, id desc'
    _rec_name = 'product_tmpl_id'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    product_tmpl_id = fields.Many2one('product.template', 'Product', required=True, ondelete='cascade', index=True)
    shopify_id = fields.Char('Shopify product ID', required=True, index=True)
    shopify_ref = fields.Char('Shopify number', compute='_compute_ref')
    handle = fields.Char()
    shopify_status = fields.Selection([('ACTIVE', 'Active'), ('DRAFT', 'Draft'), ('ARCHIVED', 'Archived'),
                                       ('UNLISTED', 'Unlisted')], 'Status in Shopify')
    vendor = fields.Char()
    shopify_type = fields.Char('Product type')
    tags = fields.Char()
    shopify_updated_at = fields.Datetime('Updated in Shopify')
    payload_hash = fields.Char(copy=False)
    metafields = fields.Text(help='Metafields read with the product, as JSON')
    last_sync = fields.Datetime(readonly=True)
    variant_ids = fields.One2many('shopify.variant.binding', 'product_binding_id')
    variant_count = fields.Integer(compute='_compute_variant_count')

    _store_shopify_unique = models.Constraint('unique(store_id, shopify_id)',
                                              'This Shopify product is already linked.')

    def _compute_ref(self):
        for rec in self:
            rec.shopify_ref = gid_to_id(rec.shopify_id)

    def _compute_variant_count(self):
        for rec in self:
            rec.variant_count = len(rec.variant_ids)

    def action_open_in_shopify(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'target': 'new',
                'url': f'https://{self.store_id.domain}/admin/products/{self.shopify_ref}'}

    def action_sync_now(self):
        return self.product_tmpl_id.action_shopify_sync_now()


class ShopifyVariantBinding(models.Model):
    _name = 'shopify.variant.binding'
    _description = 'Shopify Variant Link'
    _order = 'store_id, product_id'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    product_binding_id = fields.Many2one('shopify.product.binding', ondelete='cascade', index=True)
    product_id = fields.Many2one('product.product', 'Product variant', required=True, ondelete='cascade', index=True)
    shopify_id = fields.Char('Shopify variant ID', required=True, index=True)
    inventory_item_id = fields.Char(index=True)
    sku = fields.Char('SKU')
    barcode = fields.Char()
    price = fields.Float(digits='Product Price')
    compare_at_price = fields.Float(digits='Product Price')
    requires_shipping = fields.Boolean(default=True)
    tracked = fields.Boolean('Stock tracked in Shopify', default=True)
    metafields = fields.Text()
    stock_level_ids = fields.One2many('shopify.stock.level', 'variant_binding_id')

    _store_shopify_unique = models.Constraint('unique(store_id, shopify_id)',
                                              'This Shopify variant is already linked.')

    def metafield_value(self, key):
        """Value of a metafield read with the variant, falling back to the product."""
        self.ensure_one()
        for blob in (self.metafields, self.product_binding_id.metafields):
            try:
                data = json.loads(blob or '{}')
            except ValueError:
                data = {}
            if key in data:
                return data[key]
        return None


class ShopifyCustomerBinding(models.Model):
    _name = 'shopify.customer.binding'
    _description = 'Shopify Customer Link'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    partner_id = fields.Many2one('res.partner', required=True, ondelete='cascade', index=True)
    shopify_id = fields.Char('Shopify customer ID', required=True, index=True)

    _store_shopify_unique = models.Constraint('unique(store_id, shopify_id)',
                                              'This Shopify customer is already linked.')

    @api.model
    def find_partner(self, store, shopify_id):
        if not shopify_id:
            return self.env['res.partner']
        return self.search([('store_id', '=', store.id), ('shopify_id', '=', shopify_id)], limit=1).partner_id
