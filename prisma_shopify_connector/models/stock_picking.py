from odoo import fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    shopify_store_id = fields.Many2one(related='sale_id.shopify_store_id')
    shopify_refund_id = fields.Char('Shopify refund ID', copy=False, readonly=True)
    shopify_fulfillment_id = fields.Char('Shopify fulfilment ID', copy=False, readonly=True)
    shopify_fulfillment_state = fields.Selection([
        ('none', 'Not sent'), ('queued', 'Queued'), ('sent', 'Sent'), ('skipped', 'Not needed'),
    ], 'Shipment to Shopify', default='none', copy=False, readonly=True)

    def _action_done(self):
        res = super()._action_done()
        self.env['shopify.fulfillment.export'].queue_pickings(self)
        return res

    def action_shopify_send_shipment(self):
        self.env['shopify.fulfillment.export'].queue_pickings(self, force=True)
        jobs = self.env['shopify.job'].search([('kind', '=', 'fulfillment'),
                                               ('res_model', '=', 'stock.picking'), ('res_id', 'in', self.ids),
                                               ('state', '=', 'pending')])
        jobs.run()
        return True
