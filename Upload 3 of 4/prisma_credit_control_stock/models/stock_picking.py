from odoo import api, fields, models


class StockPicking(models.Model):
    _inherit = "stock.picking"

    prisma_credit_banner = fields.Text(compute="_compute_prisma_credit_banner")
    prisma_credit_banner_level = fields.Selection(
        [("warn", "Warning"), ("hold", "Hold"), ("block", "Block")],
        compute="_compute_prisma_credit_banner")

    def _prisma_credit_customer(self):
        self.ensure_one()
        if self.picking_type_code != "outgoing" or not self.partner_id:
            return self.env["res.partner"]
        order = self.sale_id
        return (order.partner_invoice_id or order.partner_id) if order else self.partner_id

    @api.depends("partner_id", "state", "picking_type_code")
    def _compute_prisma_credit_banner(self):
        Account = self.env["prisma.credit.account"].sudo()
        for picking in self:
            picking.prisma_credit_banner = False
            picking.prisma_credit_banner_level = False
            company = picking.company_id
            if picking.state in ("done", "cancel") or not company.prisma_credit_enabled:
                continue
            customer = picking._prisma_credit_customer()
            if not customer:
                continue
            account = Account._get_for(customer, company, create=False)
            if not account or not account.effective_policy_id.check_delivery:
                continue
            result = account._evaluate(0.0)
            if result["level"] == "allow":
                continue
            release = self.env["prisma.credit.request"].sudo()._find_release(picking, 0.0)
            if release and result["level"] in ("hold", "block"):
                continue
            picking.prisma_credit_banner = account._message(result)
            picking.prisma_credit_banner_level = result["level"]

    def _credit_release_sources(self):
        self.ensure_one()
        return list(self) + list(self.sale_id)

    def button_validate(self):
        Account = self.env["prisma.credit.account"]
        for picking in self.filtered(lambda p: p.state not in ("done", "cancel")):
            customer = picking._prisma_credit_customer()
            if customer:
                # Goods already counted through the order, so no new amount here:
                # the check looks at holds, the limit and overdue invoices.
                Account._check_document(picking, "delivery", 0.0, partner=customer)
        return super().button_validate()

    def action_prisma_credit_request(self):
        self.ensure_one()
        account = self.env["prisma.credit.account"]._get_for(
            self._prisma_credit_customer(), self.company_id)
        account._refresh()
        result = account._evaluate(0.0)
        return account._request_action(
            self, "delivery", 0.0, account._message(result, self.display_name))
