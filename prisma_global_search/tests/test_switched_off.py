"""What an administrator switches off is off, also when nothing is left."""
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestSwitchedOff(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["global.search.manager"]
        cls.providers = cls.env["global.search.provider.config"]
        cls.rules = cls.env["global.search.rule.config"]
        cls.env["global.search.preset.service"]._sync_presets()
        cls.partner = cls.env["res.partner"].create({"name": "Quillonby Traders", "ref": "QUIL-1"})

    def test_no_tiles(self):
        if "account.move" in self.env:
            journal = self.env["account.journal"].search([("type", "=", "sale")], limit=1)
            if journal:
                self.env["account.move"].create({"move_type": "out_invoice", "partner_id": self.partner.id})
        self.rules.search([("kind", "=", "attention")]).active = False
        self.assertEqual(self.manager.get_zero_query_suggestions()["needs_attention"], [])

    def test_no_search_types(self):
        self.assertTrue(self.manager.execute_search("Quillonby")["results"])
        self.providers.search([]).active = False
        self.assertEqual(self.manager._get_registered_providers(), [])
        for query in ("Quillonby", "QUIL-1", "cust Quillonby", "overdue invoices", "invoices for Quillonby"):
            response = self.manager.execute_search(query)
            self.assertEqual(response["results"], [], query)
            self.assertFalse(response["partner_focus"]["has_match"], query)
        self.assertEqual(self.manager.get_zero_query_suggestions(
            recent=[("res.partner", self.partner.id)])["recent_records"], [])

    def test_one_search_type(self):
        self.providers.search([("model_name", "=", "res.partner")]).active = False
        self.assertNotIn("res.partner", [
            provider._get_target_model() for provider in self.manager._get_registered_providers()])
        self.assertNotIn("res.partner", [
            result["model"] for result in self.manager.execute_search("Quillonby")["results"]])

    def test_creating_records(self):
        """Neither the shortcut of the settings nor one that Global Search knows by itself."""
        contacts = self.providers.search([("model_name", "=", "res.partner")])
        contacts.write({"allow_quick_create": True, "prefixes": "cust"})
        for query in ("cust+", "vend+"):
            self.assertEqual(self.manager._parse_query(query)["mode"], "create", query)
        contacts.allow_quick_create = False
        for query in ("cust+", "vend+"):
            self.assertNotEqual(self.manager._parse_query(query)["mode"], "create", query)
        contacts.write({"allow_quick_create": True, "active": False})
        for query in ("cust+", "vend+"):
            self.assertNotEqual(self.manager._parse_query(query)["mode"], "create", query)

    def test_company(self):
        company = self.env["res.company"].create({"name": "Quillonby Branch"})
        contacts = self.providers.search([("model_name", "=", "res.partner")])
        contacts.company_override_ids = [(0, 0, {"company_id": company.id, "enabled": "disabled"})]
        user = new_test_user(
            self.env, "quillonby_user", groups="base.group_user", company_id=company.id,
            company_ids=[(6, 0, company.ids)])
        manager = self.manager.with_user(user).with_company(company)
        self.assertNotIn("res.partner", [
            provider._get_target_model() for provider in manager._get_registered_providers()])
