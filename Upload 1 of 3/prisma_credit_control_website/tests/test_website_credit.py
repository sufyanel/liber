from odoo import Command
from odoo.tests import tagged

from odoo.addons.prisma_credit_control.tests.test_credit_control import CreditControlCase


@tagged("post_install", "-at_install")
class TestWebsiteCredit(CreditControlCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Provider = cls.env["payment.provider"].sudo()
        cls.pay_on_invoice = Provider.create({
            "name": "Pay on invoice", "code": "custom", "custom_mode": "pay_on_invoice",
            "is_live": True, "is_published": True, "company_id": cls.company.id})
        cls.wire = Provider.create({
            "name": "Bank transfer", "code": "custom", "custom_mode": "wire_transfer",
            "is_live": True, "is_published": True, "company_id": cls.company.id})

    def _available(self, order):
        return self.env["payment.provider"].sudo()._find_available_providers(
            self.company.id, self.customer.id, order.amount_total, sale_order_id=order.id)

    def test_pay_later_flag(self):
        self.assertTrue(self.pay_on_invoice.prisma_credit_pay_later)
        self.assertFalse(self.wire.prisma_credit_pay_later)

    def test_hidden_when_over_limit(self):
        small = self._order(300)
        self.assertIn(self.pay_on_invoice, self._available(small))
        self.assertFalse(small._prisma_credit_website_notice())
        big = self._order(3000)
        providers = self._available(big)
        self.assertNotIn(self.pay_on_invoice, providers)
        self.assertIn(self.wire, providers)
        self.assertTrue(big._prisma_credit_website_notice())
        self.policy.check_website = False
        self.assertIn(self.pay_on_invoice, self._available(big))

    def test_manual_flag_on_other_provider(self):
        self.wire.prisma_credit_pay_later = True
        big = self._order(3000)
        self.assertNotIn(self.wire, self._available(big))
