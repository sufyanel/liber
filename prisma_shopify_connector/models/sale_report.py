from odoo import fields, models
from odoo.tools import SQL


class SaleReport(models.Model):
    _inherit = 'sale.report'

    shopify_store_id = fields.Many2one('shopify.store', 'Shopify store', readonly=True)
    shopify_gateway = fields.Char('Payment gateway', readonly=True)

    def _select_dict(self, table):
        res = super()._select_dict(table)
        res['shopify_store_id'] = SQL("%s", table.order_id.shopify_store_id)
        res['shopify_gateway'] = SQL("%s", table.order_id.shopify_gateway)
        return res

    def _groupby_list(self, table):
        return super()._groupby_list(table) + [table.order_id.shopify_store_id, table.order_id.shopify_gateway]
