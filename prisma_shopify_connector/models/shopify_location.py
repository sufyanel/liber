from odoo import api, fields, models


class ShopifyLocation(models.Model):
    _name = 'shopify.location'
    _description = 'Shopify Location'
    _order = 'store_id, name'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    shopify_id = fields.Char('Shopify ID', required=True, readonly=True)
    name = fields.Char(required=True)
    shopify_active = fields.Boolean('Active in Shopify', default=True)
    fulfills_online = fields.Boolean('Fulfils online orders')
    warehouse_id = fields.Many2one('stock.warehouse', check_company=True,
                                   help='Odoo warehouse whose stock is sent to this location.')
    stock_location_id = fields.Many2one(
        'stock.location', compute='_compute_stock_location', store=True, readonly=False,
        domain="[('usage', '=', 'internal')]",
        help='Free quantity of this location and its children is sent to Shopify.')
    export_stock = fields.Boolean('Send stock', default=True)
    buffer = fields.Float('Keep back', digits='Product Unit',
                          help='Units held back at this location, on top of the store setting.')

    _store_shopify_unique = models.Constraint(
        'unique(store_id, shopify_id)', 'This Shopify location is already linked.')

    @api.depends('warehouse_id')
    def _compute_stock_location(self):
        for loc in self:
            loc.stock_location_id = loc.warehouse_id.lot_stock_id
