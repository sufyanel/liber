from odoo import api, fields, models

from .credit_account import STATUS


class ResPartner(models.Model):
    _inherit = "res.partner"

    prisma_credit_account_id = fields.Many2one(
        "prisma.credit.account", string="Credit File", compute="_compute_prisma_credit")
    prisma_credit_status = fields.Selection(
        STATUS, string="Credit Status", compute="_compute_prisma_credit")
    prisma_credit_currency_id = fields.Many2one(
        "res.currency", compute="_compute_prisma_credit")
    prisma_credit_limit = fields.Monetary(
        string="Limit in Use", compute="_compute_prisma_credit",
        currency_field="prisma_credit_currency_id")
    prisma_credit_exposure = fields.Monetary(
        string="Credit Exposure", compute="_compute_prisma_credit",
        currency_field="prisma_credit_currency_id")
    prisma_credit_available = fields.Monetary(
        string="Credit Available", compute="_compute_prisma_credit",
        currency_field="prisma_credit_currency_id")
    prisma_credit_overdue = fields.Monetary(
        string="Overdue Amount", compute="_compute_prisma_credit",
        currency_field="prisma_credit_currency_id")
    prisma_credit_on_hold = fields.Boolean(
        string="Credit Hold", compute="_compute_prisma_credit")

    @api.depends_context("company")
    def _compute_prisma_credit(self):
        Account = self.env["prisma.credit.account"].sudo()
        company = self.env.company
        commercial = self.commercial_partner_id
        accounts = Account.search([
            ("partner_id", "in", commercial.ids), ("company_id", "=", company.id)])
        by_partner = {a.partner_id.id: a for a in accounts}
        for partner in self:
            account = by_partner.get(partner.commercial_partner_id.id, Account)
            partner.prisma_credit_account_id = account
            partner.prisma_credit_status = account.status or False
            partner.prisma_credit_currency_id = company.currency_id
            partner.prisma_credit_limit = account.effective_limit
            partner.prisma_credit_exposure = account.exposure
            partner.prisma_credit_available = account.available
            partner.prisma_credit_overdue = account.overdue_amount
            partner.prisma_credit_on_hold = account.on_hold

    def write(self, vals):
        res = super().write(vals)
        if "credit_limit" in vals and not self.env.context.get("prisma_credit_limit_sync"):
            Account = self.env["prisma.credit.account"].sudo()
            for partner in self.filtered(lambda p: not p.parent_id):
                account = Account._get_for(partner, self.env.company)
                if account:
                    account.with_context(prisma_credit_limit_sync=True).write(
                        {"credit_limit": partner.sudo().credit_limit})
        return res

    def action_open_credit_file(self):
        self.ensure_one()
        account = self.env["prisma.credit.account"]._get_for(self, self.env.company)
        account._refresh()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Credit File"),
            "res_model": "prisma.credit.account",
            "res_id": account.id,
            "view_mode": "form",
            "views": [(False, "form")],
        }
