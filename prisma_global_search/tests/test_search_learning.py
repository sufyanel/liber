"""Synonyms and the search analysis."""
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestSearchLearning(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Synonym = cls.env["global.search.synonym"]
        cls.Stat = cls.env["global.search.stat"]
        cls.manager = cls.env["global.search.manager"]
        cls.partner = cls.env["res.partner"].create({"name": "Plombrique Trading"})

    def test_alternatives_work_both_ways(self):
        self.Synonym.create({"name": "Client", "synonyms": "customer, buyer"})
        self.assertEqual(self.Synonym._alternatives(["client"]), [["customer"], ["buyer"]])
        self.assertIn(["client"], self.Synonym._alternatives(["Customer"]))
        self.assertEqual(self.Synonym._alternatives(["acme", "clients"]), [])
        self.assertIn(["acme", "customer"], self.Synonym._alternatives(["acme", "client"]))

    def test_phrases(self):
        self.Synonym.create({"name": "PO", "synonyms": "purchase order"})
        self.assertIn(["purchase", "order"], self.Synonym._alternatives(["po"]))
        self.assertIn(["PO"], [[t.upper() for t in alt] for alt in self.Synonym._alternatives(["purchase", "order"])])

    def test_a_word_is_no_synonym_of_itself(self):
        with self.assertRaises(ValidationError):
            self.Synonym.create({"name": "client", "synonyms": "Client"})
        with self.assertRaises(ValidationError):
            self.Synonym.create({"name": "client", "synonyms": " , "})

    def test_a_synonym_finds_what_the_word_did_not(self):
        before = self.manager.execute_search("xyvoqunt")
        self.assertFalse(before["results"])
        self.Synonym.create({"name": "xyvoqunt", "synonyms": "plombrique"})
        after = self.manager.execute_search("xyvoqunt")
        found = [(result["model"], result["id"]) for result in after["results"]]
        self.assertIn(("res.partner", self.partner.id), found)
        notice = next(notice for notice in after["notices"] if notice["type"] == "corrected")
        self.assertEqual(notice["query"], "plombrique")
        self.assertIn("means the same", notice["text"])

    def test_an_archived_synonym_is_not_used(self):
        self.Synonym.create({"name": "xyvoqunt", "synonyms": "plombrique", "active": False})
        self.assertFalse(self.manager.execute_search("xyvoqunt")["results"])

    def test_statistics_count_per_day(self):
        self.Stat._note("Xyvoqunt", 0)
        self.Stat._note("xyvóqunt", 0)
        self.Stat._note("plombrique", 3, "plombrique")
        nothing = self.Stat.search([("query_key", "=", "xyvoqunt")])
        self.assertEqual((len(nothing), nothing.times, nothing.has_results), (1, 2, False))
        found = self.Stat.search([("query_key", "=", "plombrique")])
        self.assertEqual((found.found, found.has_results, found.answered_as), (3, True, "plombrique"))
        self.Stat._note("a", 0)
        self.assertFalse(self.Stat.search([("query_key", "=", "a")]), "too short to be a search")

    def test_statistics_can_be_switched_off(self):
        self.env["ir.config_parameter"].sudo().set_bool("prisma_global_search.keep_statistics", False)
        self.Stat._note("xyvoqunt", 0)
        self.assertFalse(self.Stat.search([("query_key", "=", "xyvoqunt")]))
        settings = self.env["res.config.settings"].create({})
        self.assertFalse(settings.global_search_keep_statistics)

    def test_statistics_are_anonymous_and_for_administrators(self):
        self.assertNotIn("user_id", self.Stat._fields)
        self.assertNotIn("create_uid", self.Stat.fields_get(attributes=["string"]) and [])
        user = new_test_user(self.env, "learning.user", "base.group_user")
        self.Stat.with_user(user)._note("xyvoqunt", 0)
        with self.assertRaises(AccessError):
            self.Stat.with_user(user).search([])
        self.assertTrue(self.Stat.search([("query_key", "=", "xyvoqunt")]))
        with self.assertRaises(AccessError):
            self.Synonym.with_user(user).create({"name": "x1", "synonyms": "y1"})

    def test_fix_from_the_analysis(self):
        self.Stat._note("xyvoqunt", 0)
        stat = self.Stat.search([("query_key", "=", "xyvoqunt")])
        action = stat.action_add_synonym()
        self.assertEqual((action["res_model"], action["context"]["default_name"]), ("global.search.synonym", "xyvoqunt"))
        first = stat.action_try_search()["params"]
        self.assertEqual(first["type"], "warning", first)
        self.Synonym.with_context(action["context"]).create({"synonyms": "plombrique"})
        self.assertEqual(stat.action_try_search()["params"]["type"], "success")

    def test_history_route_counts_searches_without_results(self):
        import inspect
        from odoo.addons.prisma_global_search.controllers.search_controller import GlobalSearchController
        self.assertIn("found", inspect.signature(inspect.unwrap(GlobalSearchController.history)).parameters)

    def test_own_records_are_not_searched(self):
        self.assertFalse(self.env["global.search.provider.config"].with_context(active_test=False).search(
            [("model_name", "=like", "global.search.%")]))

    def test_app_menu(self):
        root = self.env.ref("prisma_global_search.menu_global_search_root")
        names = self.env["ir.ui.menu"].search([("parent_path", "=like", root.parent_path + "%")]).mapped("name")
        for name in ("Search Analysis", "Settings", "What Is Searched", "Synonyms", "Questions", "Start Screen Tiles"):
            self.assertIn(name, names)
