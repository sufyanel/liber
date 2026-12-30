import time

from psycopg2.errors import QueryCanceled

from odoo.tests.common import TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.prisma_global_search.controllers.search_controller import (
    SCHEMA_VERSION,
    GlobalSearchController,
)


@tagged("post_install", "-at_install", "enterprise_search_hardening")
class TestEnterpriseSearchProductionHardening(TransactionCase):

    def setUp(self):
        super().setUp()
        self.params = self.env["ir.config_parameter"].sudo()
        self.manager = self.env["global.search.manager"]

    def test_runtime_configuration_uses_global_parameters(self):
        self.params.set_str("prisma_global_search.min_query_length", "7")
        self.params.set_str("prisma_global_search.max_results", "31")
        self.params.set_str("prisma_global_search.timeout_ms", "825")
        config = self.manager._settings()
        self.assertEqual(config["min_query_length"], 7)
        self.assertEqual(config["max_results"], 31)
        self.assertEqual(config["timeout_ms"], 825)

    def test_runtime_configuration_clamps_invalid_values(self):
        self.params.set_str("prisma_global_search.max_results", "9999")
        self.params.set_str("prisma_global_search.timeout_ms", "invalid")
        config = self.manager._settings()
        self.assertEqual(config["max_results"], 100)
        self.assertEqual(config["timeout_ms"], 700)

    def test_quick_create_requires_create_access(self):
        self.assertTrue(self.manager._model_has_access("res.partner", "read"))
        self.assertFalse(self.manager._model_has_access("missing.model", "create"))

    def test_rpc_failure_is_versioned_and_sanitized(self):
        response = GlobalSearchController()._failure(
            "INTERNAL_ERROR",
            "Global Search could not complete the request.",
            time.monotonic(),
            "test-request",
            {"results": []},
        )
        self.assertFalse(response["success"])
        self.assertEqual(response["schema_version"], SCHEMA_VERSION)
        self.assertEqual(response["request_id"], "test-request")
        self.assertEqual(response["error"]["code"], "INTERNAL_ERROR")
        self.assertNotIn("traceback", response["error"]["message"].lower())

    def test_an_answer_is_sent_once(self):
        response = GlobalSearchController()._success({"results": [1]}, time.monotonic(), "test-request")
        self.assertTrue(response["success"])
        self.assertEqual(response["results"], [1])
        self.assertNotIn("data", response)

    def test_a_slow_area_leaves_the_transaction_usable(self):
        """Blocks may be nested, and each gives back the time limit it found."""
        def limit():
            self.env.cr.execute("SHOW statement_timeout")
            return self.env.cr.fetchone()[0]
        before, deadline = limit(), time.monotonic() + 5
        with self.manager._bounded_query(deadline):
            outer = limit()
            with self.assertRaises(ZeroDivisionError), self.manager._bounded_query(deadline - 3):
                raise ZeroDivisionError
            self.assertEqual(limit(), outer)
            with self.assertRaises(QueryCanceled), mute_logger("odoo.sql_db"), self.manager._bounded_query(0):
                self.env.cr.execute("SELECT pg_sleep(5)")
            self.assertEqual(limit(), outer)
        self.assertEqual(limit(), before)

    def test_everyone_finds_attachments_of_their_documents(self):
        """Ordinary users may not read the list of fields that says what to search."""
        partner = self.env["res.partner"].create({"name": "Attachment owner"})
        self.env["ir.attachment"].create({
            "name": "zyxwcontract.pdf", "raw": b"x", "res_model": "res.partner", "res_id": partner.id})
        user = new_test_user(self.env, "attachment.reader", "base.group_user")
        found = self.manager.with_user(user).execute_search("zyxwcontract")["results"]
        self.assertEqual([(row["model"], row["id"]) for row in found], [("res.partner", partner.id)])

    def test_attachment_search_does_not_require_sudo(self):
        result = self.manager.execute_search("unlikely-attachment-token", limit=5)
        self.assertTrue(result["success"])
        self.assertLessEqual(len(result["results"]), 5)
