from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import GuardCase


@tagged("post_install", "-at_install")
class TestLock(GuardCase):

    def setUp(self):
        super().setUp()
        self.set_param("lock_enabled", "True")

    def _blocked_events(self, user):
        return self.env["pcg.event"].sudo().search([("user_id", "=", user.id), ("event_type", "=", "blocked")])

    def test_non_editor_is_blocked_and_event_kept(self):
        try:
            self.make_field(self.admin_not_editor)
        except AccessError as exc:
            self.assertIn("Editors", str(exc))
        else:
            self.fail("A system administrator who is not an Editor must not create fields while locked")
        event = self._blocked_events(self.admin_not_editor)
        self.assertEqual(len(event), 1)
        self.assertEqual(event.reason, "not_editor")
        self.assertEqual(event.res_model, "ir.model.fields")

    def test_editor_in_background_is_allowed(self):
        field = self.make_field(self.editor)
        self.assertTrue(field)

    def test_background_can_be_refused(self):
        self.set_param("allow_background", "False")
        with self.assertRaises(AccessError):
            self.make_field(self.editor)

    def test_lock_off_allows_everyone_with_rights(self):
        self.set_param("lock_enabled", "False")
        self.assertTrue(self.make_field(self.admin_not_editor))

    def test_object_without_lock_stays_open(self):
        template = self.env["mail.template"].with_user(self.admin_not_editor).create({
            "name": "PCG template", "model_id": self.partner_model.id, "subject": "Hello"})
        template.with_user(self.admin_not_editor).write({"subject": "Hello again"})
        self.assertTrue(self.changes("mail.template", res_id=template.id, operation="update"))

    def test_object_lock_switch(self):
        self.env.ref("prisma_customization_guard.object_field").lock = False
        self.assertTrue(self.make_field(self.admin_not_editor))

    def test_change_hours(self):
        self.set_param("window_enabled", "True")
        self.set_param("window_days", "none")
        with self.assertRaises(AccessError):
            self.make_field(self.editor)
        self.set_param("window_days", "mon,tue,wed,thu,fri,sat,sun")
        self.set_param("window_start", "0")
        self.set_param("window_end", "24")
        self.assertTrue(self.make_field(self.editor))

    def test_sudo_and_install_are_never_blocked(self):
        field = self.env["ir.model.fields"].with_user(self.admin_not_editor).sudo().create({
            "name": "x_pcg_sudo", "field_description": "Sudo", "model_id": self.partner_model.id, "ttype": "char"})
        self.assertTrue(field)
        field2 = self.env["ir.model.fields"].with_user(self.admin_not_editor).with_context(install_mode=True).create({
            "name": "x_pcg_inst", "field_description": "Inst", "model_id": self.partner_model.id, "ttype": "char"})
        self.assertTrue(field2)

    def test_studio_request_is_checked_even_with_sudo(self):
        guard = type(self.env["pcg.guard"])
        with patch.object(guard, "_request_path", lambda self: "/web_studio/edit_view"):
            with self.assertRaises(AccessError):
                self.env["ir.model.fields"].with_user(self.admin_not_editor).sudo().create({
                    "name": "x_pcg_studio", "field_description": "Studio", "model_id": self.partner_model.id,
                    "ttype": "char"})

    def test_api_needs_permission(self):
        guard = type(self.env["pcg.guard"])
        with patch.object(guard, "_request_path", lambda self: "/json/2/ir.model.fields/create"):
            with self.assertRaises(AccessError):
                self.make_field(self.editor, name="x_pcg_api1")
            self.set_param("allow_api", "True")
            self.assertTrue(self.make_field(self.editor, name="x_pcg_api2"))
            field = self.env["ir.model.fields"].search([("name", "=", "x_pcg_api2"), ("model", "=", "res.partner")])
            change = self.changes("ir.model.fields", operation="create", res_id=field.id)
            self.assertEqual(change.source, "api")

    def test_saving_settings_is_never_blocked(self):
        view = self.make_view(self.editor)
        view.with_user(self.admin_not_editor).with_context(pcg_settings=True).write({"active": False})
        self.assertFalse(view.active)
        change = self.changes("ir.ui.view", res_id=view.id, operation="update")
        self.assertEqual(change.source, "settings")
        self.assertEqual(change.review_state, "none")
        settings = self.env["res.config.settings"].with_user(self.admin_not_editor).create({})
        settings.execute()
