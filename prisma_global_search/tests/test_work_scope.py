from datetime import timedelta

from lxml import etree

from odoo import Command, fields
from odoo.tests import TransactionCase, new_test_user, tagged

from .test_attention import post_payments
from odoo.addons.prisma_global_search.models import rule_config
from odoo.addons.prisma_global_search.models.compat import filtered_access


@tagged("post_install", "-at_install")
class TestWorkScope(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not {"sale.order", "purchase.order", "stock.picking", "mrp.production", "hr.employee"} <= set(cls.env.registry):
            cls.skipTest(cls, "Sales, Purchase, Inventory, Manufacturing and Employees are needed")
        cls.today = fields.Date.context_today(cls.env.user)
        cls.past = cls.today - timedelta(days=40)
        groups = (
            "sales_team.group_sale_salesman_all_leads,purchase.group_purchase_user,stock.group_stock_user,"
            "mrp.group_mrp_user,account.group_account_invoice")
        cls.boss = new_test_user(cls.env, "scope.boss", groups)
        cls.worker = new_test_user(cls.env, "scope.worker", groups)
        cls.stranger = new_test_user(cls.env, "scope.stranger", groups)
        cls.employees = {}
        for user in (cls.boss, cls.worker, cls.stranger):
            cls.employees[user] = cls.env["hr.employee"].create({"name": user.name, "user_id": user.id})
        middle = cls.env["hr.employee"].create({"name": "Between", "parent_id": cls.employees[cls.boss].id})
        cls.employees[cls.worker].parent_id = middle
        cls.partner = cls.env["res.partner"].create({"name": "Scope partner"})
        cls.product = cls.env["product.product"].create(
            {"name": "Scope part", "type": "consu", "list_price": 10, "standard_price": 4})
        cls.service = cls.env["global.search.rule.service"]
        cls.scopes = cls.env["global.search.work.scope"]
        cls.Rule = cls.env["global.search.rule.config"]

    # -- Helpers ---------------------------------------------------------------

    def tile(self, key, user, scope):
        rule = self.Rule.search([("key", "=", key), ("kind", "=", "attention")])
        self.assertTrue(rule, key)
        alerts = self.service.with_user(user)._attention_alerts(scope)
        return next((alert for alert in alerts if alert["id"] == "configured_rule_%s" % rule.id), None)

    def opened(self, tile, user, action=None):
        """What the list behind a tile shows: its records in order, and its total."""
        action = action or tile["action"]
        Model = self.env[action["res_model"]].with_user(user)
        view_id = action["views"][0][0]
        self.assertTrue(view_id, "a list of its own")
        view = Model.get_view(view_id, "list")
        arch = etree.fromstring(view["arch"])
        self.assertEqual(self.env["ir.ui.view"].browse(view_id).sudo().type, "list")
        records = Model.search(action["domain"], order=arch.get("default_order"))
        rule = self.Rule.search([("name", "=", action["name"]), ("kind", "=", "attention")])
        value = self.scopes._value_field(action["res_model"], rule.check)
        if not value:
            return records, None
        column, currency = value
        self.assertEqual([node.get("sum") for node in arch.findall("field") if node.get("name") == column], ["Total"])
        self.assertNotIn("optional", arch.find("field[@name='%s']" % column).attrib)
        company = self.env.company
        # As Odoo's list adds up amounts in several currencies.
        return records, sum(
            record[currency]._convert(record[column], company.currency_id, company, self.today, round=False)
            for record in records)

    def check(self, key, user, scope, records):
        tile = self.tile(key, user, scope)
        self.assertTrue(tile, (key, scope))
        found, total = self.opened(tile, user)
        found_here = found.filtered(lambda record: record.id in records.ids)
        self.assertEqual(found_here.ids, records.ids, (key, scope))
        self.assertEqual(tile["count"], len(found), (key, scope))
        if tile["value"] is not None:
            self.assertAlmostEqual(tile["value"], total, 2, (key, scope))
        return tile

    def invoice(self, move_type, user=None, price=100, days=40, **values):
        move = self.env["account.move"].create({
            "move_type": move_type, "partner_id": self.partner.id, "invoice_date": self.past, "date": self.past,
            "invoice_date_due": self.today - timedelta(days=days), "invoice_payment_term_id": False,
            "invoice_line_ids": [Command.create({"name": "x", "price_unit": price, "tax_ids": [Command.clear()]})],
            **values})
        move.action_post()
        move.invoice_user_id = user
        return move

    def quotation(self, user, **values):
        return self.env["sale.order"].create({
            "partner_id": self.partner.id, "user_id": user and user.id, "validity_date": self.today,
            "order_line": [Command.create({
                "product_id": self.product.id, "product_uom_qty": 5, "price_unit": 20, "tax_ids": [Command.clear()]})],
            **values})

    def purchase(self, user, quantity=5, price=30):
        return self.env["purchase.order"].create({
            "partner_id": self.partner.id, "user_id": user and user.id,
            "order_line": [Command.create({
                "product_id": self.product.id, "product_qty": quantity, "price_unit": price,
                "tax_ids": [Command.clear()]})]})

    # -- Whose work --------------------------------------------------------------

    def test_customer_invoices(self):
        team = self.env["crm.team"].create({
            "name": "Scope team", "crm_team_member_ids": [Command.create({"user_id": self.boss.id})]})
        other = self.env["crm.team"].create({"name": "Other team"})
        own = self.invoice("out_invoice", self.boss, 100, 10)
        own.team_id = team
        older = self.invoice("out_invoice", self.stranger, 200, 60)
        older.team_id = team
        foreign = self.invoice("out_invoice", self.stranger, 400, 20)
        foreign.team_id = other
        nobody = self.invoice("out_invoice", None, 800, 30)
        nobody.team_id = other
        mine = self.check("overdue_customer_invoices", self.boss, "mine", own)
        self.assertEqual((mine["count"], mine["value"], mine["oldest_days"]), (1, 100, 10))
        self.assertIn("100", mine["value_label"])
        self.assertEqual(mine["action"]["context"]["default_move_type"], "out_invoice", "the list shows the customer")
        self.assertIn(self.env.company.currency_id.name, mine["value_label"])
        records, _total = self.opened(mine, self.boss, mine["unassigned"]["action"])
        self.assertIn(nobody, records)
        self.assertEqual(len(records), mine["unassigned"]["count"])
        self.assertNotIn(foreign, records)
        grouped = self.check("overdue_customer_invoices", self.boss, "team", older + own)
        self.assertEqual((grouped["count"], grouped["value"], grouped["oldest_days"]), (2, 300, 60))
        everything = self.check("overdue_customer_invoices", self.boss, "all", older + nobody + foreign + own)
        self.assertIsNone(everything["unassigned"])

    def test_team_work_without_salesperson_counts_once(self):
        team = self.env["crm.team"].create({"name": "Scope team", "user_id": self.boss.id})
        nobody = self.invoice("out_invoice", None)
        nobody.team_id = team
        tile = self.check("overdue_customer_invoices", self.boss, "team", nobody)
        if tile["unassigned"]:
            self.assertNotIn(nobody, self.opened(tile, self.boss, tile["unassigned"]["action"])[0])

    def test_vendor_bills_follow_the_buyer(self):
        order = self.purchase(self.worker)
        order.button_confirm()
        order.order_line.qty_received = 5
        order.action_create_invoice()
        ordered = order.invoice_ids
        ordered.write({"invoice_date": self.past, "invoice_date_due": self.past, "invoice_payment_term_id": False})
        ordered.action_post()
        self.assertFalse(ordered.invoice_user_id, "Odoo leaves it empty")
        named, nobody = self.invoice("in_invoice", self.boss), self.invoice("in_invoice", None)
        self.check("overdue_vendor_bills", self.worker, "mine", ordered)
        own = self.check("overdue_vendor_bills", self.boss, "mine", named)
        self.assertEqual(own["count"], 1)
        self.assertGreater(own["value"], 0)
        reports = self.check("overdue_vendor_bills", self.boss, "team", ordered)
        self.assertEqual(reports["count"], 1)
        without = self.opened(own, self.boss, own["unassigned"]["action"])[0]
        self.assertIn(nobody, without)
        self.assertNotIn(ordered, without)
        self.assertNotIn(named, without)

    def test_quotations(self):
        teams = self.env["crm.team"].create([
            {"name": user.name, "crm_team_member_ids": [Command.create({"user_id": user.id})]}
            for user in (self.boss, self.worker)])
        own = self.quotation(self.boss, team_id=teams[0].id)
        reported = self.quotation(self.worker, team_id=teams[1].id)
        tile = self.check("expiring_quotations", self.boss, "mine", own)
        self.assertEqual((tile["count"], tile["value"]), (1, 100))
        self.assertEqual(self.check("expiring_quotations", self.boss, "team", own)["count"], 1)
        self.assertIn(reported, self.opened(self.tile("expiring_quotations", self.boss, "all"), self.boss)[0])

    def test_receipts_and_deliveries(self):
        order = self.purchase(self.worker, quantity=5, price=30)
        order.button_confirm()
        receipt = order.picking_ids
        receipt.scheduled_date = self.past
        self.assertNotEqual(receipt.user_id, self.worker)
        tile = self.check("overdue_receipts", self.worker, "mine", receipt)
        self.assertEqual((tile["count"], tile["value"], tile["oldest_days"]), (1, 150, 40))
        self.assertEqual(self.tile("overdue_receipts", self.boss, "team")["count"], 1)
        # Two arrive; the other three are still to come.
        receipt.move_ids.write({"quantity": 2, "picked": True})
        receipt.with_context(skip_backorder=True, cancel_backorder=False).button_validate()
        rest = order.picking_ids.filtered(lambda picking: picking.state != "done")
        rest.scheduled_date = self.past
        self.assertEqual(self.check("overdue_receipts", self.worker, "mine", rest)["value"], 90)

        sale = self.quotation(self.worker)
        sale.order_line.product_uom_qty = 1
        sale.order_line.product_uom_id = self.env.ref("uom.product_uom_dozen")
        sale.order_line.write({"price_unit": 60, "discount": 50})
        sale.action_confirm()
        sale.picking_ids.write({"scheduled_date": self.past, "user_id": self.boss.id})
        tile = self.check("late_deliveries", self.boss, "mine", sale.picking_ids)
        self.assertEqual((tile["count"], tile["value"]), (1, 30))
        sale.picking_ids.user_id = self.worker
        self.assertEqual(self.tile("late_deliveries", self.boss, "team")["count"], 1)

    def test_no_prices_no_value(self):
        sale = self.quotation(self.stranger)
        sale.action_confirm()
        sale.picking_ids.write({"scheduled_date": self.past, "user_id": self.worker.id})
        # May open the delivery, but only their own orders.
        self.worker.group_ids = [Command.set([
            self.env.ref(name).id for name in (
                "base.group_user", "stock.group_stock_user", "sales_team.group_sale_salesman")])]
        lines = filtered_access(sale.order_line.with_user(self.worker), "read")
        tile = self.tile("late_deliveries", self.worker, "mine")
        self.assertEqual((tile["count"], tile["oldest_days"]), (1, 40))
        if lines:
            self.assertEqual(tile["value"], 100)
        else:
            self.assertIsNone(tile["value"])
            self.assertTrue(tile["action"]["context"]["global_search_no_value"])
            self.assertFalse(sale.picking_ids.with_user(self.worker).x_global_search_open_amount)

    def test_manufacturing_has_no_value(self):
        order = self.env["mrp.production"].create({
            "product_id": self.product.id, "date_start": self.past, "user_id": self.worker.id})
        tile = self.check("overdue_manufacturing", self.worker, "mine", order)
        self.assertEqual((tile["count"], tile["value"], tile["oldest_days"]), (1, None, 40))
        missed = self.env["mrp.production"].create({
            "product_id": self.product.id, "date_start": self.today + timedelta(days=5),
            "date_deadline": self.today - timedelta(days=90), "user_id": self.worker.id})
        tile = self.check("overdue_manufacturing", self.worker, "mine", missed + order)
        self.assertEqual(tile["oldest_days"], 90)

    # -- Value -------------------------------------------------------------------

    def test_open_amounts(self):
        post_payments(self.env)
        invoice = self.invoice("out_invoice", self.boss, 100)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids).create({"amount": 40})._create_payments()
        before = self.tile("unreconciled_invoices", self.boss, "mine")
        self.assertEqual(before["scope"], "all", "nobody owns the closing")
        self.assertEqual(self.tile("overdue_customer_invoices", self.boss, "mine")["value"], 60)
        self.invoice("out_refund", self.boss, 25)
        after = self.check("unreconciled_invoices", self.boss, "mine", self.env["account.move"])
        self.assertAlmostEqual(before["value"] - after["value"], 25)
        self.assertEqual(after["count"], before["count"] + 1)
        bills = self.tile("unreconciled_bills", self.boss, "mine") or {"value": 0}
        self.invoice("in_invoice", self.boss, 70)
        self.invoice("in_refund", self.boss, 20)
        self.assertAlmostEqual(
            self.check("unreconciled_bills", self.boss, "mine", self.env["account.move"])["value"] - bills["value"], 50)

    def test_other_currency(self):
        currency = self.env["res.currency"].with_context(active_test=False).search(
            [("id", "!=", self.env.company.currency_id.id)], limit=1)
        currency.active = True
        currency.rate_ids.unlink()
        self.env["res.currency.rate"].create({
            "currency_id": currency.id, "name": self.today - timedelta(days=400), "rate": 4,
            "company_id": self.env.company.id})
        invoice = self.invoice("out_invoice", self.boss, 100, currency_id=currency.id)
        tile = self.check("overdue_customer_invoices", self.boss, "mine", invoice)
        self.assertAlmostEqual(tile["value"], 25)
        self.quotation(self.boss, currency_id=currency.id)
        order = self.env["sale.order"].search([("user_id", "=", self.boss.id)])
        order.currency_id = currency
        self.assertAlmostEqual(
            self.tile("expiring_quotations", self.boss, "mine")["value"], order.amount_total / 4)

    def test_payments_and_bank(self):
        def payment(kind, amount, post):
            record = self.env["account.payment"].create({
                "partner_id": self.partner.id, "amount": amount, "date": self.past, "payment_type": kind})
            if post:
                record.action_post()
            return record
        drafts = payment("inbound", 10, False) + payment("outbound", 30, False)
        self.assertEqual(drafts.mapped("x_global_search_open_amount"), [10, 30])
        self.check("overdue_payments", self.boss, "all", drafts)
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1)
        line = self.env["account.bank.statement.line"].create({
            "journal_id": journal.id, "date": self.past, "payment_ref": "scope", "amount": -25})
        self.assertEqual(line.x_global_search_open_amount, 25)
        self.check("unreconciled_bank", self.boss, "mine", line)
        entries = self.tile("open_months", self.boss, "all")
        self.assertIsNone(entries["value"])
        found = self.env["account.move"].search_count(entries["action"]["domain"])
        self.assertIn(str(found), entries["value_label"])

    def test_large_tables_stay_quick(self):
        self.invoice("out_invoice", self.boss, 100)
        self.invoice("out_invoice", self.boss, 100)
        self.patch(rule_config, "COUNT_LIMIT", 1)
        tile = self.tile("overdue_customer_invoices", self.boss, "mine")
        self.assertEqual((tile["count"], tile["has_more"], tile["value"]), (2, False, 200))

    # -- Empty tiles and the choice ------------------------------------------------

    def test_empty_tile_leads_to_all(self):
        foreign = self.invoice("out_invoice", self.stranger)
        for scope in ("mine", "team"):
            tile = self.tile("overdue_customer_invoices", self.boss, scope)
            self.assertTrue(tile["is_empty"])
            self.assertEqual((tile["count"], tile["value"], tile["age_label"]), (0, None, ""))
            records = self.opened(tile, self.boss)[0]
            self.assertIn(foreign, records)
            self.assertEqual(tile["all_count"], len(records))
        foreign.button_draft()

    def test_choice_is_remembered(self):
        scopes = self.scopes.with_user(self.boss)
        self.assertEqual(scopes._current(), "mine")
        scopes._remember("team")
        self.assertEqual(scopes._current(), "team")
        self.assertEqual(self.scopes.with_user(self.worker)._current(), "mine")
        self.assertEqual(self.boss.with_user(self.boss).global_search_create_mode, "default", "nothing else changes")
        payload = self.env["global.search.manager"].with_user(self.boss).get_zero_query_suggestions()
        self.assertEqual(payload["scope"], "team")
        with self.assertRaises(ValueError):
            scopes._remember("everyone")

    def test_all_never_widens_rights(self):
        self.boss.group_ids = [Command.set([
            self.env.ref(name).id for name in ("base.group_user", "sales_team.group_sale_salesman")])]
        foreign = self.quotation(self.stranger)
        own = self.quotation(self.boss)
        records = self.opened(self.tile("expiring_quotations", self.boss, "all"), self.boss)[0]
        self.assertIn(own, records)
        self.assertNotIn(foreign, records)

    # -- Approvals ---------------------------------------------------------------

    def test_purchase_approval(self):
        self.env.company.write({"po_double_validation": "two_step", "po_double_validation_amount": 50})
        order = self.purchase(self.worker, 5, 30)
        order.with_user(self.worker).button_confirm()
        self.assertEqual(order.state, "to approve")
        for scope in ("mine", "all"):
            self.assertIsNone(self.tile("purchase_approval", self.worker, scope), "approves nothing")
        self.worker.group_ids += self.env.ref("purchase.group_purchase_manager")
        tile = self.check("purchase_approval", self.worker, "mine", order)
        self.assertEqual((tile["section"], tile["unassigned"]), ("approvals", None))
        self.assertGreaterEqual(tile["value"], 150)
        self.assertIn(order, self.opened(self.tile("purchase_approval", self.boss, "team"), self.boss)[0])
        self.assertIsNone(self.tile("purchase_approval", self.boss, "mine"))

    def test_expense_approval(self):
        if "hr.expense" not in self.env:
            self.skipTest("Expenses is not installed")
        asker, approver = self.employees[self.stranger], self.worker
        approver.group_ids += self.env.ref("hr_expense.group_hr_expense_team_approver")
        asker.expense_manager_id = approver
        category = self.env["product.product"].create({"name": "Taxi", "type": "service", "can_be_expensed": True})
        expense = self.env["hr.expense"].create({
            "name": "Taxi", "product_id": category.id, "employee_id": asker.id, "total_amount_currency": 45, "date": self.past})
        self.assertIsNone(self.tile("expense_approval", self.stranger, "mine"))
        expense.with_user(self.stranger).action_submit()
        self.assertEqual(expense.state, "submitted")
        tile = self.check("expense_approval", approver, "mine", expense)
        self.assertEqual((tile["count"], tile["value"], tile["oldest_days"]), (1, 45, 40))
        self.assertIsNone(self.tile("expense_approval", self.stranger, "all"), "their own request is no approval")

    def test_time_off_approval(self):
        if "hr.leave" not in self.env:
            self.skipTest("Time Off is not installed")
        asker, approver = self.employees[self.stranger], self.worker
        approver.group_ids += self.env.ref("hr_holidays.group_hr_holidays_responsible")
        asker.leave_manager_id = approver
        self.stranger.group_ids += self.env.ref("hr_holidays.group_hr_holidays_employee")
        kind = self.env["hr.work.entry.type"].create({
            "name": "Scope leave", "code": "SCOPELEAVE", "requires_allocation": False,
            "leave_validation_type": "manager"})
        monday = self.today + timedelta(days=21 - self.today.weekday())
        leave = self.env["hr.leave"].with_user(self.stranger).create({
            "work_entry_type_id": kind.id, "employee_id": asker.id,
            "request_date_from": monday, "request_date_to": monday})
        self.assertEqual(leave.state, "confirm")
        tile = self.check("time_off_approval", approver, "mine", leave)
        self.assertEqual((tile["count"], tile["value"]), (1, None))
        self.assertIsNone(self.tile("time_off_approval", self.stranger, "all"))
        self.boss.group_ids += self.env.ref("hr_holidays.group_hr_holidays_responsible")
        self.assertTrue(self.tile("time_off_approval", self.boss, "mine") is None
                        or self.tile("time_off_approval", self.boss, "mine")["is_empty"])
        leave.sudo().with_user(approver).action_approve()
        found = self.tile("time_off_approval", approver, "mine")
        self.assertTrue(found is None or found["is_empty"])

    def test_approval_requests(self):
        if "approval.category" not in self.env:
            self.skipTest("Approvals is not installed")
        Category = self.env["approval.category"]
        approver = {"approver_ids": [Command.create({"user_id": self.worker.id})]}
        category = Category.create({
            "name": "Laptops", **(approver if "approver_ids" in Category._fields else {})})
        waiting, open_ = [self.env["approval.request"].create({
            "name": status, "category_id": category.id, "request_owner_id": self.boss.id,
            "request_status": "pending", "date_confirmed": self.past,
            "approver_ids": [Command.create({"user_id": self.worker.id, "status": status})],
        }) for status in ("new", "pending")]
        tile = self.check("request_approval", self.worker, "mine", open_)
        self.assertEqual((tile["count"], tile["value"], tile["oldest_days"]), (1, None, 40))
        self.assertNotIn(waiting, self.opened(tile, self.worker)[0], "another person comes first")
        self.assertIsNone(self.tile("request_approval", self.stranger, "mine"))

    # -- Lists -------------------------------------------------------------------

    def test_lists_are_made_once(self):
        Rule = self.Rule.search([("kind", "=", "attention")])
        views = self.env["ir.ui.view"].search([("name", "like", ".enterprise.search.")])
        self.assertTrue(views)
        before = {view.id: view.write_date for view in views}
        with self.assertNoLogs("odoo.addons.prisma_global_search.models.rule_config", "WARNING"):
            Rule._sync_tile_views()
        self.env.flush_all()
        after = self.env["ir.ui.view"].search([("name", "like", ".enterprise.search.")])
        self.assertEqual({view.id: view.write_date for view in after}, before)
        for rule in Rule:
            for order in range(len(self.scopes._age_fields(rule.provider_id.model_name))):
                self.assertTrue(rule._tile_view(order), rule.key)
        for name in ("sale.order", "account.move", "stock.picking"):
            self.assertNotIn(self.env["ir.ui.view"].default_view(name, "list"), views.ids, "Odoo's list stays")
