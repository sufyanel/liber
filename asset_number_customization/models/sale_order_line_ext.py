from odoo import api, fields, models


class SaleOrderLineExt(models.Model):
    _inherit = 'sale.order.line'

    asset_part_number = fields.Char(string='Customer Part No')

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        # Remember the last sales order for each customer part number used.
        PartNumber = self.env['customer.part.number']
        for line in lines.filtered('product_id'):
            parts = PartNumber.search([
                ('partner_id', '=', line.order_id.partner_id.id),
                ('product_template_id', '=', line.product_id.product_tmpl_id.id),
            ])
            if parts:
                parts.write({'last_sale_order_number': line.order_id.name})
        return lines

    @api.onchange('product_id')
    def compute_asset_part_number(self):
        for rec in self:
            if rec.product_id:
                part = self.env['customer.part.number'].search([
                    ('product_template_id', '=', rec.product_id.product_tmpl_id.id),
                    ('partner_id', '=', rec.order_id.partner_id.id),
                ], limit=1)
                if part:
                    rec.asset_part_number = part.asset_part_number or ''
