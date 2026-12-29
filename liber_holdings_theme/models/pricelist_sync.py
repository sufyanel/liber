from odoo import fields, models


class ProductSupplierinfo(models.Model):
    _inherit = 'product.supplierinfo'

    # Pricelist Sync: the vendor line used as the cost. In 17.0 a script created this field at install time;
    # it is now declared here (same column, existing values kept).
    x_preferred = fields.Boolean(
        string='Preferred Vendor',
        help='Use this vendor line as the cost, whatever order the list is shown in for each user.')
