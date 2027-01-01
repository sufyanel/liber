from odoo.tests import tagged

from odoo.addons.prisma_credit_control.tests.test_credit_control import CreditControlCase


@tagged("post_install", "-at_install")
class TestPosCredit(CreditControlCase):

    def test_pos_answers(self):
        Partner = self.env["res.partner"]
        config = self.env["pos.config"].sudo().create({"name": "Credit Till"})
        answer = Partner.prisma_pos_credit_check(self.customer.id, 500, config.id)
        self.assertEqual(answer["level"], "allow")
        answer = Partner.prisma_pos_credit_check(self.customer.id, 900, config.id)
        self.assertEqual(answer["level"], "warn")
        answer = Partner.prisma_pos_credit_check(self.customer.id, 1500, config.id)
        self.assertEqual(answer["level"], "hold")
        self.assertIn("exceeded", answer["message"])
        self.assertNotIn("receivable", answer)
        self.policy.check_pos = False
        answer = Partner.prisma_pos_credit_check(self.customer.id, 1500, config.id)
        self.assertEqual(answer["level"], "allow")

    def test_pos_log(self):
        config = self.env["pos.config"].sudo().create({"name": "Credit Till"})
        self.env["res.partner"].prisma_pos_credit_log(self.customer.id, 1500, config.id, "released")
        event = self.env["prisma.credit.event"].search([("account_id", "=", self.account.id)])
        self.assertEqual(event.outcome, "released")
        self.assertEqual(event.checkpoint, "pos")
        self.assertFalse(self.env["res.partner"].prisma_pos_credit_log(
            self.customer.id, 1, config.id, "anything"))
