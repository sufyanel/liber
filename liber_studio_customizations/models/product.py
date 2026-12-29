from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    x_seo_description = fields.Text(
        string='SEO Description (structured data)',
        help='Search-engine description of the product, used in the structured data of the product page.')


class ProductProduct(models.Model):
    _inherit = 'product.product'

    x_variant_description = fields.Text(
        string='Variant Sales Description', translate=True,
        help='Brand-specific text for this variant (for example Raymond or Bordignon). Shown on the website product '
             'page under the product Sales Description, which stays visible, and printed on the delivery slip.')
