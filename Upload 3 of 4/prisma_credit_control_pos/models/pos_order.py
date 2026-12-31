from odoo import api, models


class PosOrder(models.Model):
    _inherit = "pos.order"

    @api.model
    def sync_from_ui(self, orders):
        res = super().sync_from_ui(orders)
        # Orders paid on the customer account change the exposure straight away.
        order_ids = [o["id"] for o in res.get("pos.order", []) if o.get("id")] \
            if isinstance(res, dict) else []
        if order_ids:
            on_account = self.browse(order_ids).filtered(
                lambda o: o.partner_id and any(
                    p.payment_method_id.type == "pay_later" for p in o.payment_ids))
            for company, pos_orders in on_account.grouped("company_id").items():
                if not company.prisma_credit_enabled:
                    continue
                self.env["prisma.credit.account"].sudo().search([
                    ("company_id", "=", company.id),
                    ("partner_id", "in", pos_orders.partner_id.commercial_partner_id.ids),
                ])._refresh()
        return res


class PrismaCreditAccount(models.Model):
    _inherit = "prisma.credit.account"

    def _collect_other_exposure(self, company, partners):
        res = super()._collect_other_exposure(company, partners)
        payments = self.env["pos.payment"].sudo().search([
            ("company_id", "=", company.id),
            ("payment_method_id.type", "=", "pay_later"),
            ("session_id.state", "!=", "closed"),
            ("pos_order_id.account_move", "=", False),
            ("pos_order_id.partner_id.commercial_partner_id", "in", partners.ids),
        ])
        for payment in payments:
            pid = payment.pos_order_id.partner_id.commercial_partner_id.id
            amount = payment.amount
            if payment.currency_id and payment.currency_id != company.currency_id:
                amount = payment.currency_id._convert(
                    amount, company.currency_id, company, payment.payment_date.date())
            res[pid] = res.get(pid, 0.0) + amount
        return res
