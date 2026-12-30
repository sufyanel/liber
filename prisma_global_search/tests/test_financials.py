from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestFinancials(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "account.move" not in cls.env.registry:
            cls.skipTest(cls, "Invoicing is needed")
        cls.company = cls.env["res.company"].create({
            "name": "Figures", "country_id": cls.env.ref("base.us").id, "currency_id": cls.env.ref("base.USD").id})
        cls.env.user.company_ids |= cls.company
        cls.env["account.chart.template"].try_loading("generic_coa", company=cls.company, install_demo=False)
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=cls.company.ids, lang="en_US"))
        cls.service = cls.env["global.search.financials"]
        cls.today = fields.Date.context_today(cls.service)
        # The fiscal year starts two months ago, whatever day the tests run.
        start = cls.today.replace(day=1)
        for _month in range(2):
            start = (start - timedelta(days=1)).replace(day=1)
        cls.start = start
        end = start - timedelta(days=1)
        cls.company.write({"fiscalyear_last_month": str(end.month), "fiscalyear_last_day": 28 if end.month == 2 else end.day})
        cls.accounts = {
            kind: cls.env["account.account"].create({
                "name": kind, "code": "FIG%03d" % index, "account_type": kind,
                "reconcile": kind in ("asset_receivable", "liability_payable")})
            for index, kind in enumerate((
                "asset_cash", "asset_receivable", "asset_fixed", "liability_payable", "equity", "income",
                "expense_direct_cost", "expense"))}

    def entry(self, day, debit, credit, amount, post=True, due=False):
        move = self.env["account.move"].create({"move_type": "entry", "date": day, "line_ids": [
            Command.create({"account_id": self.accounts[debit].id, "debit": amount, "date_maturity": due}),
            Command.create({"account_id": self.accounts[credit].id, "credit": amount})]})
        if post:
            move.action_post()
        return move

    def figures(self, service=None):
        return {card["kind"]: {row["label"]: [cell["text"] for cell in row["cells"]] for row in card["rows"]}
                for card in (self.service if service is None else service)._summary()}

    def test_sections_and_notes_have_no_account(self):
        invoice = self.env["account.move"].create({
            "move_type": "out_invoice", "invoice_date": self.today,
            "partner_id": self.env["res.partner"].create({"name": "Buyer"}).id,
            "invoice_line_ids": [
                Command.create({"display_type": "line_section", "name": "Section"}),
                Command.create({"name": "Work", "price_unit": 100, "tax_ids": False,
                                "account_id": self.accounts["income"].id}),
                Command.create({"display_type": "line_note", "name": "Note"})]})
        invoice.action_post()
        self.assertEqual(self.figures()["cash_and_debts"]["Customers owe"], ["100"])

    def test_figures_of_a_period(self):
        last_month = self.today.replace(day=1) - timedelta(days=1)
        self.entry(last_month, "asset_cash", "income", 500)
        self.entry(self.today, "asset_cash", "income", 70)
        cards = {card["kind"]: card for card in self.service._summary((last_month.replace(day=1), last_month))}
        self.assertEqual([cell["text"] for cell in cards["profit_and_loss"]["rows"][0]["cells"]], ["500"])
        self.assertEqual(cards["financial_position"]["rows"][0]["cells"][0]["text"], "500", "at the end of the period")
        self.assertNotIn("of which overdue", [row["label"] for row in cards["cash_and_debts"]["rows"]])
        action = cards["profit_and_loss"]["action"]
        if action["type"] == "ir.actions.act_window":
            lines = self.env["account.move.line"].search(action["domain"])
            self.assertEqual(-sum(lines.mapped("balance")), 500, "the list adds up to the card")

    def test_report_opens_on_the_dates_of_the_card(self):
        if not self.env.ref("account_reports.action_account_report_pl", raise_if_not_found=False):
            self.skipTest("the reports of Odoo Enterprise are not installed")
        last_month = self.today.replace(day=1) - timedelta(days=1)
        first = last_month.replace(day=1)
        self.entry(last_month, "asset_cash", "income", 500)
        self.entry(self.today, "asset_cash", "income", 70)
        year = self.company.compute_fiscalyear_dates(self.today)["date_from"]
        for period, start, end in (
            ((first, last_month), first, last_month), ((None, last_month), last_month, last_month),
            (None, year, self.today),
        ):
            with self.subTest(period=period):
                cards = {card["kind"]: card["action"] for card in self.service._summary(period)}
                for kind, dates in (("profit_and_loss", (start, end)), ("financial_position", (end, end))):
                    self.assertEqual(cards[kind]["type"], "ir.actions.client")
                    params = cards[kind]["params"]
                    self.assertTrue(params["ignore_session"])
                    chosen = params["options"]["date"]
                    self.assertEqual((chosen["date_from"], chosen["date_to"]), tuple(map(str, dates)))

    def test_figures(self):
        self.assertFalse(self.service._summary(), "no entries, no figures")
        before = self.start - timedelta(days=20)
        self.entry(before, "asset_cash", "equity", 10000)
        self.entry(before, "asset_cash", "income", 700)  # last fiscal year
        self.entry(self.start, "asset_receivable", "income", 5000, due=self.start)
        self.entry(self.today, "asset_receivable", "income", 3000, due=self.today + timedelta(days=30))
        self.entry(self.today, "expense_direct_cost", "liability_payable", 1000)
        self.entry(self.today, "expense", "asset_cash", 4000)
        self.entry(self.today, "asset_fixed", "asset_cash", 2000)
        self.entry(self.today, "asset_cash", "income", 99999, post=False)
        figures = self.figures()
        self.assertEqual(figures["profit_and_loss"], {
            "Revenue": ["3,000", "8,000"], "Cost of revenue": ["1,000", "1,000"],
            "Expenses": ["4,000", "4,000"], "Net profit": ["-2,000", "3,000"]})
        # Assets: cash 4,700, customers 8,000, equipment 2,000.
        self.assertEqual(figures["financial_position"], {
            "Assets": ["14,700"], "Liabilities": ["1,000"], "Working capital": ["11,700"], "Equity": ["13,700"]})
        self.assertEqual(figures["cash_and_debts"], {
            "Bank and cash": ["4,700"], "Customers owe": ["8,000"], "of which overdue": ["5,000"],
            "Owed to vendors": ["1,000"]})
        card = self.service._summary()[0]
        self.assertTrue(card["rows"][-1]["cells"][0]["negative"])
        self.assertEqual(card["unit"], "USD")
        if card["action"].get("res_model") == "account.move.line":
            lines = self.env["account.move.line"].search(card["action"]["domain"])
            self.assertEqual(-sum(lines.mapped("balance")), 3000)

    def test_large_amounts_and_other_currency(self):
        self.entry(self.today, "asset_cash", "income", 250000000)
        card = self.service._summary()[0]
        self.assertEqual((card["unit"], card["rows"][0]["cells"][0]["text"]), ("USD thousands", "250,000"))
        euro = self.env.ref("base.EUR")
        euro.active = True
        other = self.env["res.company"].create({"name": "Euro", "currency_id": euro.id})
        self.env.user.company_ids |= other
        self.env["res.currency.rate"].create({
            "currency_id": self.env.ref("base.USD").id, "company_id": other.id, "name": self.today, "rate": 2})
        service = self.service.with_context(allowed_company_ids=[other.id, self.company.id])
        card = service._summary()[0]
        self.assertEqual((card["unit"], card["rows"][0]["cells"][0]["text"]), ("EUR thousands", "125,000"))

    def test_only_for_those_with_access_to_the_books(self):
        self.entry(self.today, "asset_cash", "income", 10)
        for groups, allowed in (
            ("base.group_user", False), ("sales_team.group_sale_manager", False),
            ("account.group_account_invoice", False), ("account.group_account_readonly", True),
            ("account.group_account_manager", True),
        ):
            user = new_test_user(self.env, "figures.%s" % groups, groups, company_id=self.company.id,
                                 company_ids=[Command.set(self.company.ids)])
            with self.subTest(groups):
                payload = self.env["global.search.manager"].with_user(user).get_zero_query_suggestions()
                self.assertEqual(bool(payload["financials"]), allowed)
                self.assertFalse({"quick_actions", "contextual_suggestions"} & set(payload))

    def report(self, kind):
        return self.env["global.search.financial.report"].with_context(active_test=False).search([("kind", "=", kind)])

    def test_reports_are_chosen(self):
        self.entry(self.today, "asset_cash", "income", 10)
        self.assertEqual(list(self.figures()), ["profit_and_loss", "financial_position", "cash_and_debts"])
        self.report("profit_and_loss").active = False
        self.report("cash_and_debts").write({"sequence": 1, "name": "Money"})
        self.assertEqual(list(self.figures()), ["cash_and_debts", "financial_position"])
        self.assertEqual(self.service._summary()[0]["title"], "Money")
        self.report("profit_and_loss").unlink()
        self.env["global.search.preset.service"]._sync_presets()
        self.assertFalse(self.report("profit_and_loss"), "deleted stays deleted")

    def test_aged(self):
        for days, amount in ((-5, 100), (0, 10), (10, 200), (31, 300), (90, 400), (91, 500)):
            due = self.today - timedelta(days=days)
            self.entry(self.today, "asset_receivable", "income", amount, due=due)
        move = self.entry(self.today, "expense", "liability_payable", 70, post=False)
        move.line_ids.filtered("credit").date_maturity = self.today - timedelta(days=3)
        move.action_post()
        (self.report("aged_receivables") + self.report("aged_payables")).active = True
        figures = self.figures()
        self.assertEqual(figures["aged_receivables"], {
            "Not due": ["110"], "1 to 30 days late": ["200"], "31 to 90 days late": ["700"],
            "Over 90 days late": ["500"], "Total": ["1,510"]})
        self.assertEqual(figures["aged_payables"]["1 to 30 days late"], ["70"])

    def test_any_report_of_odoo(self):
        Report = self.env["global.search.financial.report"]
        action = self.env["ir.actions.act_window"].create({
            "name": "Partners", "res_model": "res.partner", "view_mode": "list"})
        menu = self.env["ir.ui.menu"].create({
            "name": "Partners", "action": "ir.actions.act_window,%s" % action.id,
            "parent_id": self.env["ir.ui.menu"].create({"name": "Links"}).id})
        with self.assertRaises(ValidationError):
            Report.create({"name": "Nothing", "kind": "action"})
        report = Report.create({"name": "Partners", "kind": "action", "menu_id": menu.id})
        books = new_test_user(self.env, "link.books", "account.group_account_readonly")
        sales = new_test_user(self.env, "link.sales", "sales_team.group_sale_manager")

        def titles(user):
            return [card["title"] for card in self.service.with_user(user)._summary()]
        # Whoever has the menu gets the tile; figures need accounting.
        self.assertIn("Partners", titles(books))
        self.assertEqual(titles(sales), ["Partners"])
        card = self.service.with_user(sales)._summary()[0]
        self.assertEqual(card["action"]["res_model"], "res.partner")
        menu.group_ids = self.env.ref("account.group_account_readonly")
        self.assertFalse(titles(sales))
        self.assertIn("Partners", titles(books))
        menu.write({"group_ids": False})
        menu.parent_id.group_ids = self.env.ref("base.group_system")
        self.assertFalse(titles(sales), "a menu inside a hidden menu is hidden")
        menu.parent_id.group_ids = False
        self.assertEqual(titles(sales), ["Partners"])
        menu.group_ids = self.env.ref("base.group_system")
        self.assertFalse(titles(sales), "the rules of the menu count")
        menu.group_ids = False
        action.res_model = "ir.config_parameter"
        self.env.transaction.invalidate_ormcache()
        self.assertFalse(titles(sales), "and those of the records")
        menu.unlink()
        self.assertFalse(report.exists())

    def test_own_reports(self):
        Report = self.env["global.search.financial.report"]
        self.entry(self.today, "asset_cash", "income", 100)
        books = new_test_user(self.env, "own.books", "account.group_account_readonly")
        other = new_test_user(self.env, "own.other", "account.group_account_readonly")
        plain = new_test_user(self.env, "own.plain", "base.group_user")

        def kinds(user):
            return [card["kind"] for card in self.service.with_user(user)._summary()]
        shown = ["profit_and_loss", "financial_position", "cash_and_debts"]
        self.assertEqual(kinds(books), shown)
        action = books.with_user(books).action_global_search_reports()
        self.assertEqual(action["domain"], [("user_id", "=", books.id)])
        own = Report.with_user(books).with_context(active_test=False).search(action["domain"])
        self.assertEqual(len(own), len(Report.with_context(active_test=False).search([("user_id", "=", False)])))
        own.filtered(lambda report: report.kind == "cash_and_debts").active = False
        self.assertEqual(kinds(books), shown[:2])
        self.assertEqual(kinds(other), shown, "a choice is personal")
        # Opening it again keeps the choice.
        books.with_user(books).action_global_search_reports()
        self.assertEqual(kinds(books), shown[:2])
        # None shown is a choice too.
        own.active = False
        self.assertEqual(kinds(books), [])
        Report.with_user(books).browse().action_restore_defaults()
        self.assertEqual(kinds(books), shown)

        # Nobody changes the settings or somebody else's reports.
        defaults = Report.search([("user_id", "=", False)], limit=1)
        mine = Report.with_context(active_test=False).search([("user_id", "=", books.id)], limit=1)
        for record in (defaults, mine):
            with self.assertRaises(AccessError):
                record.with_user(other).write({"name": "Mine now"})
        with self.assertRaises(AccessError):
            mine.with_user(other).read(["name"])
        for owner in (False, books.id):
            with self.assertRaises(AccessError):
                Report.with_user(other).create({"name": "X", "kind": "cash_and_debts", "user_id": owner})

        # Own reports are limited to what the user has access to.
        plain.with_user(plain).action_global_search_reports()
        self.assertFalse(Report.with_context(active_test=False).search([("user_id", "=", plain.id)]).filtered(
            lambda report: report.kind != "action"))
        with self.assertRaises(ValidationError):
            Report.with_user(plain).create({"name": "P", "kind": "profit_and_loss", "user_id": plain.id})
        Menu = self.env["ir.ui.menu"].with_user(plain)
        visible = Menu.search([("action", "!=", False), ("global_search_visible", "=", True)])
        self.assertTrue(visible)
        self.assertEqual(
            [key for key, _label in Report.with_user(plain).fields_get(["kind"])["kind"]["selection"]], ["action"])
        self.assertEqual(len(Report.with_user(books).fields_get(["kind"])["kind"]["selection"]), 6)
        reports = [("global_search_report", "=", True), ("global_search_visible", "=", True)]
        analysis = self.env.ref("sale.menu_report_product_all", raise_if_not_found=False) or self.env["ir.ui.menu"]
        seller = new_test_user(self.env, "own.seller", "sales_team.group_sale_manager")
        offered = self.env["ir.ui.menu"].with_user(seller).search(reports)
        self.assertLessEqual(set(analysis.ids), set(offered.ids))
        self.assertNotIn("res.partner", [menu.action.res_model for menu in offered.sudo()
                                         if menu.action and menu.action.type == "ir.actions.act_window"])
        self.assertFalse(Menu.search(reports) & analysis)
        self.assertLessEqual(set(visible.ids), set(Menu._visible_menu_ids()))
        self.assertNotIn(self.env.ref("base.menu_action_res_users").id, visible.ids)
        with self.assertRaises(ValidationError):
            Report.with_user(plain).create({
                "name": "Users", "kind": "action", "user_id": plain.id,
                "menu_id": self.env.ref("base.menu_action_res_users").id})

    def test_accounts_not_in_search(self):
        account = self.env["account.account"].create({
            "name": "Zorblax Reserve", "code": "ZQ4711", "account_type": "equity"})
        self.env["global.search.preset.service"]._sync_presets()
        self.assertFalse(self.env["global.search.provider.config"].with_context(active_test=False).search(
            [("model_name", "=", "account.account")]))
        for query in ("zorblax", "ZQ4711"):
            rows = self.env["global.search.manager"].execute_search(query, limit=25)["results"]
            self.assertNotIn(("account.account", account.id), [(row["model"], row["id"]) for row in rows])
