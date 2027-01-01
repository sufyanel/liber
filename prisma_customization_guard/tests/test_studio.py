"""Changes saved in Odoo Studio (Enterprise). Skipped when Studio is not installed."""
import json

from odoo.tests import HttpCase, new_test_user, tagged

P = "prisma_customization_guard."


@tagged("post_install", "-at_install")
class TestStudio(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.has_studio = bool(cls.env["ir.module.module"].search(
            [("name", "=", "web_studio"), ("state", "=", "installed")]))
        # start from the default settings, whatever the database was left with
        cls.env["ir.config_parameter"].sudo().set_str(P + "lock_enabled", "False")
        cls.editor = new_test_user(
            cls.env, login="pcg_studio_editor", password="pcg_studio_editor_pw", name="Stella Studio",
            groups="base.group_system,prisma_customization_guard.group_editor")
        cls.admin_not_editor = new_test_user(
            cls.env, login="pcg_studio_admin", password="pcg_studio_admin_pw", name="Sam Admin",
            groups="base.group_system")
        cls.view = cls.env["ir.ui.view"].create({
            "name": "pcg.studio.test.form", "type": "form", "model": "res.partner",
            "arch": "<form><field name=\"name\"/></form>"})

    def setUp(self):
        super().setUp()
        if not self.has_studio:
            self.skipTest("Studio is not installed")

    def _studio_add_field(self, name, label):
        operation = {
            "type": "add",
            "target": {"tag": "field", "attrs": {"name": "name"},
                       "xpath_info": [{"tag": "form", "indice": 1}, {"tag": "field", "indice": 1}]},
            "position": "after",
            "node": {"tag": "field", "attrs": {},
                     "field_description": {"type": "char", "field_description": label, "name": name,
                                           "model_name": "res.partner"}},
        }
        response = self.url_open("/web_studio/edit_view", headers={"Content-Type": "application/json"},
                                 data=json.dumps({"params": {
                                     "view_id": self.view.id, "studio_view_arch": "", "model": "res.partner",
                                     "operations": [operation], "context": {"studio": 1}}}))
        return response.json()

    def _call(self, model, method, args, context=None):
        return self.make_jsonrpc_request(f"/web/dataset/call_kw/{model}/{method}", {
            "model": model, "method": method, "args": args, "kwargs": {"context": context or {}}})

    def _field(self, name):
        return self.env["ir.model.fields"].search([("model", "=", "res.partner"), ("name", "=", name)])

    def test_studio_changes_are_logged_as_studio(self):
        self.authenticate("pcg_studio_editor", "pcg_studio_editor_pw")
        result = self._studio_add_field("x_studio_pcg_logged", "Studio Logged")
        self.assertNotIn("error", result, result.get("error"))
        field = self._field("x_studio_pcg_logged")
        self.assertTrue(field)
        changes = self.env["pcg.change"].search([("user_id", "=", self.editor.id)])
        field_change = changes.filtered(lambda c: c.res_model == "ir.model.fields" and c.res_id == field.id)
        self.assertEqual(field_change.operation, "create")
        self.assertEqual(field_change.source, "studio")
        view_changes = changes.filtered(lambda c: c.res_model == "ir.ui.view")
        self.assertTrue(view_changes, "The Studio view that shows the new field is recorded")
        self.assertEqual(set(view_changes.mapped("source")), {"studio"})
        self.assertTrue(any("x_studio_pcg_logged" in (c.new_text or "") for c in view_changes))
        self.assertEqual(len(view_changes), 1, "Studio writes its view several times per save; one line is kept")

    def test_studio_needs_unlock(self):
        self.env["ir.config_parameter"].sudo().set_str(P + "lock_enabled", "True")
        self.authenticate("pcg_studio_editor", "pcg_studio_editor_pw")
        with self.assertLogs("odoo.http", level="WARNING"):
            result = self._studio_add_field("x_studio_pcg_locked", "Studio Locked")
        self.assertIn("error", result)
        self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.RedirectWarning")
        redirect_context = result["error"]["data"]["arguments"][3]
        self.assertEqual(redirect_context, {"pcg_reload": True})
        self.assertFalse(self._field("x_studio_pcg_locked"))

        wizard_id = self._call("pcg.unlock", "create", [{}], redirect_context)
        answer = self._call("pcg.unlock", "action_unlock", [[wizard_id]],
                            dict(redirect_context, pcg_password="pcg_studio_editor_pw"))
        self.assertEqual(answer, {"type": "ir.actions.client", "tag": "reload"})
        result = self._studio_add_field("x_studio_pcg_locked", "Studio Locked")
        self.assertNotIn("error", result, result.get("error"))
        field = self._field("x_studio_pcg_locked")
        self.assertTrue(field)
        change = self.env["pcg.change"].search([("res_model", "=", "ir.model.fields"), ("res_id", "=", field.id)])
        self.assertTrue(change.unlocked)
        self.assertEqual(change.source, "studio")

    def test_studio_refuses_non_editors(self):
        self.env["ir.config_parameter"].sudo().set_str(P + "lock_enabled", "True")
        self.authenticate("pcg_studio_admin", "pcg_studio_admin_pw")
        with self.assertLogs("odoo.http", level="WARNING"):
            result = self._studio_add_field("x_studio_pcg_refused", "Studio Refused")
        self.assertIn("error", result)
        self.assertEqual(result["error"]["data"]["name"], "odoo.exceptions.AccessError")
        self.assertIn("Editors", result["error"]["data"]["message"])
        self.assertFalse(self._field("x_studio_pcg_refused"))
