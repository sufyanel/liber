from odoo import api, fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    prisma_credit_request_ids = fields.One2many(
        "prisma.credit.request", "sale_order_id", string="Credit Requests")
    prisma_credit_state = fields.Selection(
        [("pending", "Waiting for credit approval"), ("approved", "Credit released"),
         ("rejected", "Credit refused")],
        string="Credit Approval", compute="_compute_prisma_credit_state", store=True,
        index=True)
    prisma_credit_banner = fields.Text(compute="_compute_prisma_credit_banner")
    prisma_credit_banner_level = fields.Selection(
        [("info", "Info"), ("warn", "Warning"), ("hold", "Hold"), ("block", "Block")],
        compute="_compute_prisma_credit_banner")
    prisma_credit_active = fields.Boolean(related="company_id.prisma_credit_enabled")

    @api.depends("prisma_credit_request_ids.state")
    def _compute_prisma_credit_state(self):
        for order in self:
            requests = order.prisma_credit_request_ids.filtered(
                lambda r: r.state != "cancelled").sorted("id")
            order.prisma_credit_state = requests[-1:].state or False

    def _prisma_credit_amount(self):
        """Unpaid part of the order in company currency."""
        self.ensure_one()
        company = self.company_id
        unpaid = max(self.amount_total - self.amount_paid, 0.0)
        if self.currency_id != company.currency_id:
            unpaid = self.currency_id._convert(
                unpaid, company.currency_id, company,
                fields.Date.to_date(self.date_order) or fields.Date.context_today(self))
        return unpaid

    @api.depends("partner_id", "amount_total", "company_id", "state")
    def _compute_prisma_credit_banner(self):
        Account = self.env["prisma.credit.account"].sudo()
        for order in self:
            order.prisma_credit_banner = False
            order.prisma_credit_banner_level = False
            company = order.company_id
            if not (company.prisma_credit_enabled and company.prisma_credit_show_banner):
                continue
            if order.state not in ("draft", "sent") or not order.partner_id:
                continue
            account = Account._get_for(order.partner_id, company, create=False)
            if not account or not account.effective_policy_id.check_sale:
                continue
            result = account._evaluate(order._prisma_credit_amount())
            if result["level"] == "allow":
                continue
            order.prisma_credit_banner = account._message(result)
            order.prisma_credit_banner_level = result["level"]

    def _credit_release_sources(self):
        return self

    def action_confirm(self):
        Account = self.env["prisma.credit.account"]
        held = self.browse()
        for order in self:
            if order.state not in ("draft", "sent"):
                continue
            partner = order.partner_invoice_id or order.partner_id
            account = Account._get_for(partner, order.company_id, create=False)
            policy = account.effective_policy_id if account else \
                self.env["prisma.credit.policy"]._for_partner(
                    partner.commercial_partner_id, order.company_id)
            if policy.skip_paid_orders and order.amount_total and \
                    order.currency_id.compare_amounts(order.amount_paid, order.amount_total) >= 0:
                continue
            amount = order._prisma_credit_amount()
            result = Account._check_document(order, "sale", amount, partner=partner)
            if result and result["level"] in ("hold", "block") and not result.get("released"):
                # Only reached in soft mode (payment processing): keep the order as a
                # quotation and ask for approval instead of failing the payment.
                held |= order
                order._prisma_credit_auto_request(amount, result)
        to_confirm = self - held
        if not to_confirm:
            return True
        res = super(SaleOrder, to_confirm).action_confirm()
        to_confirm._prisma_credit_refresh()
        return res

    def _prisma_credit_refresh(self):
        Account = self.env["prisma.credit.account"].sudo()
        for company, orders in self.grouped("company_id").items():
            partners = (orders.partner_invoice_id | orders.partner_id).commercial_partner_id
            if company.prisma_credit_enabled and partners:
                Account.search([("company_id", "=", company.id),
                                ("partner_id", "in", partners.ids)])._refresh()

    def _action_cancel(self):
        res = super()._action_cancel()
        self._prisma_credit_refresh()
        return res

    def _prisma_credit_auto_request(self, amount, result):
        self.ensure_one()
        if self.prisma_credit_request_ids.filtered(lambda r: r.state == "pending"):
            return
        account = self.env["prisma.credit.account"]._get_for(
            self.partner_invoice_id or self.partner_id, self.company_id)
        self.env["prisma.credit.request"].sudo().create({
            "account_id": account.id,
            "request_type": "release",
            "checkpoint": "sale",
            "res_model": self._name,
            "res_id": self.id,
            "document_name": self.display_name,
            "amount": amount,
            "exposure": result["figures"]["exposure"],
            "credit_limit": result["limit"],
            "excess": max(result["projected"] - result["limit"], 0.0) if result["limit"] else 0.0,
            "check_message": account._message(result, self.display_name),
            "note": self.env._("Stopped automatically when the order was paid or placed."),
        })

    def action_prisma_credit_request(self):
        self.ensure_one()
        account = self.env["prisma.credit.account"]._get_for(
            self.partner_invoice_id or self.partner_id, self.company_id)
        account._refresh()
        result = account._evaluate(self._prisma_credit_amount())
        return account._request_action(
            self, "sale", self._prisma_credit_amount(),
            account._message(result, self.display_name))

    def action_prisma_open_credit_file(self):
        self.ensure_one()
        return self.partner_id.commercial_partner_id.action_open_credit_file()
