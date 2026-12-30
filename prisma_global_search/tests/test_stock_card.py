from datetime import timedelta

from odoo import Command, fields
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.prisma_global_search.models.compat import has_access


@tagged("post_install", "-at_install")
class TestStockCard(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "stock.lot" not in cls.env.registry:
            cls.skipTest(cls, "Inventory is needed")
        cls.user = new_test_user(cls.env, "card.stock", "stock.group_stock_user")
        cls.product = cls.env["product.product"].create({
            "name": "Zorvex", "default_code": "ZRVX", "barcode": "4006381333931",
            "type": "consu", "is_storable": True, "tracking": "lot"})
        cls.lot = cls.env["stock.lot"].create({"name": "ZLOTA", "product_id": cls.product.id})
        cls.package = cls.env["stock.package"].create({"name": "ZPACK"})
        cls.warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        cls.stock = cls.warehouse.lot_stock_id
        cls.receipt = cls.env["stock.picking"].create({
            "picking_type_id": cls.warehouse.in_type_id.id,
            "location_id": cls.env.ref("stock.stock_location_suppliers").id, "location_dest_id": cls.stock.id,
            "move_ids": [Command.create({
                "product_id": cls.product.id, "product_uom_qty": 7,
                "location_id": cls.env.ref("stock.stock_location_suppliers").id, "location_dest_id": cls.stock.id})]})
        cls.receipt.action_confirm()
        cls.receipt.move_ids.move_line_ids.unlink()
        cls.receipt.move_ids.move_line_ids = [Command.create({
            "product_id": cls.product.id, "lot_id": cls.lot.id, "quantity": 7, "result_package_id": cls.package.id,
            "location_id": cls.receipt.location_id.id, "location_dest_id": cls.stock.id})]
        cls.receipt.move_ids.picked = True
        cls.receipt.button_validate()

    def search(self, text, user=None):
        return self.env["global.search.manager"].with_user(user or self.user).execute_search(
            text, limit=25, include_chain=True)

    def facts(self, detail):
        return {fact["label"]: fact["value"] for fact in detail["facts"]}

    def test_exact_match_opens_the_card(self):
        self.assertEqual(self.receipt.state, "done")
        for text, record in (
            ("ZLOTA", self.lot), ("zlota", self.lot), ("ZPACK", self.package), ("ZRVX", self.product),
            ("4006381333931", self.product), ("Zorvex", self.product), (self.receipt.name, self.receipt),
        ):
            detail = self.search(text)["document_detail"]
            self.assertTrue(detail, text)
            self.assertEqual((detail["model"], detail["id"]), (record._name, record.id), text)

    def test_card(self):
        for text in ("ZLOTA", "ZPACK", "ZRVX"):
            detail = self.search(text)["document_detail"]
            facts = self.facts(detail)
            self.assertTrue(facts["On Hand"].startswith("7 "), text)
            self.assertEqual(facts["Location"], self.stock.display_name)
            self.assertIn((self.receipt._name, self.receipt.id, "Receipt"), [
                (item["model"], item["id"], item["label"]) for item in detail["related_documents"]])
            if text != "ZRVX":
                self.assertIn("Zorvex", facts["Product"])

    def test_delivery_and_expiry(self):
        if "expiration_date" in self.lot._fields:
            self.product.use_expiration_date = True
            self.lot.expiration_date = fields.Datetime.now() - timedelta(days=3)
            expiry = [fact for fact in self.search("ZLOTA")["document_detail"]["facts"] if "Expiry" in fact["label"]]
            self.assertTrue(expiry and expiry[0]["is_late"])
        delivery = self.env["stock.picking"].create({
            "picking_type_id": self.warehouse.out_type_id.id, "location_id": self.stock.id,
            "location_dest_id": self.env.ref("stock.stock_location_customers").id,
            "move_ids": [Command.create({
                "product_id": self.product.id, "product_uom_qty": 2, "location_id": self.stock.id,
                "location_dest_id": self.env.ref("stock.stock_location_customers").id})]})
        delivery.action_confirm()
        delivery.move_ids.move_line_ids.unlink()
        delivery.move_ids.move_line_ids = [Command.create({
            "product_id": self.product.id, "lot_id": self.lot.id, "package_id": self.package.id, "quantity": 2,
            "location_id": self.stock.id, "location_dest_id": delivery.location_dest_id.id})]
        delivery.move_ids.picked = True
        delivery.button_validate()
        self.assertEqual(delivery.state, "done")
        detail = self.search("ZLOTA")["document_detail"]
        self.assertTrue(self.facts(detail)["On Hand"].startswith("5 "))
        self.assertIn(("Delivery", delivery.id), [(item["label"], item["id"]) for item in detail["related_documents"]])

    def test_manufacturing_order(self):
        if "mrp.production" not in self.env:
            self.skipTest("Manufacturing is not installed")
        order = self.env["mrp.production"].create({"product_id": self.product.id, "product_qty": 1})
        worker = new_test_user(self.env, "card.mrp", "mrp.group_mrp_user")

        def orders(user):
            detail = self.search("ZRVX", user)["document_detail"]
            return [item["id"] for item in detail["related_documents"] if item["model"] == "mrp.production"]
        self.assertEqual(orders(worker), [order.id])
        if not has_access(self.env["mrp.production"].with_user(self.user), "read"):
            self.assertFalse(orders(self.user))

    def test_several_matches_show_a_list(self):
        other = self.env["product.product"].create({
            "name": "Quillon", "type": "consu", "is_storable": True, "tracking": "lot"})
        twin = self.env["stock.lot"].create({"name": "ZLOTA", "product_id": other.id})
        response = self.search("ZLOTA")
        self.assertIsNone(response["document_detail"])
        self.assertLessEqual({self.lot.id, twin.id}, {
            row["id"] for row in response["results"] if row["model"] == "stock.lot"})

    def test_results_belong_to_inventory(self):
        rows = {row["model"]: row for row in self.search("ZLOT")["results"]}
        self.assertEqual(rows["stock.lot"]["family"], "inventory")
        self.assertIn("Zorvex", str(rows["stock.lot"]))
        self.assertNotIn("stock.lot", {row["model"] for row in self.search("Zorvex")["results"]},
                         "a product name does not list every lot")
