from odoo import models


def liber_line_description(name, product, strip_only_with_code=False):
    """Line description printed in the Liber 'Description' column (same rules as the 17.0 templates):
    the product name is removed from the line label and square brackets of the internal reference
    are dropped, so the 'Product' column and the 'Description' column do not repeat each other."""
    name = name or ''
    if not product.name:
        return name.replace('[', '').replace(']', '') if '[' in name else name
    if strip_only_with_code and not product.default_code:
        return name
    custom = name.replace(product.name, '').strip()
    return custom.replace('[', '').replace(']', '') if '[' in custom else custom


class AccountMoveLine(models.Model):
    _inherit = 'account.move.line'

    def _liber_report_description(self):
        self.ensure_one()
        return liber_line_description(self.name, self.product_id)


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    def _liber_report_description(self):
        self.ensure_one()
        return liber_line_description(self.name, self.product_id, strip_only_with_code=True)
