from odoo import fields, models


class AccountMove(models.Model):
    _inherit = 'account.move'

    shopify_refund_id = fields.Char('Shopify refund ID', copy=False, index='btree_not_null')
