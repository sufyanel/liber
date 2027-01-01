from odoo.tests import HttpCase, new_test_user, tagged

P = "prisma_customization_guard."


@tagged("post_install", "-at_install")
class TestHttpUnlock(HttpCase):
    """The real browser path: a locked change, the unlock dialog, then the same change again."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_str(P + "lock_enabled", "True")
        cls.editor = new_test_user(
            cls.env, login="pcg_http_editor", password="pcg_http_editor_pw", name="Hal Editor",
            groups="base.group_system,prisma_customization_guard.group_editor")
        cls.model_id = cls.env["ir.model"]._get("res.partner").id

    def _create_field(self, name):
        return self.make_jsonrpc_request("/web/dataset/call_kw/ir.model.fields/create", {
            "model": "ir.model.fields", "method": "create",
            "args": [{"name": name, "field_description": "HTTP " + name, "model_id": self.model_id, "ttype": "char"}],
            "kwargs": {"context": {}},
        })

    def _call(self, model, method, args, context=None):
        return self.make_jsonrpc_request(f"/web/dataset/call_kw/{model}/{method}", {
            "model": model, "method": method, "args": args, "kwargs": {"context": context or {}}})

    def test_unlock_flow(self):
        self.authenticate("pcg_http_editor", "pcg_http_editor_pw")
        with self.assertRaises(Exception) as caught, self.assertLogs("odoo.http", level="WARNING"):
            self._create_field("x_pcg_http1")
        self.assertIn("redirectwarning", str(caught.exception).lower())

        wizard_id = self._call("pcg.unlock", "create", [{}])
        with self.assertRaises(Exception), self.assertLogs("odoo.http", level="WARNING"):
            self._call("pcg.unlock", "action_unlock", [[wizard_id]], {"pcg_password": "wrong"})

        result = self._call("pcg.unlock", "action_unlock", [[wizard_id]], {"pcg_password": "pcg_http_editor_pw"})
        self.assertEqual(result["tag"], "display_notification")
        field_id = self._create_field("x_pcg_http2")
        self.assertTrue(field_id)
        change = self.env["pcg.change"].search([("res_model", "=", "ir.model.fields"), ("res_id", "=", field_id)])
        self.assertTrue(change.unlocked)
        self.assertEqual(change.ip_address, "127.0.0.1")
        self.assertIn(change.source, ("screen", "developer"))
        self.assertTrue(self.env["pcg.event"].search(
            [("user_id", "=", self.editor.id), ("event_type", "=", "unlock")]))

        self._call("pcg.unlock", "action_lock", [[self._call("pcg.unlock", "create", [{}])]])
        with self.assertRaises(Exception), self.assertLogs("odoo.http", level="WARNING"):
            self._create_field("x_pcg_http3")

    def test_lockout_after_wrong_attempts(self):
        self.env["ir.config_parameter"].sudo().set_str(P + "max_attempts", "2")
        # In production wrong attempts are written in their own transaction. A test request rolls back
        # everything it wrote, so the two earlier wrong attempts are written here.
        for _attempt in range(2):
            self.env["pcg.event"].create({"user_id": self.editor.id, "event_type": "unlock_failed"})
        self.authenticate("pcg_http_editor", "pcg_http_editor_pw")
        wizard_id = self._call("pcg.unlock", "create", [{}])
        with self.assertRaises(Exception) as caught, self.assertLogs("odoo.http", level="WARNING"):
            self._call("pcg.unlock", "action_unlock", [[wizard_id]], {"pcg_password": "pcg_http_editor_pw"})
        self.assertIn("usererror", str(caught.exception).lower())
        field = self.env["ir.model.fields"].search([("name", "=", "x_pcg_after_lockout"), ("model", "=", "res.partner")])
        with self.assertRaises(Exception), self.assertLogs("odoo.http", level="WARNING"):
            self._create_field("x_pcg_after_lockout")
        self.assertFalse(field)
