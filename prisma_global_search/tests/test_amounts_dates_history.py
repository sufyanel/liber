from datetime import date

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.prisma_global_search.models import presentation, search_text
from odoo.addons.prisma_global_search.models.query_interpreter import (
    GlobalQueryInterpreter,
)


@tagged("post_install", "-at_install")
class TestAmountAndDateSyntax(TransactionCase):
    today = date(2026, 12, 24)

    def parse(self, text, **locale):
        return search_text.parse_syntax(text, self.today, locale=search_text.Locale(**locale))

    def test_exact_amounts(self):
        for text in ("31,750", "$31,750", "$ 31,750", "31750 AED", "AED 31750", "amount:31750", "total 31750",
                     "=31750"):
            with self.subTest(text):
                syntax = self.parse(text, currencies=("AED",))
                low, below = syntax.exact_amount
                self.assertTrue(low <= 31750 < below and low <= 31750.40 < below)
                self.assertEqual(syntax.tokens, [])
        low, below = self.parse("$31,750.00").exact_amount
        self.assertFalse(low <= 31750.40 < below, "typed cents are meant")
        self.assertEqual(self.parse("azure $31,750").text, "azure")

    def test_numbers_that_are_not_marked_as_amounts_stay_text(self):
        for text in ("31750", "S00026", "INV/2026/00004", "+971 4 555 1234", "pipe 1/2", "5 m cable", "2026"):
            with self.subTest(text):
                self.assertFalse(self.parse(text).has_filters)
                self.assertEqual(self.parse(text).text, text)
        self.assertIsNone(search_text.bare_amount("26"))
        self.assertIsNone(search_text.bare_amount("S00026"))
        self.assertTrue(search_text.bare_amount("31750"))

    def test_number_separators_follow_the_language(self):
        self.assertEqual(search_text.parse_number("31.750,50", "."), 31750.5)
        self.assertEqual(search_text.parse_number("31.750", ","), 31750)
        self.assertEqual(search_text.parse_number("31.750", "."), 31.75)
        self.assertEqual(search_text.parse_number("1,23,456.50", "."), 123456.5)

    def test_amount_ranges(self):
        self.assertEqual(self.parse("between 100 and 900").amounts, [(">=", 100), ("<=", 900)])
        self.assertEqual(self.parse("5..10k").amounts, [(">=", 5000), ("<=", 10000)])
        self.assertEqual(self.parse("over $5,000").amounts, [(">", 5000)])

    def test_dates(self):
        day = date(2026, 12, 24)
        for text in ("12/24/2026", "24/12/2026", "24.12.2026", "2026-12-24", "2026/12/24", "24 Dec 2026",
                     "Dec 24, 2026", "24th december", "dec 24", "on 12/24/2026", "today"):
            with self.subTest(text):
                syntax = self.parse(text)
                self.assertEqual((syntax.date_from, syntax.date_to, syntax.text), (day, day, ""))
        cases = {
            "dec 25": (date(2025, 12, 25), date(2025, 12, 25)),  # not yet this year
            "since 1 dec": (date(2026, 12, 1), None),
            "before jan 2026": (None, date(2025, 12, 31)),
            "in november": (date(2026, 11, 1), date(2026, 11, 30)),
            "in 2025": (date(2025, 1, 1), date(2025, 12, 31)),
            "q1 2026": (date(2026, 1, 1), date(2026, 3, 31)),
            "next week": (date(2026, 12, 28), date(2027, 1, 3)),
            "1 dec to 24 dec": (date(2026, 12, 1), day),
            "2026-01-01..2026-03-31": (date(2026, 1, 1), date(2026, 3, 31)),
            "between 1.12.2026 and 24.12.2026": (date(2026, 12, 1), day),
        }
        for text, period in cases.items():
            with self.subTest(text):
                syntax = self.parse(text)
                self.assertEqual((syntax.date_from, syntax.date_to), period)
                self.assertFalse(syntax.amounts or syntax.exact_amount or syntax.text)

    def test_every_way_to_write_a_day(self):
        day = date(2026, 12, 20)
        for text in ("12/20/2026", "20/12/2026", "20.12.2026", "20-12-2026", "20/12/26", "12/20", "20/12",
                     "dec 20", "20 dec", "20-dec", "20-Dec-2026", "20/dec/26", "20 dec 26", "dec 20 '26",
                     "20th of december", "the 20th of december, 2026", "Sunday, 20 December 2026",
                     "2026-dec-20", "20 / 12 / 2026"):
            with self.subTest(text):
                syntax = self.parse(text)
                self.assertEqual((syntax.date_from, syntax.date_to, syntax.text), (day, day, ""))
        for text in ("20dec", "dec20", "20dec2026", "20-12-26", "20.12.26", "20.12", "20 12 2026",
                     "20122026", "20261220", "decem 20"):
            with self.subTest(text):
                self.assertFalse(self.parse(text).date_from, "first a name or a number")
                syntax = search_text.parse_syntax(text, self.today, loose=True)
                self.assertEqual((syntax.date_from, syntax.date_to, syntax.text), (day, day, ""))

    def test_sizes_and_names_are_not_dates(self):
        for text in ("3/4", "1/2", "5/16"):
            with self.subTest(text):
                self.assertEqual(self.parse(text).text, text)
                self.assertTrue(search_text.parse_syntax(text, self.today, loose=True).date_from)
        self.assertEqual(self.parse("on 3/4").date_from, date(2026, 3, 4))
        for text in ("marc", "marc demo", "sun power", "jan smith", "may flower"):
            with self.subTest(text):
                self.assertFalse(search_text.parse_syntax(text, self.today, loose=True).has_filters)
        french = search_text.Locale(day_first=True, months=(("juin", 6), ("juillet", 7)))
        self.assertFalse(search_text.parse_syntax("5 jui", self.today, locale=french, loose=True).date_from)

    def test_ranges_share_year_and_day_order(self):
        for text, period in {
            "1-24 dec": (date(2026, 12, 1), date(2026, 12, 24)),
            "dec 20-26": (date(2026, 12, 20), date(2026, 12, 26)),
            "20 dec to 5 jan": (date(2026, 12, 20), date(2027, 1, 5)),
            "1 dec to 24 dec 2025": (date(2025, 12, 1), date(2025, 12, 24)),
            "1/12/2026 - 24/12/2026": (date(2026, 12, 1), date(2026, 12, 24)),
        }.items():
            with self.subTest(text):
                syntax = self.parse(text)
                self.assertEqual((syntax.date_from, syntax.date_to), period)

    def test_ambiguous_dates_follow_the_language(self):
        self.assertEqual(self.parse("3/4/2026").date_from, date(2026, 3, 4))
        self.assertEqual(self.parse("3/4/2026", day_first=True).date_from, date(2026, 4, 3))
        self.assertEqual(self.parse("24 dezember 2026", months=(("dezember", 12),)).date_from, self.today)

    def test_names_and_impossible_dates_stay_text(self):
        for text in ("june", "may", "2026-02-31", "12/24.2026", '"march 2026"'):
            with self.subTest(text):
                self.assertFalse(self.parse(text).has_filters)

    def test_document_names_keep_the_words_of_a_date(self):
        def residual(query):
            return GlobalQueryInterpreter.detect_intent(query, self.today)["residual"]
        self.assertEqual(residual("invoices from 1 dec for azure"), "from 1 dec azure")
        self.assertEqual(residual("orders in june"), "in june")
        self.assertEqual(residual("invoices for azure"), "azure")


