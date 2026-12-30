from datetime import date, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from odoo.addons.prisma_global_search.models.search_period import FISCAL_YEAR_MODEL


@tagged("post_install", "-at_install")
class TestPeriod(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.period = cls.env["global.search.period"]
        cls.manager = cls.env["global.search.manager"]

    def choices(self, today):
        with patch.object(fields.Date, "context_today", lambda *args, **kwargs: today):
            return {key: (start, end) for key, _label, start, end in self.period._choices()}

    def define_fiscal_year(self, month, day=1, style="span"):
        if FISCAL_YEAR_MODEL not in self.env:
            self.skipTest("Fiscal Year Grouping is not installed")
        self.env[FISCAL_YEAR_MODEL].search([]).unlink()
        self.env[FISCAL_YEAR_MODEL].create({
            "x_company_id": self.env.company.id, "x_start_month": str(month), "x_start_day": day,
            "x_prefix": "FY", "x_label_format": style})

    def test_calendar_periods(self):
        found = self.choices(date(2026, 1, 15))
        self.assertEqual(found["this_month"], (date(2026, 1, 1), date(2026, 1, 31)))
        self.assertEqual(found["last_month"], (date(2025, 12, 1), date(2025, 12, 31)))
        self.assertEqual(found["this_quarter"], (date(2026, 1, 1), date(2026, 3, 31)))
        self.assertEqual(found["last_quarter"], (date(2025, 10, 1), date(2025, 12, 31)))
        self.assertEqual(found["last_year"], (date(2025, 1, 1), date(2025, 12, 31)))
        self.assertEqual(found["last_7_days"], (date(2026, 1, 9), date(2026, 1, 15)))

    def test_fiscal_year_of_the_grouping_module(self):
        self.define_fiscal_year(12)
        found = self.choices(date(2026, 12, 27))
        self.assertEqual(found["this_fiscal_year"], (date(2026, 12, 1), date(2027, 11, 30)))
        self.assertEqual(found["last_fiscal_year"], (date(2025, 12, 1), date(2026, 11, 30)))
        self.assertEqual(found["this_fiscal_quarter"], (date(2026, 12, 1), date(2027, 2, 28)))
        self.assertEqual(found["last_fiscal_quarter"], (date(2026, 9, 1), date(2026, 11, 30)))
        # The last day of a fiscal year still belongs to it.
        self.assertEqual(self.choices(date(2026, 11, 30))["this_fiscal_year"], (date(2025, 12, 1), date(2026, 11, 30)))

    def test_names_of_fiscal_years(self):
        for style, name in (("span", "FY 2026-27"), ("start", "FY 2026"), ("end", "FY 2027")):
            self.define_fiscal_year(12, style=style)
            self.assertEqual(self.period._fiscal_year_name(*self.period._fiscal_year(date(2026, 12, 27))), name)

    def test_fiscal_year_in_the_middle_of_a_month(self):
        self.define_fiscal_year(4, day=6)
        self.assertEqual(self.period._fiscal_year(date(2026, 4, 5)), (date(2025, 4, 6), date(2026, 4, 5)))
        self.assertEqual(self.period._fiscal_quarter(date(2026, 7, 6)), (date(2026, 7, 6), date(2026, 10, 5)))

    def test_fiscal_year_of_accounting(self):
        if "account.move" not in self.env:
            self.skipTest("Invoicing is needed")
        if FISCAL_YEAR_MODEL in self.env:
            self.env[FISCAL_YEAR_MODEL].search([]).unlink()
        self.env.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        self.assertEqual(self.period._fiscal_year(date(2026, 8, 1)), (date(2026, 7, 1), date(2027, 6, 30)))

    def test_calendar_fiscal_year_is_not_listed_twice(self):
        self.define_fiscal_year(1)
        self.assertNotIn("this_fiscal_year", self.choices(date(2026, 5, 1)))

    def test_choice_is_remembered_per_user(self):
        self.assertIsNone(self.period._current())
        self.period._remember("custom", "2026-03-31", "2026-03-01")
        self.assertEqual(self.period._current(), (date(2026, 3, 1), date(2026, 3, 31)), "in the right order")
        other = new_test_user(self.env, "period.other", groups="base.group_user")
        self.assertIsNone(self.period.with_user(other)._current())
        self.period.with_user(other)._remember("last_month")
        self.assertEqual(self.period.with_user(other)._payload()["id"], "last_month")
        self.period._remember("custom", None, "2026-03-01")
        self.assertEqual(self.period._current(), (None, date(2026, 3, 1)))
        self.period._remember("all")
        self.assertEqual(self.period._payload()["id"], "all")
        for key, start in (("someday", None), ("custom", "x")):
            with self.assertRaises(ValueError):
                self.period._remember(key, start)

    def orders(self):
        if "sale.order" not in self.env:
            self.skipTest("Sales is needed")
        partner = self.env["res.partner"].create({"name": "Vexolith Period"})
        old, new = self.env["sale.order"].create([
            {"partner_id": partner.id, "date_order": day} for day in ("2019-04-15 12:00:00", "2020-04-15 12:00:00")])
        return partner, old, new

    def test_search_in_a_period(self):
        partner, old, new = self.orders()

        def found(query):
            response = self.manager.execute_search(
                query, limit=50, date_from=date(2020, 4, 1), date_to=date(2020, 4, 30))
            return {(row["model"], row["id"]) for row in response["results"]}, response

        rows, response = found("vexolith")
        self.assertIn(("sale.order", new.id), rows)
        self.assertNotIn(("sale.order", old.id), rows)
        self.assertIn(("res.partner", partner.id), rows, "a contact has no date")
        self.assertEqual(response["partner_focus"]["partner"]["counts"]["quotations"], 1)
        # A date in the query is more exact than the one chosen before.
        rows, _response = found("vexolith april 2019")
        self.assertIn(("sale.order", old.id), rows)
        self.assertNotIn(("sale.order", new.id), rows)

    def test_start_screen_in_a_period(self):
        _partner, old, new = self.orders()
        recent = [("sale.order", old.id), ("sale.order", new.id)]
        self.period._remember("custom", "2020-04-01", "2020-04-30")
        shown = [row["id"] for row in self.manager.get_zero_query_suggestions(recent=recent)["recent_records"]
                 if row["model"] == "sale.order"]
        self.assertEqual(shown, [new.id])

    def test_tiles_in_a_period(self):
        today = fields.Date.context_today(self.period)
        partner = self.env["res.partner"].create({"name": "Late"})
        for days in (3, 200):
            partner.activity_schedule("mail.mail_activity_data_todo", today - timedelta(days=days), user_id=self.env.uid)

        def tile(period=None):
            alerts = self.env["global.search.rule.service"]._attention_alerts("mine", period)
            return next(alert for alert in alerts if alert["model"] == "mail.activity")

        everything, week = tile(), tile((today - timedelta(days=6), today))
        self.assertEqual(everything["count"], week["count"] + 1)
        self.assertEqual(week["oldest_days"], 3)
        self.assertEqual(self.env["mail.activity"].search_count(week["action"]["domain"]), week["count"])


@tagged("post_install", "-at_install")
class TestPeriodRoute(HttpCase):
    def test_route(self):
        new_test_user(self.env, "period.route", groups="base.group_user")
        self.authenticate("period.route", "period.route")
        base = "/prisma_global_search/"
        answer = self.make_jsonrpc_request(base + "period", {"period": "last_month"})
        self.assertEqual(answer["period"]["id"], "last_month")
        for route, params in (("zero_query", {}), ("search", {"query": "azure"})):
            self.assertEqual(self.make_jsonrpc_request(base + route, params)["period"]["id"], "last_month")
        self.assertEqual(
            self.make_jsonrpc_request(base + "period", {"period": "x"})["error"]["code"], "INVALID_REQUEST")
