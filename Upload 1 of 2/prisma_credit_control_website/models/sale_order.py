from odoo import models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    def _prisma_credit_website_notice(self):
        """Message for the payment page when pay later options were removed."""
        self.ensure_one()
        order = self.sudo()
        if not order.company_id.prisma_credit_enabled:
            return False
        partner = order.partner_invoice_id or order.partner_id
        if not partner or partner == order.website_id.user_id.partner_id:
            return False
        providers = self.env["payment.provider"].sudo().search([
            ("prisma_credit_pay_later", "=", True),
            ("is_published", "=", True),
            ("company_id", "=", order.company_id.id),
        ])
        if not providers:
            return False
        level = self.env["prisma.credit.account"].sudo()._website_level(
            partner, order.company_id, order._prisma_credit_amount())
        if level in ("hold", "block"):
            return order.company_id.prisma_credit_website_message
        return False
