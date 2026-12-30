from datetime import timedelta

from odoo import Command, fields
from odoo.tests import TransactionCase, new_test_user, tagged


def post_payments(env):
    """Give payments a journal entry, as with an outstanding account. Without one, which
    is the default of Odoo Enterprise, an invoice stays open until the bank is matched."""
    account = env["account.account"].create({
        "name": "Outstanding", "code": "ES9001", "account_type": "asset_current", "reconcile": True})
    env["account.payment.method.line"].search(
        [("journal_id.company_id", "=", env.company.id)]).payment_account_id = account


@tagged("post_install", "-at_install")
class TestAttention(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not {"account.move", "stock.picking", "mrp.production"} <= set(cls.env.registry):
            cls.skipTest(cls, "Invoicing, Inventory and Manufacturing are needed")
        cls.today = fields.Date.context_today(cls.env.user)
        cls.past = cls.today - timedelta(days=40)
        cls.future = cls.today + timedelta(days=40)
        cls.partner = cls.env["res.partner"].create({"name": "Attention partner"})
        cls.product = cls.env["product.product"].create({"name": "Attention part", "type": "consu"})
        cls.service = cls.env["global.search.rule.service"]
        cls.Rule = cls.env["global.search.rule.config"]

    def records(self, key, user=None):
        """Records behind an item; an item without any is not shown."""
        rule = self.Rule.search([("key", "=", key), ("kind", "=", "attention")])
        self.assertTrue(rule, key)
        found = rule.with_user(user or self.env.user)._resolve()
        return self.env[found[0]].search(found[1]) if found else None

    def assertItem(self, key, included, excluded):
        records = self.records(key)
        for record in included:
            self.assertIn(record, records, key)
        for record in excluded:
            self.assertNotIn(record, records, key)

    def picking(self, code, day):
        kind = self.env["stock.picking.type"].search(
            [("code", "=", code), ("company_id", "=", self.env.company.id)], limit=1)
        picking = self.env["stock.picking"].create({
            "partner_id": self.partner.id, "picking_type_id": kind.id,
            "location_id": kind.default_location_src_id.id or self.env.ref("stock.stock_location_suppliers").id,
            "location_dest_id": kind.default_location_dest_id.id or self.env.ref("stock.stock_location_customers").id,
            "move_ids": [Command.create({
                "product_id": self.product.id, "product_uom_qty": 1,
                "location_id": kind.default_location_src_id.id or self.env.ref("stock.stock_location_suppliers").id,
                "location_dest_id": kind.default_location_dest_id.id
                or self.env.ref("stock.stock_location_customers").id})],
        })
        picking.action_confirm()
        picking.scheduled_date = day
        return picking

    def invoice(self, move_type, due, post=True, day=None):
        move = self.env["account.move"].create({
            "move_type": move_type, "partner_id": self.partner.id, "invoice_date": day or self.past,
            "date": day or self.past, "invoice_date_due": due, "invoice_payment_term_id": False,
            "invoice_line_ids": [Command.create({"name": "x", "price_unit": 100, "tax_ids": [Command.clear()]})],
        })
        if post:
            move.action_post()
        return move

    def test_transfers(self):
        late_in, late_out = self.picking("incoming", self.past), self.picking("outgoing", self.past)
        next_in = self.picking("incoming", self.future)
        self.assertItem("overdue_receipts", [late_in], [late_out, next_in])
        self.assertItem("late_deliveries", [late_out], [late_in])
        late_in.action_cancel()
        self.assertItem("overdue_receipts", [], [late_in])

    def test_manufacturing(self):
        def order(**dates):
            production = self.env["mrp.production"].create({"product_id": self.product.id, "product_qty": 1})
            production.write(dates)
            return production
        late = order(date_start=self.past)
        missed = order(date_start=self.future, date_deadline=self.past)
        planned = order(date_start=self.future, date_deadline=self.future)
        self.assertItem("overdue_manufacturing", [late, missed], [planned])
        late.action_cancel()
        self.assertItem("overdue_manufacturing", [missed], [late])

    def test_bills_and_invoices(self):
        post_payments(self.env)
        late, due_later = self.invoice("in_invoice", self.past), self.invoice("in_invoice", self.future)
        draft, sale = self.invoice("in_invoice", self.past, post=False), self.invoice("out_invoice", self.past)
        self.assertItem("overdue_vendor_bills", [late], [due_later, draft, sale])
        self.assertItem("overdue_customer_invoices", [sale], [late])
        self.assertItem("unreconciled_bills", [late, due_later], [draft, sale])
        self.assertItem("unreconciled_invoices", [sale], [late])
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=late.ids).create({"amount": 40})._create_payments()
        self.assertEqual(late.payment_state, "partial")
        self.assertItem("overdue_vendor_bills", [late], [])
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=late.ids).create({})._create_payments()
        self.assertItem("overdue_vendor_bills", [], [late])
        self.assertItem("unreconciled_bills", [], [late])

    def test_in_payment(self):
        """A payment that waits for the bank: Odoo no longer calls the bill overdue."""
        self.env["account.payment.method.line"].search([]).payment_account_id = False
        bill = self.invoice("in_invoice", self.past)
        self.assertItem("overdue_vendor_bills", [bill], [])
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=bill.ids).create({})._create_payments()
        self.assertIn(bill.payment_state, ("in_payment", "paid"))
        self.assertItem("overdue_vendor_bills", [], [bill])

    def test_payments(self):
        def payment(day, post):
            record = self.env["account.payment"].create({
                "partner_id": self.partner.id, "amount": 10, "date": day, "payment_type": "outbound",
                "partner_type": "supplier"})
            if post:
                record.action_post()
            return record
        draft, sent = payment(self.future, False), payment(self.past, True)
        self.assertItem("overdue_payments", [draft], [])
        self.assertEqual(sent in self.records("overdue_payments"), not sent.is_matched)
        self.assertItem("unreconciled_payments", [sent], [draft])
        bill = self.invoice("in_invoice", self.past)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=bill.ids).create({})._create_payments()
        paid = self.env["account.payment"].search([("partner_id", "=", self.partner.id)]) - draft - sent
        self.assertTrue(paid)
        self.assertItem("unreconciled_payments", [], paid)

    def test_bank_and_journal_items(self):
        journal = self.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "=", self.env.company.id)], limit=1)
        line = self.env["account.bank.statement.line"].create({
            "journal_id": journal.id, "date": self.past, "payment_ref": "attention", "amount": 25})
        self.assertItem("unreconciled_bank", [line], [])
        account = self.env["account.account"].create({
            "name": "Attention transfer", "code": "ATT001", "account_type": "asset_current", "reconcile": True})
        entry = self.env["account.move"].create({"move_type": "entry", "date": self.past, "line_ids": [
            Command.create({"account_id": account.id, "debit": 5, "name": "a"}),
            Command.create({"account_id": account.id, "credit": 5, "name": "b"}),
        ]})
        self.assertItem("unreconciled_items", [], entry.line_ids)
        entry.action_post()
        invoice = self.invoice("out_invoice", self.past)
        self.assertItem("unreconciled_items", entry.line_ids, [*invoice.line_ids, *line.move_id.line_ids])
        entry.line_ids.reconcile()
        self.assertItem("unreconciled_items", [], entry.line_ids)

    def test_closing(self):
        company = self.env["res.company"].create({"name": "Attention closing", "country_id": self.env.ref("base.us").id})
        self.env.user.company_ids |= company
        self.env["account.chart.template"].try_loading("generic_coa", company=company, install_demo=False)
        env = self.env(context=dict(self.env.context, allowed_company_ids=company.ids))
        checks = env["global.search.attention.check"]
        self.assertFalse(env["account.move"].search_count(checks._run("open_months")[1]), "nothing to close")

        month_end = checks._last_month_end()
        first = (month_end.replace(day=1) - timedelta(days=1)).replace(day=1)
        accounts = env["account.account"].search([
            ("account_type", "in", ("expense", "income")), ("company_ids", "in", company.ids)], limit=2)
        move = env["account.move"].create({"move_type": "entry", "date": first, "line_ids": [
            Command.create({"account_id": accounts[0].id, "debit": 5, "name": "a"}),
            Command.create({"account_id": accounts[-1].id, "credit": 5, "name": "b"})]})
        self.assertIn(move, env["account.move"].search(checks._run("draft_entries")[1]))
        move.action_post()
        self.assertNotIn(move, env["account.move"].search(checks._run("draft_entries")[1]))
        self.assertEqual(checks._count_periods("open_months", checks._run("open_months")[1]), 2)
        company.fiscalyear_lock_date = first.replace(day=28) + timedelta(days=4) - timedelta(
            days=(first.replace(day=28) + timedelta(days=4)).day)
        self.assertFalse(checks._count_periods("open_months", checks._run("open_months")[1]), "no entries left open")
        company.fiscalyear_lock_date = month_end
        self.assertIsNone(checks._run("open_months"))

        company.fiscalyear_lock_date = False
        year_start = company.compute_fiscalyear_dates(self.today)["date_from"]
        old = move.copy({"date": year_start - timedelta(days=400)})
        old.action_post()
        self.assertEqual(checks._count_periods("open_years", checks._run("open_years")[1]), 2)
        company.fiscalyear_lock_date = year_start - timedelta(days=1)
        self.assertIsNone(checks._run("open_years"))

    def test_start_screen(self):
        self.invoice("in_invoice", self.past)
        self.picking("incoming", self.past)
        alerts = {alert["title"]: alert for alert in self.service._attention_alerts("all")}
        self.assertEqual(alerts["Overdue Vendor Bills"]["section"], "financials")
        self.assertEqual(alerts["Overdue Receipts"]["section"], "operations")
        for alert in alerts.values():
            action = alert["action"]
            if alert["title"] not in ("Months Not Closed", "Fiscal Years Not Closed"):
                self.assertEqual(self.env[action["res_model"]].search_count(action["domain"], limit=999), alert["count"])
        self.assertEqual(alerts.get("Closing Tasks Due"), None, "Odoo Enterprise only")

    def test_everyone_sees_their_own_work(self):
        self.invoice("in_invoice", self.past)
        self.picking("incoming", self.past)
        nobody = new_test_user(self.env, "attention.nobody", "base.group_user")
        stock = new_test_user(self.env, "attention.stock", "stock.group_stock_user")
        sales = new_test_user(self.env, "attention.sales", "sales_team.group_sale_manager")
        books = new_test_user(self.env, "attention.books", "account.group_account_invoice")

        def titles(user):
            return {alert["title"]: alert["section"] for alert in self.service.with_user(user)._attention_alerts("all")}
        # Every employee has activities and to-dos.
        self.assertFalse(set(titles(nobody)) - {"Overdue Tasks", "Overdue Activities"})
        self.assertIn("Overdue Receipts", titles(stock))
        self.assertNotIn("closing", titles(stock).values())
        self.assertNotIn("closing", titles(sales).values())
        self.assertNotIn("Overdue Payments", titles(sales))
        self.assertIn("Overdue Vendor Bills", titles(books))
        self.assertIn("closing", titles(books).values())

    def test_typed_question(self):
        late = self.picking("incoming", self.past)
        production = self.env["mrp.production"].create({"product_id": self.product.id, "date_start": self.past})
        worker = new_test_user(self.env, "attention.worker", "stock.group_stock_user,mrp.group_mrp_user")
        for query, record in (("overdue receipts", late), ("overdue manufacturing orders", production)):
            response = self.env["global.search.manager"].with_user(worker).execute_search(query, limit=50)
            self.assertTrue(response["parsed_shorthand"].get("is_intent"), query)
            self.assertEqual({row["model"] for row in response["results"]}, {record._name})

    def test_switched_off_rule_stays_off(self):
        rule = self.Rule.search([("key", "=", "overdue_receipts")])
        rule.active = False
        self.env["global.search.preset.service"]._sync_presets()
        self.assertFalse(rule.active)
        self.assertEqual(self.Rule.with_context(active_test=False).search_count([("key", "=", "overdue_receipts")]), 1)
