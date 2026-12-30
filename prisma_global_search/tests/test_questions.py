from collections import Counter
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.prisma_global_search.models.preset_service import RULE_PRESETS
from odoo.addons.prisma_global_search.models.question_presets import QUESTIONS


@tagged("post_install", "-at_install")
class TestQuestions(TransactionCase):
    """The questions that come with the module."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Rule = cls.env["global.search.rule.config"]
        cls.presets = cls.env["global.search.preset.service"]
        cls.questions = cls.Rule.search([("key", "=like", "ask\\_%"), ("kind", "=", "intent")])
        cls.today = fields.Date.context_today(cls.env.user)

    def ask(self, query, user=None):
        return self.env["global.search.rule.service"].with_user(user or self.env.user)._match_intent(query)

    def question(self, key):
        rule = self.questions.filtered(lambda item: item.key == "ask_%s" % key)
        if not rule:
            self.skipTest("the app of %s is not installed" % key)
        return rule

    def test_no_phrase_is_used_twice(self):
        rows = [row for model_rows in QUESTIONS.values() for row in model_rows]
        self.assertEqual([key for key, number in Counter(row[0] for row in rows).items() if number > 1], [])
        phrases = [text.strip() for row in rows for text in row[2].split(",")]
        phrases += [text.strip() for preset in RULE_PRESETS for text in preset.get("triggers", "").split(",") if text]
        self.assertEqual([text for text, number in Counter(phrases).items() if number > 1], [])

    def test_every_question_of_an_installed_app_is_there_and_works(self):
        self.assertTrue(self.questions)
        user = self.env.ref("base.user_admin")
        for rule in self.questions:
            for phrase in rule._get_trigger_phrases():
                intent = self.ask(phrase, user)
                self.assertEqual(intent and intent["rule_id"], rule.id, phrase)
            model_name = rule.provider_id.model_name
            with self.subTest(rule.key):
                self.env[model_name].with_user(user).search_count(intent["domain"], limit=5)

    def test_the_longest_phrase_decides(self):
        self.question("orders_to_invoice")
        self.question("purchases_to_bill")
        self.assertEqual(self.ask("orders to invoice")["target_model"], "sale.order")
        self.assertEqual(self.ask("purchase orders to invoice")["target_model"], "purchase.order")

    def test_words_around_a_question_still_count(self):
        self.question("paid_bills")
        self.assertEqual(self.ask("paid bills for azure")["residual"], "azure")
        self.assertEqual(self.ask("my paid bills")["residual"], "owner:me")

    def test_expired_and_open_quotations(self):
        self.question("expired_quotations")
        partner = self.env["res.partner"].create({"name": "Zephyr Questions"})
        old, new = self.env["sale.order"].create([
            {"partner_id": partner.id, "validity_date": self.today + timedelta(days=days)} for days in (-2, 20)])
        manager = self.env["global.search.manager"]
        for query, orders in (("expired quotations zephyr", old), ("draft quotations zephyr", old | new)):
            found = manager.execute_search(query, limit=50)["results"]
            self.assertEqual({(row["model"], row["id"]) for row in found}, {("sale.order", order.id) for order in orders})

    def test_my_work_is_only_mine(self):
        rule = self.question("my_quotations")
        user = new_test_user(self.env, "questions.seller", "sales_team.group_sale_salesman_all_leads")
        partner = self.env["res.partner"].create({"name": "Zephyr Questions"})
        mine, _other = self.env["sale.order"].create([
            {"partner_id": partner.id, "user_id": owner.id} for owner in (user, self.env.ref("base.user_admin"))])
        found = self.env["sale.order"].with_user(user).search(rule.with_user(user)._build_domain())
        self.assertEqual(found.ids, mine.ids)

    def test_accounting_checks_stay_with_accountants(self):
        rule = self.question("entries_to_review")
        user = new_test_user(self.env, "questions.nobody", "base.group_user")
        self.assertEqual(rule.with_user(user)._build_domain(), [(0, "=", 1)])

    def test_a_field_for_other_groups_does_not_stop_the_search(self):
        """The recruiter of a job position is hidden from most employees."""
        if not self.env["global.search.provider.config"].search_count([("model_name", "=", "hr.job")]):
            self.skipTest("Recruitment is needed")
        field = self.env["hr.job"]._fields.get("user_id") or self.env["hr.job"]._fields["create_uid"]
        self.env["hr.job"].create({"name": "Zephyr Position"})
        user = new_test_user(self.env, "questions.employee", "hr.group_hr_user")
        with patch.object(field, "groups", "base.group_system"):
            response = self.env["global.search.manager"].with_user(user).execute_search("zephyr position", limit=50)
        self.assertIn("hr.job", {row["model"] for row in response["results"]})

    def test_zeros_do_not_lose_the_contacts(self):
        partner = self.env["res.partner"].create({"name": "Zephyr Zero", "ref": "0000000000001"})
        with self.assertNoLogs("odoo.addons.prisma_global_search.models.search_manager", "WARNING"):
            found = self.env["global.search.manager"].execute_search("0000000000001", limit=50)["results"]
        self.assertIn(("res.partner", partner.id), {(row["model"], row["id"]) for row in found})

    def test_changes_are_kept(self):
        rule = self.questions[0]
        rule.write({"trigger_phrases": "zephyr question", "active": False})
        self.presets._sync_presets()
        self.assertEqual((rule.trigger_phrases, rule.active), ("zephyr question", False))
        self.assertEqual(self.Rule.with_context(active_test=False).search_count([("key", "=", rule.key)]), 1)
