from odoo import fields, models

from .credit_account import CHECKPOINTS


class PrismaCreditEvent(models.Model):
    _name = "prisma.credit.event"
    _description = "Credit Check Log"
    _order = "create_date desc, id desc"

    account_id = fields.Many2one(
        "prisma.credit.account", string="Credit File", required=True, index=True,
        ondelete="cascade")
    partner_id = fields.Many2one(related="account_id.partner_id", store=True)
    company_id = fields.Many2one("res.company", required=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    checkpoint = fields.Selection(CHECKPOINTS, required=True)
    res_model = fields.Char(string="Document Model")
    res_id = fields.Many2oneReference(model_field="res_model")
    document_name = fields.Char(string="Document")
    amount = fields.Monetary(string="Document Amount")
    exposure = fields.Monetary()
    credit_limit = fields.Monetary(string="Limit")
    outcome = fields.Selection(
        [("warned", "Warned"), ("held", "Held"), ("blocked", "Blocked"),
         ("released", "Released by approval"), ("passed", "Passed")],
        required=True, index=True)
    message = fields.Text()
    user_id = fields.Many2one("res.users", string="User")
    request_id = fields.Many2one("prisma.credit.request", string="Approval")

    def action_open_document(self):
        self.ensure_one()
        if not (self.res_model and self.res_id and self.res_model in self.env):
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
            "views": [(False, "form")],
        }
