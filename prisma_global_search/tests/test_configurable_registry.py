from odoo.service.model import call_kw
from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase, tagged


@tagged("post_install", "-at_install", "enterprise_search_registry")
class TestEnterpriseSearchConfigurableRegistry(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.env["global.search.manager"]
        cls.service = cls.env["global.search.preset.service"]
        cls.service._sync_presets()

    def test_base_only_install_has_contacts_provider(self):
        provider = self.env["global.search.provider.config"].search([
            ("model_name", "=", "res.partner"),
        ], limit=1)
        self.assertTrue(provider)
        self.assertIn("name", provider.field_ids.mapped("field_name"))
        self.assertIn("cust", provider._get_prefixes())

    def test_optional_presets_match_the_live_registry(self):
        configured_models = set(
            self.env["global.search.provider.config"].search([]).mapped("model_name"),
        )
        for model_name in (
            "sale.order", "account.move", "stock.picking", "purchase.order",
            "product.product", "mrp.production",
        ):
            self.assertEqual(model_name in configured_models, model_name in self.env)

    def test_installed_apps_get_generic_menu_record_providers(self):
        configured_models = set(
            self.env["global.search.provider.config"].search([]).mapped("model_name"),
        )
        for model_name in ("project.task", "hr.employee", "knowledge.article", "calendar.event"):
            if model_name in self.env:
                self.assertIn(model_name, configured_models)
        self.assertNotIn("mail.message", configured_models)

    def test_auto_discovered_app_prefix_searches_records(self):
        if "project.task" not in self.env:
            return
        provider = self.env["global.search.provider.config"].search([
            ("model_name", "=", "project.task"),
        ], limit=1)
        self.assertTrue(provider)
        task = self.env["project.task"].create({"name": "Auto App Probe 01"})
        result = self.manager.execute_search("project_task Auto App Probe 01")
        self.assertIn(task.id, [
            item["id"] for item in result["results"] if item["model"] == "project.task"
        ])

    def test_auto_discovered_app_preserves_admin_changes(self):
        provider = self.env["global.search.provider.config"].search([
            ("model_name", "=", "project.task"),
        ], limit=1)
        if not provider:
            return
        provider.write({"prefixes": "my_tasks"})
        self.service._sync_presets()
        self.assertEqual(provider.prefixes, "my_tasks")
        self.assertTrue(provider.customized)

    def test_short_numeric_query_matches_reference_suffix(self):
        partner = self.env["res.partner"].create({
            "name": "Numeric Search Probe", "ref": "CUST-00001",
        })
        # With many records the first page may be full of exact numbers.
        result = self.manager.execute_search("01", limit=100)
        self.assertIn(partner.id, [
            item["id"] for item in result["results"] if item["model"] == "res.partner"
        ])

    def test_reference_match_reason_identifies_highlight_span(self):
        partner = self.env["res.partner"].create({
            "name": "Reference Evidence Partner", "ref": "CUST-00090",
        })
        result = self.manager.execute_search("cust 90")
        item = next(item for item in result["results"] if item["model"] == "res.partner" and item["id"] == partner.id)
        reason = item["match_reason"]
        self.assertEqual(reason["field_label"], "Reference")
        self.assertEqual(reason["value"][reason["start"]:reason["end"]], "90")
        self.assertEqual(reason["row_slot"], "reference")

    def test_hidden_in_row_phone_match_gets_labeled_reason(self):
        partner = self.env["res.partner"].create({
            "name": "Phone Evidence Partner", "phone": "+1 555 9090",
        })
        result = self.manager.execute_search("9090")
        item = next(item for item in result["results"] if item["model"] == "res.partner" and item["id"] == partner.id)
        reason = item["match_reason"]
        self.assertEqual(reason["field_label"], "Phone")
        self.assertEqual(reason["matched_text"], "9090")
        self.assertFalse(reason["row_slot"])

    def test_configured_amount_match_gets_amount_reason(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "products"),
        ], limit=1)
        if not provider:
            return
        amount_line = provider.field_ids.filtered(lambda line: line.field_name == "list_price")
        amount_line.write({"use_in_search": True, "match_mode": "exact", "weight": 100})
        product = self.env["product.product"].create({
            "name": "Price Evidence Product", "default_code": "PRICE-PROBE", "list_price": 90.0,
        })
        result = self.manager.execute_search("product 90")
        item = next(item for item in result["results"] if item["model"] == "product.product" and item["id"] == product.id)
        reason = item["match_reason"]
        self.assertEqual(reason["field_label"], "Sales Price")
        self.assertEqual(reason["kind"], "exact")
        self.assertEqual(reason["row_slot"], "amount")

    def test_discover_apps_form_button_accepts_record_ids(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "contacts"),
        ], limit=1)
        action = call_kw(
            self.env["global.search.provider.config"],
            "action_sync_installed_modules",
            [[provider.id]],
            {},
        )
        self.assertEqual(action["tag"], "display_notification")

    def test_preset_sync_does_not_overwrite_admin_changes(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "contacts"),
        ], limit=1)
        provider.write({"prefixes": "directory, person"})
        self.assertTrue(provider.customized)
        self.service._sync_presets()
        self.assertEqual(provider.prefixes, "directory, person")

    def test_configured_fields_drive_runtime_search(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "contacts"),
        ], limit=1)
        provider.write({"prefixes": "directory"})
        provider.field_ids.write({"use_in_search": False})
        name_line = provider.field_ids.filtered(lambda line: line.field_name == "name")
        name_line.write({
            "use_in_search": True,
            "match_mode": "exact_prefix_contains",
            "weight": 170,
            "display_role": "title",
        })
        partner = self.env["res.partner"].create({"name": "Registry Driven Search Token"})
        response = self.manager.execute_search("directory Registry Driven")
        self.assertIn(partner.id, [
            item["id"] for item in response["results"] if item["model"] == "res.partner"
        ])

    def test_attachment_binary_field_cannot_be_configured(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "contacts"),
        ], limit=1)
        binary_field = self.env["ir.model.fields"].search([
            ("model", "=", "ir.attachment"), ("name", "=", "raw"),
        ], limit=1)
        self.assertTrue(binary_field)
        # Odoo 20 already refuses a field outside the allowed ones.
        with self.assertRaises((ValidationError, ValueError)):
            provider.write({"attachment_field_ids": [(4, binary_field.id)]})

    def test_company_disable_is_authoritative(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "contacts"),
        ], limit=1)
        self.env["global.search.company.override"].create({
            "provider_id": provider.id,
            "company_id": self.env.company.id,
            "enabled": "disabled",
        })
        enabled_models = {
            item._get_target_model() for item in self.manager._get_registered_providers()
        }
        self.assertNotIn("res.partner", enabled_models)

    def test_safe_intent_rules_follow_installed_apps_and_company_switches(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "accounting"),
        ], limit=1)
        if "account.move" not in self.env:
            self.assertFalse(provider)
            return
        self.assertTrue(provider)
        rule_service = self.env["global.search.rule.service"]
        intent = rule_service._match_intent("show me overdue invoices")
        self.assertEqual(intent["target_model"], "account.move")
        override = self.env["global.search.company.override"].create({
            "provider_id": provider.id,
            "company_id": self.env.company.id,
            "enabled": "disabled",
        })
        self.assertFalse(rule_service._match_intent("show me overdue invoices"))
        override.unlink()

    def test_product_reference_barcode_and_name_are_ranked_from_configuration(self):
        provider = self.env["global.search.provider.config"].search([
            ("preset_key", "=", "products"),
        ], limit=1)
        if "product.product" not in self.env:
            self.assertFalse(provider)
            return
        self.assertTrue(provider)
        weights = {line.field_name: line.weight for line in provider.field_ids}
        self.assertGreater(weights["default_code"], weights["name"])
        self.assertGreater(weights["barcode"], weights["name"])
        product = self.env["product.product"].create({
            "name": "Configurable Search Product",
            "default_code": "CONFIG-SKU-9911",
            "barcode": "9911000000012",
        })
        response = self.manager.execute_search("9911000000012")
        product_results = [item for item in response["results"] if item["model"] == "product.product"]
        self.assertTrue(product_results)
        self.assertEqual(product_results[0]["id"], product.id)
