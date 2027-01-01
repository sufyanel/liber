from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PrismaCreditExtension(models.Model):
    _name = "prisma.credit.extension"
    _description = "Temporary Credit Increase"
    _inherit = ["mail.thread"]
    _order = "date_start desc, id desc"

    account_id = fields.Many2one(
        "prisma.credit.account", string="Credit File", required=True, ondelete="cascade",
        index=True)
    partner_id = fields.Many2one(related="account_id.partner_id", store=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    currency_id = fields.Many2one(related="account_id.currency_id")
    amount = fields.Monetary(string="Increase", required=True, tracking=True)
    date_start = fields.Date(
        string="From", required=True, default=fields.Date.context_today, tracking=True)
    date_end = fields.Date(string="Until", required=True, tracking=True)
    reason = fields.Char(required=True)
    state = fields.Selection(
        [("approved", "Active"), ("expired", "Expired"), ("cancelled", "Cancelled")],
        default="approved", required=True, tracking=True)
    request_id = fields.Many2one("prisma.credit.request", readonly=True)
    approved_by_id = fields.Many2one(
        "res.users", readonly=True, default=lambda self: self.env.user)

    @api.constrains("amount", "date_start", "date_end")
    def _check_values(self):
        for ext in self:
            if ext.amount <= 0:
                raise ValidationError(self.env._("The increase must be more than zero."))
            if ext.date_end < ext.date_start:
                raise ValidationError(self.env._("The end date must be after the start date."))

    @api.depends("account_id", "amount", "date_end")
    def _compute_display_name(self):
        for ext in self:
            ext.display_name = self.env._(
                "%(partner)s +%(amount)s until %(date)s",
                partner=ext.partner_id.name or "", amount=ext.amount, date=ext.date_end or "")

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.account_id._refresh()
        return records

    def write(self, vals):
        res = super().write(vals)
        self.account_id._refresh()
        return res

    def action_cancel(self):
        self.write({"state": "cancelled"})

    @api.model
    def _expire(self):
        today = fields.Date.context_today(self)
        ended = self.search([("state", "=", "approved"), ("date_end", "<", today)])
        if ended:
            ended.write({"state": "expired"})
