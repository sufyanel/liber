"""The flow and the preview of real documents, and who may see them."""
from psycopg2.errors import SerializationFailure

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.prisma_global_search.controllers import search_controller


@tagged("post_install", "-at_install")
class TestDocumentFlow(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["global.search.manager"]
        cls.partner = cls.env["res.partner"].create({"name": "Thornwick Mills"})
        if "product.product" in cls.env:
            cls.product = cls.env["product.product"].create({
                "name": "Thornwick Loom", "type": "consu", "list_price": 100.0,
                **({"invoice_policy": "order"} if "sale.order" in cls.env else {})})

    def _require(self, *models):
        for model in models:
            if model not in self.env:
                self.skipTest("%s is not installed" % model)

    def _require_sale_journal(self):
        self._require("account.move")
        if not self.env["account.journal"].search_count([
                ("type", "=", "sale"), ("company_id", "=", self.env.company.id)]):
            self.skipTest("no chart of accounts")

    def _order(self, quantity=4, confirm=True):
        order = self.env["sale.order"].create({
            "partner_id": self.partner.id,
            "order_line": [
                Command.create({"display_type": "line_section", "name": "Looms"}),
                Command.create({"product_id": self.product.id, "product_uom_qty": quantity}),
            ]})
        if confirm:
            order.action_confirm()
        return order

    def _invoice(self, post=False):
        invoice = self.env["account.move"].create({
            "move_type": "out_invoice", "partner_id": self.partner.id, "invoice_date": fields.Date.today(),
            "invoice_line_ids": [Command.create({"product_id": self.product.id, "price_unit": 50.0, "tax_ids": []})]})
        if post:
            invoice.action_post()
        return invoice

    def _flow(self, record, user=None):
        manager = self.manager.with_user(user) if user else self.manager
        chain = manager.get_document_chain(record._name, record.id)
        self.assertTrue(chain["success"])
        keys = [(node["model"], node["res_id"]) for node in chain["nodes"]]
        self.assertEqual(len(keys), len(set(keys)), "every document once")
        shown = [node["id"] for stage in chain["stages"] for node in stage["nodes"]]
        self.assertCountEqual(shown, [node["id"] for node in chain["nodes"]], "every document in one column")
        ids = {node["id"] for node in chain["nodes"]}
        for edge in chain["edges"]:
            self.assertLessEqual({edge["source"], edge["target"]}, ids)
        self.assertEqual([(node["model"], node["res_id"]) for node in chain["nodes"] if node["is_current"]],
                         [(record._name, record.id)])
        return chain

    def _models(self, chain):
        return {node["model"] for node in chain["nodes"]}

    # -- Flow -------------------------------------------------------------------------

    def test_document_on_its_own(self):
        self._require_sale_journal()
        invoice = self._invoice()
        chain = self._flow(invoice)
        self.assertEqual(len(chain["nodes"]), 1)
        self.assertEqual(chain["edges"], [])
        self.assertEqual([stage["key"] for stage in chain["stages"]], ["billing"])
        self.assertTrue(chain["nodes"][0]["amount"])

    def test_from_order_to_payment(self):
        self._require("sale.order")
        self._require_sale_journal()
        order = self._order()
        invoices = order._create_invoices()
        invoices.action_post()
        order.order_line.filtered("product_id").product_uom_qty = 6
        invoices |= order._create_invoices()
        payment = self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoices[0].ids).create({})._create_payments()
        expected = {("sale.order", order.id), ("account.payment", payment.id),
                    *(("account.move", invoice.id) for invoice in invoices)}
        # The same flow, wherever it is opened.
        for record in (order, invoices[0], invoices[1], payment):
            found = {(node["model"], node["res_id"]) for node in self._flow(record)["nodes"]}
            self.assertLessEqual(expected, found, record)
        chain = self._flow(order)
        self.assertEqual([stage["key"] for stage in chain["stages"] if stage["key"] != "fulfillment"],
                         ["order", "billing", "payment"])
        node_id = {(node["model"], node["res_id"]): node["id"] for node in chain["nodes"]}
        directions = {(edge["source"], edge["target"]) for edge in chain["edges"]}
        self.assertIn((node_id["sale.order", order.id], node_id["account.move", invoices[0].id]), directions)
        self.assertNotIn((node_id["account.move", invoices[0].id], node_id["sale.order", order.id]), directions)

    def test_split_delivery(self):
        self._require("sale.order", "stock.picking")
        order = self._order(quantity=5)
        if "picking_ids" not in order._fields or not order.picking_ids:
            self.skipTest("orders make no deliveries here")
        first = order.picking_ids[0]
        first.move_ids.write({"quantity": 2, "picked": True})
        first.with_context(skip_backorder=True)._action_done()
        self.assertEqual(len(order.picking_ids), 2)
        chain = self._flow(order)
        figures = {node["res_id"]: node["amount"] for node in chain["nodes"] if node["model"] == "stock.picking"}
        self.assertEqual(set(figures), set(order.picking_ids.ids))
        self.assertIn("2", figures[first.id])
        self.assertIn(("sale.order", order.id), {
            (node["model"], node["res_id"]) for node in self._flow(order.picking_ids - first)["nodes"]})

    def test_purchase(self):
        self._require("purchase.order")
        order = self.env["purchase.order"].create({
            "partner_id": self.partner.id,
            "order_line": [Command.create({
                "product_id": self.product.id, "name": "Loom", "product_qty": 3, "price_unit": 10.0,
                "date_planned": fields.Datetime.now()})]})
        order.button_confirm()
        chain = self._flow(order)
        self.assertEqual(chain["stages"][0]["key"], "order")
        if "picking_ids" in order._fields and order.picking_ids:
            self.assertIn("stock.picking", self._models(chain))
            self.assertIn("purchase.order", self._models(self._flow(order.picking_ids)))

    def test_manufacturing(self):
        self._require("mrp.production")
        order = self.env["mrp.production"].create({"product_id": self.product.id, "product_qty": 7})
        order.action_confirm()
        chain = self._flow(order)
        self.assertIn("7", chain["nodes"][0]["amount"])
        self.assertLessEqual(set(order.picking_ids.ids), {
            node["res_id"] for node in chain["nodes"] if node["model"] == "stock.picking"})

    def test_cancelled_and_draft(self):
        self._require("sale.order")
        draft, cancelled = self._order(confirm=False), self._order()
        cancelled._action_cancel()
        self.assertEqual(self._flow(draft)["nodes"][0]["status_tone"], "info")
        node = next(node for node in self._flow(cancelled)["nodes"] if node["is_current"])
        self.assertEqual(node["status_tone"], "danger")

    def test_configured_relation(self):
        """A relation of the settings is followed; one that is switched off is not."""
        self.env["global.search.preset.service"]._sync_presets()
        contacts = self.env["global.search.provider.config"].search([("model_name", "=", "res.partner")])
        relation = self.env["global.search.relation.config"].create({
            "provider_id": contacts.id, "label": "Company", "field_path": "parent_id"})
        child = self.env["res.partner"].create({"name": "Person", "parent_id": self.partner.id, "type": "contact"})
        self.assertIn(self.partner.id, [node["res_id"] for node in self._flow(child)["nodes"]])
        relation.active = False
        self.assertEqual([node["res_id"] for node in self._flow(child)["nodes"]], child.ids)

    # -- Access -----------------------------------------------------------------------

    def test_nothing_without_access(self):
        user = new_test_user(self.env, "thornwick_user", groups="base.group_user")
        manager = self.manager.with_user(user)
        refused = manager.get_document_chain("ir.config_parameter", 1)
        self.assertFalse(refused["success"])
        # Whether a record exists is not given away either.
        self.assertEqual(refused, manager.get_document_chain("ir.config_parameter", 999999999))
        self.assertEqual(refused, manager.get_document_chain("no.such.model", 1))
        self.assertIsNone(manager.get_document_details("ir.config_parameter", 1))
        self.assertIsNone(manager.get_document_details("no.such.model", 1))
        self.assertIsNone(self.manager.get_document_details("res.partner", 999999999))

    def test_record_rules(self):
        self.env["ir.access"].create({"operation": "crud", 
            "name": "Hidden", "model_id": self.env["ir.model"]._get_id("res.partner"),
            "domain": "[('id', '!=', %d)]" % self.partner.id})
        manager = self.manager.with_user(new_test_user(self.env, "thornwick_rule", groups="base.group_user"))
        self.assertIsNone(manager.get_document_details("res.partner", self.partner.id))
        self.assertIsNone(manager._partner_gateway(self.partner.id))
        self.assertFalse(manager.get_document_chain("res.partner", self.partner.id)["success"])

    def test_only_models_of_the_search(self):
        """The browser names the model: one the search never shows is not read,
        even when the user may read it."""
        user = new_test_user(self.env, "thornwick_reader", groups="base.group_user")
        manager = self.manager.with_user(user)
        currency = self.env.company.currency_id
        self.assertTrue(self.env["res.currency"].with_user(user).has_access("read"))
        self.assertNotIn("res.currency", manager._previewable_models())
        self.assertIsNone(manager.get_document_details("res.currency", currency.id))
        self.assertFalse(manager.get_document_chain("res.currency", currency.id)["success"])
        self.assertIn("res.partner", manager._previewable_models())
        self.assertTrue(manager.get_document_details("res.partner", self.partner.id))

    def test_preview_leaves_out_fields_of_other_groups(self):
        self._require("sale.order")
        order = self._order(confirm=False)
        seller = new_test_user(self.env, "thornwick_amounts", groups="sales_team.group_sale_salesman_all_leads")
        manager = self.manager.with_user(seller)
        self.assertTrue(manager.get_document_details("sale.order", order.id)["amount_total"])
        self.patch(type(order)._fields["amount_total"], "groups", "base.group_system")
        self.patch(type(order)._fields["order_line"], "groups", "base.group_system")
        detail = manager.get_document_details("sale.order", order.id)
        self.assertEqual(detail["amount_total"], "")
        self.assertEqual((detail["line_items"], detail["total_lines"]), ([], 0))

    def test_only_the_part_a_user_may_open(self):
        self._require("sale.order")
        self._require_sale_journal()
        order = self._order()
        order._create_invoices().action_post()
        seller = new_test_user(self.env, "thornwick_seller", groups="sales_team.group_sale_salesman_all_leads")
        self.env["ir.access"].search([("model_id.model", "=", "account.move"), ("group_id", "!=", False)]).active = False
        self.assertIn("account.move", self._models(self._flow(order)))
        self.assertNotIn("account.move", self._models(self._flow(order, seller)))

    # -- Preview ----------------------------------------------------------------------

    def test_preview_lines(self):
        """Real lines only: sections are left out, and those of invoices are shown."""
        self._require("sale.order")
        self._require_sale_journal()
        for record in (self._order(quantity=3), self._invoice()):
            detail = self.manager.get_document_details(record._name, record.id)
            self.assertEqual(detail["total_lines"], 1, record)
            self.assertIn("Thornwick Loom", detail["line_items"][0]["product_name"])
            self.assertTrue(detail["line_items"][0]["price_subtotal"])
        # The first draft of a month already gets its number.
        invoice = self.env["account.move"].browse(detail["id"])
        self.assertIn(
            invoice.name if invoice.name not in (False, "/") else detail["model_label"], detail["reference"])

    def test_preview_of_every_searched_model(self):
        for provider in self.manager._get_registered_providers():
            model_name = provider._get_target_model()
            record = self.env[model_name].search([], limit=1)
            if record:
                detail = self.manager.get_document_details(model_name, record.id)
                self.assertTrue(detail["reference"], model_name)
                self.assertTrue(detail["open_action_label"], model_name)
                self._flow(record)

    # -- Requests ---------------------------------------------------------------------

    def test_hostile_input(self):
        for query in ("'; DROP TABLE res_partner; --", "%" * 50, "\\", "\x00abc", "((((", "a" * 5000, "so " + "9" * 400,
                      "<script>alert(1)</script>", "status ", "/", "'", '"', "\u202e abc", "_____"):
            response = self.manager.execute_search(query)
            self.assertTrue(response["success"], repr(query[:30]))

    def test_errors_of_a_request(self):
        controller = search_controller.GlobalSearchController()
        # Messages are in the language of the request, and there is none here.
        self.patch(search_controller, "_", lambda text: text)

        def run(error):
            def fail(request_id):
                raise error
            return controller._execute("test", fail, {"results": []})

        for error, code in (
            (ValueError("x"), "INVALID_REQUEST"), (AccessError("Not yours"), "ACCESS_DENIED"),
            (UserError("Not now"), "NOT_POSSIBLE"),
        ):
            response = run(error)
            self.assertFalse(response["success"])
            self.assertEqual(response["error"]["code"], code)
            self.assertEqual(response["results"], [])
        with self.assertLogs("odoo.addons.prisma_global_search", "ERROR"):
            response = run(RuntimeError("secret detail"))
        self.assertEqual(response["error"]["code"], "INTERNAL_ERROR")
        self.assertNotIn("secret", str(response))
        with self.assertRaises(SerializationFailure):
            run(SerializationFailure())
