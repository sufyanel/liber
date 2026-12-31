from odoo import api, fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    prisma_credit_request_ids = fields.One2many(
        "prisma.credit.request", "move_id", string="Credit Requests")
    prisma_credit_banner = fields.Text(compute="_compute_prisma_credit_banner")
    prisma_credit_banner_level = fields.Selection(
        [("info", "Info"), ("warn", "Warning"), ("hold", "Hold"), ("block", "Block")],
        compute="_compute_prisma_credit_banner")

    def _prisma_credit_amount(self):
        """Amount this invoice adds to the exposure, in company currency.

        The part that comes from confirmed sales orders is already counted as
        'orders not invoiced', so only the rest is new.
        """
        self.ensure_one()
        total = abs(self.amount_total_signed)
        from_orders = self._get_partner_credit_warning_exclude_amount() \
            if hasattr(self, "_get_partner_credit_warning_exclude_amount") else 0.0
        return max(total - (from_orders or 0.0), 0.0)

    @api.depends("partner_id", "amount_total", "state", "move_type", "company_id")
    def _compute_prisma_credit_banner(self):
        Account = self.env["prisma.credit.account"].sudo()
        for move in self:
            move.prisma_credit_banner = False
            move.prisma_credit_banner_level = False
            company = move.company_id
            if move.move_type != "out_invoice" or move.state != "draft" or not move.partner_id:
                continue
            if not (company.prisma_credit_enabled and company.prisma_credit_show_banner):
                continue
            account = Account._get_for(move.partner_id, company, create=False)
            if not account or not account.effective_policy_id.check_invoice:
                continue
            result = account._evaluate(move._prisma_credit_amount())
            if result["level"] == "allow":
                continue
            move.prisma_credit_banner = account._message(result)
            move.prisma_credit_banner_level = result["level"]

    def _credit_release_sources(self):
        self.ensure_one()
        orders = self.invoice_line_ids.sale_line_ids.order_id \
            if "sale_line_ids" in self.invoice_line_ids._fields else self.env["sale.order"]
        return list(self) + list(orders)

    def _post(self, soft=True):
        Account = self.env["prisma.credit.account"]
        for move in self:
            if move.move_type != "out_invoice" or move.state != "draft":
                continue
            Account._check_document(move, "invoice", move._prisma_credit_amount(),
                                    partner=move.partner_id)
        posted = super()._post(soft=soft)
        posted.filtered(lambda m: m.is_sale_document())._prisma_credit_refresh()
        return posted

    def _prisma_credit_refresh(self):
        """Keep credit files current after documents change the balance."""
        Account = self.env["prisma.credit.account"].sudo()
        for company, moves in self.grouped("company_id").items():
            partners = moves.partner_id.commercial_partner_id
            if not partners or not company.prisma_credit_enabled:
                continue
            Account.search([("company_id", "=", company.id),
                            ("partner_id", "in", partners.ids)])._refresh()

    def action_prisma_credit_request(self):
        self.ensure_one()
        account = self.env["prisma.credit.account"]._get_for(self.partner_id, self.company_id)
        account._refresh()
        amount = self._prisma_credit_amount()
        result = account._evaluate(amount)
        return account._request_action(self, "invoice", amount,
                                       account._message(result, self.display_name))


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def reconcile(self):
        res = super().reconcile()
        self.filtered(
            lambda l: l.account_id.account_type == "asset_receivable"
        ).move_id._prisma_credit_refresh()
        return res

    def remove_move_reconcile(self):
        moves = self.filtered(
            lambda l: l.account_id.account_type == "asset_receivable").move_id
        res = super().remove_move_reconcile()
        moves._prisma_credit_refresh()
        return res


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def _prisma_credit_refresh(self):
        """Payments without journal entry change no receivable line, so refresh here."""
        Account = self.env["prisma.credit.account"].sudo()
        for company, payments in self.filtered(
                lambda p: p.partner_type == "customer").grouped("company_id").items():
            partners = payments.partner_id.commercial_partner_id
            if partners and company.prisma_credit_enabled:
                Account.search([("company_id", "=", company.id),
                                ("partner_id", "in", partners.ids)])._refresh()

    def action_post(self):
        res = super().action_post()
        self._prisma_credit_refresh()
        return res

    def action_validate(self):
        res = super().action_validate()
        self._prisma_credit_refresh()
        return res

    def action_draft(self):
        res = super().action_draft()
        self._prisma_credit_refresh()
        return res

    def action_cancel(self):
        res = super().action_cancel()
        self._prisma_credit_refresh()
        return res


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    def _create_payments(self):
        payments = super()._create_payments()
        payments._prisma_credit_refresh()
        return payments
