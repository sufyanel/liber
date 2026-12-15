from odoo import fields, models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    x_customer_of = fields.Many2one(
        'res.partner', string='Customer of', related='sale_id.partner_id', store=True, readonly=True)
