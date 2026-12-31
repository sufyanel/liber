from odoo import fields, models


class PrismaCreditHoldWizard(models.TransientModel):
    _name = "prisma.credit.hold.wizard"
    _description = "Put Customers on Credit Hold"

    account_ids = fields.Many2many("prisma.credit.account", string="Customers", required=True)
    reason = fields.Char(required=True)

    def action_apply(self):
        self.account_ids.write({"on_hold": True, "hold_reason": self.reason})
        for account in self.account_ids:
            account.message_post(body=self.env._("Put on credit hold: %s", self.reason))
        return {"type": "ir.actions.act_window_close"}
