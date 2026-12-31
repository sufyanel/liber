from odoo import models


class PaymentTransaction(models.Model):
    _inherit = "payment.transaction"

    def _check_amount_and_confirm_order(self):
        # A payment must never fail because of a credit rule. Orders that the
        # credit check stops simply stay quotations and show up for approval.
        return super(
            PaymentTransaction, self.with_context(prisma_credit_soft=True)
        )._check_amount_and_confirm_order()
