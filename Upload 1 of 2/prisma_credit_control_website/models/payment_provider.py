from odoo import api, fields, models

from odoo.addons.payment import utils as payment_utils

PAY_LATER_MODES = ("pay_on_invoice", "cash_on_delivery")


class PaymentProvider(models.Model):
    _inherit = "payment.provider"

    prisma_credit_pay_later = fields.Boolean(
        string="Sale on Credit", compute="_compute_prisma_credit_pay_later", store=True,
        readonly=False,
        help="The customer pays after the order, so Credit Control checks the customer "
             "before this option is offered in the shop.")

    @api.depends("code")
    def _compute_prisma_credit_pay_later(self):
        for provider in self:
            provider.prisma_credit_pay_later = provider.code == "custom" and \
                provider.custom_mode in PAY_LATER_MODES

    @api.model
    def _find_available_providers(
        self, company_id, partner_id, amount, *args, sale_order_id=None, report=None, **kwargs
    ):
        providers = super()._find_available_providers(
            company_id, partner_id, amount, *args, sale_order_id=sale_order_id, report=report,
            **kwargs)
        pay_later = providers.filtered("prisma_credit_pay_later")
        if not pay_later:
            return providers
        order = sale_order_id and self.env["sale.order"].sudo().browse(sale_order_id).exists()
        partner = (order.partner_invoice_id or order.partner_id) if order else \
            self.env["res.partner"].sudo().browse(partner_id).exists()
        company = order.company_id if order else self.env["res.company"].browse(company_id)
        if not partner or any(user._is_public() for user in partner.user_ids):
            return providers
        level = self.env["prisma.credit.account"].sudo()._website_level(
            partner, company, amount if not order else order._prisma_credit_amount())
        if level in ("hold", "block"):
            providers -= pay_later
            payment_utils.add_to_report(
                report, pay_later, available=False,
                reason=self.env._("Customer is not cleared for credit"))
        return providers


class PrismaCreditAccount(models.Model):
    _inherit = "prisma.credit.account"

    @api.model
    def _website_level(self, partner, company, amount):
        if not company or not company.prisma_credit_enabled or not partner:
            return "allow"
        account = self._get_for(partner, company)
        policy = account.effective_policy_id
        if not policy or not policy.check_website:
            return "allow"
        account._refresh()
        return account._evaluate(amount or 0.0)["level"]
