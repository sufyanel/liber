from odoo import fields, models


class PurchaseOrder(models.Model):
    _inherit = 'purchase.order'

    # Studio date fields (17.0), same columns and labels; two of them are columns of the purchase order list
    x_studio_date_field_V7Ltz = fields.Date(string='New Date')
    x_studio_date_field_k38hF = fields.Date(string='New Date 3')
    x_studio_date_field_nV2L6 = fields.Date(string='New Date 4')
    x_studio_date_field_yr5U1 = fields.Date(string='New Date 2')
