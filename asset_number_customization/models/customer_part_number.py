from odoo import fields, models


class CustomerPartNumber(models.Model):
    _name = "customer.part.number"
    _description = "Customer Part Number"

    product_template_id = fields.Many2one('product.template', string='Product', index=True)
    partner_id = fields.Many2one('res.partner', string='Customer Name', index=True)
    asset_part_number = fields.Char(string='Customer Part No')
    addition_date = fields.Date(string='Addition Date', default=fields.Date.context_today)
    user_id = fields.Many2one('res.users', string='Added By', default=lambda self: self.env.user)
    last_sale_order_number = fields.Char(string='Last Sales Order No.')