@tagged("post_install", "-at_install")
class TestAmountAndDateSearch(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not {"sale.order", "account.move", "purchase.order"} <= set(cls.env.registry):
            cls.skipTest(cls, "Sales, Invoicing and Purchase are needed")
        cls.manager = cls.env["global.search.manager"]
        cls.partner = cls.env["res.partner"].create({"name": "Quillon Amounts"})
        cls.product = cls.env["product.product"].create({
            "name": "Quillon part", "type": "service", "list_price": 1, "taxes_id": False,
            "supplier_taxes_id": False})
        cls.tax = cls.env["account.tax"].create({
            "name": "Quillon 10%", "amount": 10, "type_tax_use": "sale"})
        line = {"product_id": cls.product.id, "name": "part"}
        cls.order = cls.env["sale.order"].create({
            "partner_id": cls.partner.id, "date_order": "2019-03-04 12:00:00",
            "order_line": [Command.create({**line, "price_unit": 87654.32, "tax_ids": [Command.clear()]})]})
        cls.purchase = cls.env["purchase.order"].create({
            "partner_id": cls.partner.id, "date_order": "2019-03-05 12:00:00",
            "order_line": [Command.create({**line, "price_unit": 87654.32, "tax_ids": [Command.clear()]})]})
        cls.invoice, cls.bill = cls.env["account.move"].create([{
            "move_type": move_type, "partner_id": cls.partner.id, "invoice_date": day, "date": day,
            "invoice_line_ids": [Command.create({
                **line, "price_unit": 87654.32, "tax_ids": [Command.set(tax.ids)]})],
        } for move_type, day, tax in (
            ("out_invoice", "2019-03-06", cls.tax), ("in_invoice", "2019-04-03", cls.env["account.tax"]))])

    def found(self, query, **options):
        response = self.manager.execute_search(query, limit=25, **options)
        return {(row["model"], row["id"]): row for row in response["results"]}, response

    def documents(self):
        return {(record._name, record.id) for record in (self.order, self.purchase, self.invoice, self.bill)}

    def test_an_amount_finds_every_kind_of_document(self):
        for query in ("87654.32", "87,654.32", "$87,654.32", "87654", "amount:87654.32"):
            with self.subTest(query):
                self.assertLessEqual(self.documents(), set(self.found(query)[0]))
        self.assertLessEqual(self.documents(), set(self.found("quillon 87654")[0]))
        self.assertFalse(self.documents() & set(self.found("$87,654.33")[0]))

    def test_no_currency_sign_is_needed(self):
        currencies = self.env["res.currency"].with_context(active_test=False).search(
            [("name", "in", ("AED", "EUR", "JPY"))])
        currencies.active = True
        invoices = self.env["account.move"].create([{
            "move_type": "out_invoice", "partner_id": self.partner.id, "currency_id": currency.id,
            "invoice_line_ids": [Command.create({
                "name": "part", "price_unit": 65432, "tax_ids": [Command.clear()]})],
        } for currency in currencies])
        expected = {("account.move", invoice.id) for invoice in invoices}
        self.assertEqual(len(expected), 3)
        for query in ("65432", "65,432", "65432.00", "between 65000 and 66000"):
            with self.subTest(query):
                self.assertLessEqual(expected, set(self.found(query)[0]))

    def test_match_says_which_amount(self):
        rows, _response = self.found("87654.32")
        self.assertEqual(rows["sale.order", self.order.id]["match_reason"]["row_slot"], "amount")
        # The invoice total includes tax: the match is its untaxed amount.
        reason = rows["account.move", self.invoice.id]["match_reason"]
        self.assertFalse(reason["row_slot"])
        self.assertIn("87,654.32", reason["value"])

    def test_document_number_ranks_above_the_same_amount(self):
        self.order.name = "S87654"
        _rows, response = self.found("87654")
        self.assertEqual((response["results"][0]["model"], response["results"][0]["id"]),
                         ("sale.order", self.order.id))
        self.assertTrue(response["document_detail"])

    def test_a_document_ranks_above_recent_ones_that_quote_it(self):
        self.order.name = "S87654"
        quoting = self.order.copy({"name": "S11111", "client_order_ref": "S87654"})
        for text in ("S87654", "s 87654"):
            with self.subTest(text):
                response = self.manager.execute_search(
                    text, recent=[("sale.order", quoting.id)], current_model="sale.order")
                self.assertEqual(response["results"][0]["id"], self.order.id)
                self.assertIn(quoting.id, [row["id"] for row in response["results"]])
                self.assertTrue(response["document_detail"])

    def test_dates_find_every_kind_of_document(self):
        rows, response = self.found("march 2019")
        self.assertEqual(set(rows) & self.documents(), self.documents() - {("account.move", self.bill.id)})
        self.assertEqual([notice["type"] for notice in response["notices"]], ["filter"])
        self.assertFalse(any(model.startswith("product.") for model, _id in rows))
        self.assertEqual([row["model"] for row in rows.values()][:1], ["account.move"], "newest first")
        self.assertIn(("purchase.order", self.purchase.id), self.found("3/5/2019")[0])
        self.assertIn(("account.move", self.bill.id), self.found("bills from 1 apr 2019 to 5 apr 2019")[0])

    def test_dates_as_people_type_them(self):
        order = ("sale.order", self.order.id)
        self.order.date_order = "2019-12-20 12:00:00"
        for query in ("12/20/2019", "20/12/2019", "20-dec-2019", "20dec2019", "20 12 2019", "20-12-19",
                      "20122019", "20191220", "dec 2019", "2019-12", "quillon 20dec2019", "orders 20-dec-19",
                      "orders 20dec2019"):
            with self.subTest(query):
                rows, response = self.found(query)
                self.assertIn(order, rows)
                self.assertIn("Dec 2019", response["notices"][0]["text"])
        # Read as 11 February nothing is found, so the other day order is tried.
        self.order.date_order = "2019-11-02 12:00:00"
        self.assertIn(order, self.found("2/11/2019")[0])

    def test_a_name_wins_over_a_date(self):
        partner = self.env["res.partner"].create({"name": "Dec20 Trading"})
        rows, response = self.found("dec20")
        self.assertIn(("res.partner", partner.id), rows)
        self.assertFalse(response["notices"])

    def test_date_format_of_the_company(self):
        """The company's language decides, whatever the user's language is."""
        self.env["res.lang"]._activate_lang("en_GB")
        bill, order = ("account.move", self.bill.id), ("sale.order", self.order.id)
        for company, user, wanted, other, shown in (
            ("en_GB", "en_US", bill, order, "03/04/2019"),
            ("en_US", "en_GB", order, bill, "03/04/2019"),
            (False, "en_GB", bill, order, "03/04/2019"),
        ):
            with self.subTest(company=company, user=user):
                self.env.company.partner_id.lang = company
                response = self.manager.with_context(lang=user).execute_search("3/4/2019")
                rows = {(row["model"], row["id"]): row for row in response["results"]}
                self.assertIn(wanted, rows)
                self.assertNotIn(other, rows)
                self.assertEqual(rows[wanted]["date_formatted"], shown)
        self.env.company.partner_id.lang = "en_GB"
        rows, response = self.found("12/20")
        self.assertEqual(response["date_format"], "%d/%m/%Y")

    def test_period_of_the_filter_bar(self):
        rows, response = self.found("quillon", date_from=date(2019, 4, 1), date_to=date(2019, 4, 30))
        self.assertEqual(set(rows) & self.documents(), {("account.move", self.bill.id)})
        self.assertFalse(response["notices"], "the bar itself shows the period")

    def test_journal_entries_by_accounting_date(self):
        entry = self.env["account.move"].create({"move_type": "entry", "date": "2019-05-06"})
        rows, _response = self.found("2019-05-06")
        self.assertEqual(rows["account.move", entry.id]["date_formatted"],
                         presentation.company_date(self.env, "2019-05-06"))

    def test_payments_are_found_by_amount_and_date(self):
        if not self.env["global.search.provider.config"].search([("model_name", "=", "account.payment")]):
            self.skipTest("payments have no menu here")
        payment = self.env["account.payment"].create({
            "partner_id": self.partner.id, "amount": 7654.21, "date": "2019-06-07", "payment_type": "inbound"})
        for query in ("7654.21", "$7,654.21", "2019-06-07"):
            with self.subTest(query):
                self.assertIn(("account.payment", payment.id), self.found(query)[0])


@tagged("post_install", "-at_install")
class TestSearchHistory(HttpCase):
    def setUp(self):
        super().setUp()
        self.user = new_test_user(self.env, "history.one", "base.group_user", password="history.one")
        self.other = new_test_user(self.env, "history.two", "base.group_system")
        self.history = self.env["global.search.history"].with_user(self.user)

    def queries(self):
        return [entry["query"] for entry in self.history.latest()]

    def test_remember_pin_forget(self):
        for query in ("atl", "atlas", "over 5k", "Atlas"):
            self.history.remember(query)
        self.env["global.search.history"].search([]).flush_recordset()
        self.assertEqual(set(self.queries()), {"Atlas", "over 5k"}, "no steps, no repeats")
        self.history.set_pinned("over 5k")
        for index in range(60):
            self.history.remember("query %02d x" % index)
        self.assertEqual(self.queries()[0], "over 5k")
        self.assertEqual(len(self.queries()), 6)
        self.assertLessEqual(self.history.search_count([]), 51)
        self.history.forget("query 59 x")
        self.assertNotIn("query 59 x", self.queries())
        self.history.clear()
        self.assertEqual(self.queries(), ["over 5k"])

    def test_nobody_reads_the_searches_of_others(self):
        self.history.remember("salary of x")
        others = self.env["global.search.history"].with_user(self.other)
        self.assertFalse(others.search([]))
        entry = self.history.search([])
        with self.assertRaises(AccessError):
            others.browse(entry.id).read(["query"])

    def test_route(self):
        self.authenticate("history.one", "history.one")
        url = "/prisma_global_search/history"
        result = self.make_jsonrpc_request(url, {"operation": "remember", "query": "azure"})
        self.assertEqual(result["searches"], [{"query": "azure", "pinned": False}])
        self.assertFalse(self.make_jsonrpc_request(url, {"operation": "unlink", "query": "azure"})["success"])
        zero = self.make_jsonrpc_request("/prisma_global_search/zero_query", {})
        self.assertEqual(zero["searches"], [{"query": "azure", "pinned": False}])
        for value in ("2026-02-31", "x"):
            bad = self.make_jsonrpc_request(
                "/prisma_global_search/period", {"period": "custom", "date_from": value})
            self.assertEqual(bad["error"]["code"], "INVALID_REQUEST")
