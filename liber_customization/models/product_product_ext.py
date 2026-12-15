from odoo import models


class ProductProductExt(models.Model):
    _inherit = 'product.product'

    def get_product_multiline_description_sale(self, with_display_name=True):
        """Sales order lines show only the product's sales description, not the product name."""
        return self.description_sale or ''
