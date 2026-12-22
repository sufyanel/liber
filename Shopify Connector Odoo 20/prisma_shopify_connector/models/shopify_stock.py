from odoo import api, fields, models


class ShopifyStockLevel(models.Model):
    """One row per linked variant and Shopify location.

    Keeps what was last sent, so only changes go out, and what Shopify had at the last check,
    for the stock comparison screen.
    """
    _name = 'shopify.stock.level'
    _description = 'Shopify Stock Level'
    _order = 'store_id, location_id, product_id'

    store_id = fields.Many2one('shopify.store', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='store_id.company_id', store=True)
    location_id = fields.Many2one('shopify.location', required=True, ondelete='cascade', index=True)
    variant_binding_id = fields.Many2one('shopify.variant.binding', required=True, ondelete='cascade', index=True)
    product_id = fields.Many2one(related='variant_binding_id.product_id', store=True)
    sku = fields.Char(related='variant_binding_id.sku')
    odoo_on_hand = fields.Float('Odoo on hand', digits='Product Unit', readonly=True)
    odoo_free = fields.Float('Odoo free to use', digits='Product Unit', readonly=True)
    shopify_available = fields.Float('Shopify available', digits='Product Unit', readonly=True)
    shopify_on_hand = fields.Float('Shopify on hand', digits='Product Unit', readonly=True)
    last_sent_qty = fields.Float('Last sent', digits='Product Unit', readonly=True)
    last_sent_at = fields.Datetime(readonly=True)
    checked_at = fields.Datetime('Compared on', readonly=True)
    difference = fields.Float(compute='_compute_difference', store=True, digits='Product Unit',
                              help='Odoo free to use minus Shopify available')
    has_difference = fields.Boolean(compute='_compute_difference', store=True)
    note = fields.Char()

    _location_variant_unique = models.Constraint('unique(location_id, variant_binding_id)',
                                                 'One stock row per variant and location.')

    @api.depends('odoo_free', 'shopify_available')
    def _compute_difference(self):
        for rec in self:
            rec.difference = rec.odoo_free - rec.shopify_available
            rec.has_difference = abs(rec.difference) > 0.0001

    def action_send_selected(self):
        stores = self.store_id
        for store in stores:
            rows = self.filtered(lambda r: r.store_id == store)
            self.env['shopify.stock.export'].export_store(store, rows.variant_binding_id, force=True)
        return True
