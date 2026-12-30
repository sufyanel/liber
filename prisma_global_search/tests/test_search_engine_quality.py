"""Behaviour of the shipped search engine against a real Odoo database."""
import time
from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import patch

import psycopg2

from odoo import fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.prisma_global_search.controllers.search_controller import (
    GlobalSearchController,
)
from odoo.addons.prisma_global_search.models import search_text
from odoo.addons.prisma_global_search.models.configured_provider import (
    ConfiguredSearchProvider,
)
from odoo.addons.prisma_global_search.models.query_interpreter import (
    GlobalQueryInterpreter,
)


@tagged("post_install", "-at_install")
class TestQueryLanguage(TransactionCase):
    today = date(2026, 3, 15)

    def parse(self, text, **options):
        return search_text.parse_syntax(text, self.today, **options)

    def test_filters_are_extracted_from_text(self):
        syntax = self.parse('azure is:draft >1000 -refund by:me')
        self.assertEqual(syntax.text, "azure")
        self.assertEqual(syntax.status, "draft")
        self.assertEqual(syntax.excluded, ["refund"])
        self.assertTrue(syntax.amounts)
        self.assertEqual(syntax.owner, "me")

    def test_ordinary_text_is_left_alone(self):
        for text in ("S00026", "INV/2026/00008", "o'brien", "100% cotton", "a-b"):
            self.assertEqual(self.parse(text).text, text)
            self.assertFalse(self.parse(text).has_filters, text)

    def test_typo_tolerance_never_touches_numbers(self):
        self.assertEqual(search_text.allowed_edits("s00026"), 0)
        self.assertEqual(search_text.allowed_edits("abc"), 0)
        self.assertEqual(search_text.edit_distance("deks", "desk", 1), 1)

    def test_like_wildcards_are_escaped(self):
        self.assertEqual(search_text.escape_like("50%_\\"), "50\\%\\_\\\\")

    def test_vendor_bills_and_customer_invoices_are_distinct(self):
        bills = GlobalQueryInterpreter.detect_intent("overdue bills", self.today)
        invoices = GlobalQueryInterpreter.detect_intent("overdue invoices", self.today)
        self.assertIn(("move_type", "=", "in_invoice"), bills["domain"])
        self.assertIn(("move_type", "=", "out_invoice"), invoices["domain"])

    def test_intent_keeps_the_remaining_words(self):
        intent = GlobalQueryInterpreter.detect_intent("overdue invoices for azure", self.today)
        self.assertEqual(intent["residual"], "azure")


