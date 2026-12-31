from odoo import Command
from odoo.exceptions import RedirectWarning
from odoo.tests import tagged

from odoo.addons.prisma_credit_control.tests.test_credit_control import CreditControlCase


@tagged("post_install", "-at_install")
class TestCreditDelivery(CreditControlCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.policy.check_delivery = True
        cls.goods = cls.env["product.product"].create({
            "name": "Credit Goods", "is_storable": True, "list_price": 100,
            "invoice_policy": "order"})
        cls.env["stock.quant"]._update_available_quantity(
            cls.goods, cls.env["stock.warehouse"].search([("company_id", "=", cls.company.id)], limit=1).lot_stock_id, 100)

    def _goods_order(self, qty):
        return self.env["sale.order"].create({
            "partner_id": self.customer.id,
            "order_line": [Command.create({
                "product_id": self.goods.id, "product_uom_qty": qty, "price_unit": 100,
                "tax_ids": [Command.clear()]})],
        })

    def _validate(self, picking):
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
        return picking.button_validate()

    def test_hold_stops_delivery(self):
        order = self._goods_order(5)
        order.action_confirm()
        picking = order.picking_ids
        self.account.write({"on_hold": True, "hold_reason": "Dispute"})
        self.assertEqual(picking.prisma_credit_banner_level, "hold")
        with self.assertRaises(RedirectWarning):
            self._validate(picking)
        self.account.action_release_hold()
        self._validate(picking)
        self.assertEqual(picking.state, "done")

    def test_order_release_covers_delivery(self):
        order = self._goods_order(15)  # 1500 over the 1000 limit
        action = order.action_prisma_credit_request()
        wiz = self.env["prisma.credit.request.wizard"].with_context(action["context"]).create({})
        wiz.action_approve_now()
        self.assertEqual(order.state, "sale")
        picking = order.picking_ids
        self.assertFalse(picking.prisma_credit_banner_level)
        self._validate(picking)
        self.assertEqual(picking.state, "done")

    def test_delivery_request_flow(self):
        order = self._goods_order(5)
        order.action_confirm()
        picking = order.picking_ids
        self.account.write({"on_hold": True, "hold_reason": "Late payer"})
        action = picking.action_prisma_credit_request()
        wiz = self.env["prisma.credit.request.wizard"].with_context(action["context"]).create({})
        wiz.action_submit()
        request = self.env["prisma.credit.request"].search([("picking_id", "=", picking.id)])
        self.assertEqual(request.state, "pending")
        request.action_approve()
        self._validate(picking)
        self.assertEqual(picking.state, "done")
