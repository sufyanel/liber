from odoo import api, fields, models


class ProductTemplateExt(models.Model):
    _inherit = 'product.template'

    product_template_sale_ids = fields.One2many('product.template.sales', 'product_template_id')


class ProductTemplateSales(models.Model):
    _name = "product.template.sales"
    _description = "Product Template Sales Section"

    product_template_id = fields.Many2one('product.template', string='Product', index=True)
    partner_id = fields.Many2one('res.partner', string='Customer Name')
    asset_part_number = fields.Char(string='Customer Part No')
    addition_date = fields.Date(string='Addition Date', default=fields.Date.context_today)
    user_id = fields.Many2one('res.users', string='Added By', default=lambda self: self.env.user)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env['customer.part.number'].create([{
            'product_template_id': rec.product_template_id.id,
            'partner_id': rec.partner_id.id,
            'asset_part_number': rec.asset_part_number or '',
        } for rec in records])
        return records