@tagged("post_install", "-at_install")
class TestSearchEngineQuality(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["global.search.manager"]
        cls.env["global.search.preset.service"]._sync_presets()
        # Speed is not under test here; a busy CI machine must not cause timeouts.
        cls.env["ir.config_parameter"].sudo().set_str(
            "prisma_global_search.timeout_ms", 5000)
        cls.partner = cls.env["res.partner"].create({
            "name": "Qwintar Trading Company LLC", "is_company": True,
            "email": "hello@qwintar.example", "phone": "+971 4 555 9182",
        })

    def search(self, query, manager=None, **options):
        # An abstract model recordset is empty, hence falsy.
        engine = self.manager if manager is None else manager
        response = engine.execute_search(query, **options)
        self.assertTrue(response.get("success", True), response)
        return response

    def found(self, query, **options):
        return {(r["model"], r["id"]) for r in self.search(query, **options)["results"]}

    def assertFinds(self, query, record):
        self.assertIn((record._name, record.id), self.found(query), query)

    # -- Matching ------------------------------------------------------------

    def test_words_match_in_any_order_and_across_fields(self):
        for query in ("trading qwintar", "qwintar llc", "qwintar 9182", "QWINTAR  company"):
            self.assertFinds(query, self.partner)

    def test_phone_matches_whatever_the_formatting(self):
        for query in ("97145559182", "+971 4 555 9182", "5559182"):
            self.assertFinds(query, self.partner)

    def test_wildcards_match_nothing_special(self):
        self.assertFalse(self.search("%%")["results"])
        self.assertFalse(self.search("q__ntar")["results"])

    def test_typo_is_corrected_and_reported(self):
        if not self.env.registry.has_trigram:
            self.skipTest("pg_trgm is not installed")
        response = self.search("qwintra trading")
        self.assertIn(self.partner.id, [r["id"] for r in response["results"]])
        self.assertEqual([n["type"] for n in response["notices"]], ["corrected"])

    def test_partial_match_is_reported(self):
        response = self.search("qwintar xyzzyplugh")
        self.assertIn(self.partner.id, [r["id"] for r in response["results"]])
        self.assertEqual([n["type"] for n in response["notices"]], ["partial"])

    def test_excluded_word(self):
        self.assertFinds("qwintar", self.partner)
        self.assertNotIn(("res.partner", self.partner.id), self.found("qwintar -trading"))

    def test_odd_input_never_fails(self):
        for query in (None, "", "   ", ":", "\\", "(((", "'; drop table res_partner--", "x" * 5000, "\u0000a b", "-", '"'):
            self.search(query)

    # -- Ranking -------------------------------------------------------------

    def test_exact_beats_prefix_beats_middle(self):
        Partner = self.env["res.partner"]
        middle = Partner.create({"name": "The Zorbax"})
        prefix = Partner.create({"name": "Zorbax Holdings"})
        exact = Partner.create({"name": "Zorbax"})
        ranked = [r["id"] for r in self.search("zorbax")["results"] if r["model"] == "res.partner"]
        self.assertEqual(ranked[:3], [exact.id, prefix.id, middle.id])

    def test_unique_contact_gets_the_profile_card(self):
        focus = self.search("qwintar")["partner_focus"]
        self.assertTrue(focus["is_unique"])
        self.assertEqual(focus["partner"]["id"], self.partner.id)

    def test_total_counts_every_match(self):
        self.env["res.partner"].create([{"name": "Vantorix %03d" % n} for n in range(40)])
        response = self.search("vantorix", limit=5)
        self.assertEqual(len(response["results"]), 5)
        group = next(g for g in response["grouped_results"].values() if g["model"] == "res.partner")
        self.assertEqual(group["total_count"], 40)
        self.assertEqual(self.env["res.partner"].search_count(group["action"]["domain"]), 40)
        self.assertEqual(group["count"], len([r for r in response["results"] if r["model"] == "res.partner"]))

    def test_view_all_whenever_something_is_not_on_screen(self):
        """Also when everything found was ranked, and only the screen is too short."""
        partners = self.env["res.partner"].create([{"name": "Vantorix %d" % n} for n in range(7)])
        group = self.search("vantorix", limit=5)["grouped_results"]["res.partner"]
        self.assertEqual((group["count"], group["total_count"]), (5, 7))
        self.assertEqual(self.env["res.partner"].search(group["action"]["domain"]), partners.sorted())
        self.assertNotIn("res.partner", self.search("vantorix", limit=10)["grouped_results"])

    def test_the_newest_of_many_matches_are_kept(self):
        partners = self.env["res.partner"].create([{"name": "Vantorix %03d" % n} for n in range(120)])
        found = [r["id"] for r in self.search("vantorix")["results"] if r["model"] == "res.partner"]
        self.assertEqual(found, partners.sorted("id", reverse=True).ids[:len(found)])

    # -- Security ------------------------------------------------------------

    def test_record_rules_apply(self):
        user = self.env["res.users"].create({
            "name": "Search User", "login": "search_quality_user",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        self.env["ir.access"].create({"operation": "crud", 
            "name": "hide qwintar", "model_id": self.env.ref("base.model_res_partner").id,
            "domain": "[('id', '!=', %d)]" % self.partner.id,
        })
        manager = self.manager.with_user(user)
        for query in ("qwintar", "qwintra", "97145559182"):
            response = self.search(query, manager=manager)
            self.assertNotIn(self.partner.id, [r["id"] for r in response["results"] if r["model"] == "res.partner"])
            self.assertNotIn("qwintar", str(response["notices"]).lower())
        self.assertIsNone(manager._partner_gateway(self.partner.id))
        zero = manager.get_zero_query_suggestions(recent=[("res.partner", self.partner.id)])
        self.assertNotIn(self.partner.id, [r["id"] for r in zero["recent_records"] if r["model"] == "res.partner"])

    def test_settings_apply_to_ordinary_users(self):
        user = self.env["res.users"].create({
            "name": "Plain User", "login": "search_quality_plain",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        self.env["ir.config_parameter"].sudo().set_str(
            "prisma_global_search.min_query_length", 9)
        config = self.manager.with_user(user)._settings()
        self.assertEqual(config["min_query_length"], 9)
        # The palette keeps the start screen until there is enough to search for.
        zero = self.manager.with_user(user).get_zero_query_suggestions()
        self.assertEqual(zero["min_query_length"], 9)

    def test_other_companies_stay_hidden(self):
        other = self.env["res.company"].create({"name": "Other Search Company"})
        hidden = self.env["res.partner"].create({"name": "Hidden Grelbix", "company_id": other.id})
        self.assertNotIn(("res.partner", hidden.id), self.found("grelbix"))

    def test_recent_hints_are_validated(self):
        clean = GlobalSearchController._clean_recent
        self.assertEqual(clean([
            {"model": "res.partner", "id": 3}, {"model": "res.partner", "id": "3"},
            {"model": 5, "id": 3}, {"model": "res.partner", "id": True}, "x", None,
        ]), [("res.partner", 3)])
        self.assertEqual(clean("nonsense"), [])
        zero = self.manager.get_zero_query_suggestions(recent=[
            ("res.users", 1), ("no.such.model", 1), ("res.partner", 999999999), ("res.partner", self.partner.id)])
        self.assertEqual(zero["recent_records"][0]["id"], self.partner.id)
        self.assertNotIn("res.users", [r["model"] for r in zero["recent_records"]])

    # -- Resilience ----------------------------------------------------------

    def test_one_failing_provider_does_not_stop_the_search(self):
        fetch = ConfiguredSearchProvider.fetch

        def flaky(provider, request, pool_size, **options):
            if provider._get_target_model() != "res.partner":
                provider.env.cr.execute("SELECT 1/0")
            return fetch(provider, request, pool_size, **options)

        with patch.object(ConfiguredSearchProvider, "fetch", flaky), \
                self.assertLogs("odoo.addons.prisma_global_search", "WARNING"), \
                patch("odoo.sql_db._logger"):
            response = self.search("qwintar")
        self.assertIn(self.partner.id, [r["id"] for r in response["results"]])

    def test_a_question_without_an_answer_stays_empty(self):
        """Whoever may not see vendor bills is not shown other documents instead."""
        if "account.move" not in self.env or "sale.order" not in self.env:
            return
        seller = self.env["res.users"].create({
            "name": "Seller", "login": "quality_seller",
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id, self.env.ref("sales_team.group_sale_manager").id])]})
        response = self.manager.with_user(seller).execute_search("vendor bills this month")
        self.assertEqual([r["model"] for r in response["results"]], [])
        self.assertNotIn('""', " ".join(notice["text"] for notice in response["notices"]))

    def test_slow_queries_are_cancelled(self):
        self.env.cr.execute("SHOW statement_timeout")
        before = self.env.cr.fetchone()
        with patch("odoo.sql_db._logger"), self.assertRaises(psycopg2.errors.QueryCanceled):
            with self.manager._bounded_query(time.monotonic() + 0.1):
                self.env.cr.execute("SELECT pg_sleep(5)")
        self.env.cr.execute("SHOW statement_timeout")
        self.assertEqual(self.env.cr.fetchone(), before)

    def test_slow_follow_up_keeps_records_already_found(self):
        provider = next(p for p in self.manager._get_registered_providers() if p._get_target_model() == "res.partner")
        self.env["res.partner"].create([{"name": "Morvant %02d" % n} for n in range(9)])
        syntax = search_text.parse_syntax("morvant", date(2026, 3, 15))

        @contextmanager
        def too_slow():
            raise psycopg2.errors.QueryCanceled()
            yield

        request = self.manager._build_request(syntax, self.env.company.ids)
        hits = provider.fetch(request, 5, guard=too_slow)
        self.assertEqual(len(hits.records), 5)
        self.assertTrue(hits.incomplete)

    # -- Business documents --------------------------------------------------

    def _require(self, *models):
        for model in models:
            if model not in self.env:
                self.skipTest("%s is not installed" % model)

    def _invoice(self, move_type, amount, due_days, post=True):
        journal_type = "sale" if move_type.startswith("out") else "purchase"
        if not self.env["account.journal"].search_count(
                [("type", "=", journal_type), ("company_id", "=", self.env.company.id)]):
            self.skipTest("No chart of accounts")
        today = fields.Date.context_today(self.manager)
        move = self.env["account.move"].create({
            "move_type": move_type, "partner_id": self.partner.id,
            "invoice_date": today - timedelta(days=60),
            "invoice_date_due": today + timedelta(days=due_days),
            "invoice_payment_term_id": False,
            "invoice_line_ids": [(0, 0, {"name": "Work", "price_unit": amount, "tax_ids": [(5, 0, 0)]})],
        })
        if post:
            move.action_post()
        return move

    def test_invoice_questions(self):
        self._require("account.move")
        late = self._invoice("out_invoice", 100, -10)
        future = self._invoice("out_invoice", 200, 10)
        bill = self._invoice("in_invoice", 300, -10)
        self.assertEqual(self.found("overdue invoices qwintar"), {("account.move", late.id)})
        self.assertEqual(self.found("overdue bills qwintar"), {("account.move", bill.id)})
        self.assertEqual(
            self.found("unpaid invoices for qwintar"), {("account.move", late.id), ("account.move", future.id)})
        self.assertEqual(self.found("bill qwintar"), {("account.move", bill.id)})
        self.assertFinds(late.name, late)
        self.assertEqual(self.search(late.name)["results"][0]["id"], late.id)

    def test_contact_card_amounts(self):
        self._require("account.move")
        self._invoice("out_invoice", 100, -10)
        self._invoice("out_invoice", 200, 10)
        self._invoice("in_invoice", 300, -10)
        card = self.manager._partner_gateway(self.partner.id)
        money = self.env.company.currency_id.format
        self.assertEqual(card["counts"]["invoices"], 2)
        self.assertEqual(card["counts"]["vendor_bills"], 1)
        self.assertEqual(card["overdue_amount"], 100)
        self.assertEqual(card["values"]["invoices"], money(300))
        self.assertEqual(card["values"]["vendor_bills"], money(300))
        self.assertEqual(card["values"]["total_due"], money(300))

    def test_cancelled_payments_are_not_counted(self):
        self._require("account.payment")
        kept, cancelled = self.env["account.payment"].create([{
            "partner_id": self.partner.id, "amount": 10, "payment_type": "inbound", "partner_type": "customer",
        }] * 2)
        cancelled.action_cancel()
        card = self.manager._partner_gateway(self.partner.id)
        self.assertEqual(card["counts"]["payments"], 1)
        self.assertEqual(self.env["account.payment"].search(card["shortcuts"]["payments"]["domain"]), kept)

    def test_contact_card_converts_currencies(self):
        self._require("account.move")
        company = self.env.company
        currency = self.env["res.currency"].with_context(active_test=False).search(
            [("id", "!=", company.currency_id.id)], limit=1)
        currency.active = True
        currency.rate_ids.unlink()
        self.env["res.currency.rate"].create({
            "currency_id": currency.id, "rate": 2.0, "name": "2020-01-01", "company_id": company.id})
        move = self._invoice("out_invoice", 100, -10, post=False)
        move.currency_id = currency
        move.invoice_line_ids.price_unit = 100
        move.action_post()
        card = self.manager._partner_gateway(self.partner.id)
        self.assertAlmostEqual(card["overdue_amount"], 50, places=2)

    def test_shortcuts_create_the_right_document(self):
        self._require("account.move")
        for query, move_type in (("inv+", "out_invoice"), ("bill+", "in_invoice")):
            action = self.search(query)["results"][0]["action"]
            self.assertEqual(action["context"]["default_move_type"], move_type)

    def test_order_number_without_padding(self):
        self._require("sale.order")
        order = self.env["sale.order"].create({"partner_id": self.partner.id, "name": "S98761"})
        response = self.search("so 98761")
        self.assertEqual(response["results"][0]["id"], order.id)
        self.assertEqual(response["document_detail"]["id"], order.id)

    def test_preview_runs_no_business_method(self):
        self._require("sale.order")
        order = self.env["sale.order"].create({"partner_id": self.partner.id})
        with patch.object(type(order), "action_quotation_send", side_effect=AssertionError("called")):
            detail = self.manager.get_document_details("sale.order", order.id)
        actions = {action["id"]: action for action in detail["quick_actions"]}
        self.assertEqual(actions["send_email"]["method"], "action_quotation_send")
        self.assertEqual(actions["print_pdf"]["action"]["type"], "ir.actions.report")

    def test_purchase_approval_uses_the_real_state(self):
        self._require("purchase.order")
        order = self.env["purchase.order"].create({"partner_id": self.partner.id})
        order.state = "to approve"
        self.assertFinds("purchase orders to approve", order)

    # -- Contact summary, chain and zero amounts ------------------------------

    def _search_with_summary(self, statement):
        """Search the contact while each total of its summary runs a statement."""

        def total(manager, *_args):
            manager.env.cr.execute(statement)
            return 0, 0.0

        self._require("sale.order", "account.move")
        self.env["ir.config_parameter"].set_str("prisma_global_search.timeout_ms", 1000)
        self.env.cr.execute("SHOW statement_timeout")
        before = self.env.cr.fetchone()
        started = time.monotonic()
        with patch.object(type(self.manager), "_sum_in_company_currency", total), \
                self.assertLogs("odoo.addons.prisma_global_search", "WARNING"), \
                patch("odoo.sql_db._logger"):
            response = self.search("qwintar")
        self.assertIn(self.partner.id, [r["id"] for r in response["results"]])
        self.assertFalse(response["partner_focus"]["has_match"])
        self.env.cr.execute("SHOW statement_timeout")
        self.assertEqual(self.env.cr.fetchone(), before)
        return response, time.monotonic() - started

    def test_slow_contact_summary_keeps_the_results(self):
        self.assertTrue(self.search("qwintar")["partner_focus"]["is_unique"])
        # One slow query, and many that are only slow together.
        for seconds in (4, 0.3):
            with self.subTest(seconds):
                response, elapsed = self._search_with_summary("SELECT pg_sleep(%s)" % seconds)
                self.assertIn("incomplete", [notice["type"] for notice in response["notices"]])
                self.assertLess(elapsed, 2)

    def test_failing_contact_summary_keeps_the_results(self):
        self._search_with_summary("SELECT 1/0")

    def test_chain_only_when_asked_for(self):
        self._require("sale.order")
        order = self.env["sale.order"].create({"partner_id": self.partner.id, "name": "S98762"})
        chain = {"success": True, "nodes": [{"id": "x"}]}
        with patch.object(type(self.manager), "get_document_chain", return_value=chain) as build:
            response = self.manager.execute_search("S98762", include_chain=False)
            self.assertEqual(response["document_detail"]["id"], order.id)
            self.assertIsNone(response["chain"])
            build.assert_not_called()
            self.assertEqual(self.manager.execute_search("S98762", include_chain=True)["chain"], chain)

    def test_zero_is_an_amount(self):
        self._require("sale.order")
        order = self.env["sale.order"].create({"partner_id": self.partner.id, "name": "S98763"})
        rows = self.manager.execute_search("S98763")["results"]
        row = next(r for r in rows if (r["model"], r["id"]) == ("sale.order", order.id))
        self.assertEqual(row["amount"], 0.0)
        self.assertEqual(row["formatted_amount"], order.currency_id.format(0.0))
        contact = next(r for r in self.search("qwintar")["results"] if r["model"] == "res.partner")
        self.assertIsNone(contact["amount"], "a contact has no amount")
        self.assertEqual(contact["formatted_amount"], "")
