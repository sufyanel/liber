from odoo.tests import tagged

from .common import GuardCase


@tagged("post_install", "-at_install")
class TestChangeLog(GuardCase):

    def test_field_create_update_delete(self):
        field = self.make_field(self.editor)
        created = self.changes("ir.model.fields", res_id=field.id, operation="create")
        self.assertEqual(len(created), 1)
        self.assertEqual(created.user_id, self.editor)
        self.assertEqual(created.target_model, "res.partner")
        self.assertIn("Delivery Note", created.summary)
        self.assertEqual(created.object_id, self.env.ref("prisma_customization_guard.object_field"))

        field.with_user(self.editor).write({"field_description": "Delivery Remark", "readonly": True})
        updated = self.changes("ir.model.fields", res_id=field.id, operation="update")
        self.assertEqual(len(updated), 1)
        values = updated._values()["fields"]
        self.assertEqual(values["field_description"]["old"], "Delivery Note")
        self.assertEqual(values["field_description"]["new"], "Delivery Remark")
        self.assertEqual(values["readonly"]["old_display"], "No")
        self.assertEqual(values["readonly"]["new_display"], "Yes")
        self.assertIn("Delivery Remark", updated.values_html)

        field_id = field.id
        field.with_user(self.editor).unlink()
        deleted = self.changes("ir.model.fields", res_id=field_id, operation="delete")
        self.assertEqual(len(deleted), 1)
        self.assertIn("Delivery Remark", deleted.record_name)

    def test_same_value_is_not_logged(self):
        field = self.make_field(self.editor)
        field.with_user(self.editor).write({"field_description": "Delivery Note"})
        self.assertFalse(self.changes("ir.model.fields", res_id=field.id, operation="update"))

    def test_view_difference_and_summary(self):
        view = self.make_view(self.editor)
        view.with_user(self.editor).write({
            "arch": "<xpath expr=\"//field[@name='name']\" position=\"after\">"
                    "<field name=\"ref\"/><field name=\"comment\"/></xpath>"})
        change = self.changes("ir.ui.view", res_id=view.id, operation="update")
        self.assertEqual(len(change), 1)
        self.assertIn("comment", change.summary)
        self.assertIn("fields added", change.summary)
        self.assertTrue(change.has_text)
        self.assertIn("pcg-add", change.diff_html)
        self.assertIn("comment", change.new_text)
        self.assertNotIn("comment", change.old_text)

    def test_website_pages_are_left_out(self):
        if "website_id" not in self.env["ir.ui.view"]._fields:
            self.skipTest("Website is not installed")
        website = self.env["website"].search([], limit=1)
        view = self.make_view(self.editor, name="pcg.website.page", website_id=website.id)
        view.with_user(self.editor).write({"name": "pcg.website.page.2"})
        self.assertFalse(self.changes("ir.ui.view", res_id=view.id))

    def test_install_mode_is_left_out(self):
        self.env["ir.model.fields"].with_context(install_mode=True, install_module="x").with_user(self.editor).create({
            "name": "x_pcg_install", "field_description": "Install", "model_id": self.partner_model.id,
            "ttype": "char"})
        self.assertFalse(self.changes("ir.model.fields", record_name="Install (res.partner)"))
        self.assertFalse(self.env["pcg.change"].sudo().search([("summary", "ilike", "x_pcg_install")]))

    def test_sudo_changes_follow_the_setting(self):
        param = self.env["ir.config_parameter"].sudo().create({"key": "pcg.test.key", "value": "1"})
        self.assertFalse(self.changes("ir.config_parameter", res_id=param.id))
        self.set_param("log_sudo", "True")
        param.write({"value": "2"})
        self.assertTrue(self.changes("ir.config_parameter", res_id=param.id, operation="update"))

    def test_system_parameter_by_hand_is_high_risk(self):
        param = self.env["ir.config_parameter"].with_user(self.editor).create({"key": "pcg.hand", "value": "a"})
        param.with_user(self.editor).write({"value": "b"})
        change = self.changes("ir.config_parameter", res_id=param.id, operation="update")
        self.assertEqual(change.risk, "high")
        self.assertEqual(change.review_state, "to_review")
        self.assertEqual(change.old_text, "a")
        self.assertEqual(change.new_text, "b")

    def test_python_server_action_is_high_risk(self):
        action = self.env["ir.actions.server"].with_user(self.editor).create({
            "name": "PCG mark partners", "model_id": self.partner_model.id, "state": "code",
            "code": "records.write({'comment': 'x'})"})
        change = self.changes("ir.actions.server", res_id=action.id, operation="create")
        self.assertEqual(change.risk, "high")
        self.assertEqual(change.review_state, "to_review")
        self.assertIn("records.write", change.new_text)

    def test_user_rights_change_is_logged(self):
        self.employee.with_user(self.editor).write(
            {"group_ids": [(4, self.env.ref("base.group_partner_manager").id)]})
        change = self.changes("res.users", res_id=self.employee.id, operation="update")
        self.assertEqual(len(change), 1)
        self.assertEqual(change.risk, "high")
        self.assertIn("Creation", change._values()["fields"]["group_ids"]["new_display"])
        # Preferences and other fields of users are not watched.
        self.employee.with_user(self.editor).write({"signature": "<p>Hi</p>"})
        self.assertEqual(len(self.changes("res.users", res_id=self.employee.id)), 1)

    def test_inactive_object_is_not_logged(self):
        self.env.ref("prisma_customization_guard.object_field").active = False
        field = self.make_field(self.editor)
        self.assertFalse(self.changes("ir.model.fields", res_id=field.id))

    def test_only_these_fields(self):
        obj = self.env.ref("prisma_customization_guard.object_field")
        obj.tracked_field_ids = self.env.ref("base.field_ir_model_fields__readonly")
        field = self.make_field(self.editor)
        field.with_user(self.editor).write({"field_description": "Other label"})
        self.assertFalse(self.changes("ir.model.fields", res_id=field.id, operation="update"))
        field.with_user(self.editor).write({"readonly": True})
        self.assertTrue(self.changes("ir.model.fields", res_id=field.id, operation="update"))

    def test_client_details_without_request(self):
        field = self.make_field(self.editor)
        change = self.changes("ir.model.fields", res_id=field.id)
        self.assertEqual(change.source, "system")
        self.assertFalse(change.ip_address)

    def test_background_logging_can_be_switched_off(self):
        self.set_param("log_background", "False")
        field = self.make_field(self.editor)
        self.assertFalse(self.changes("ir.model.fields", res_id=field.id))

    def test_automatic_field_copies_are_left_out(self):
        field = self.make_field(self.editor, name="x_pcg_copy", label="Copy Test")
        copies = self.env["ir.model.fields"].search([("name", "=", "x_pcg_copy"), ("id", "!=", field.id)])
        field.with_user(self.editor).unlink()
        deleted = self.changes("ir.model.fields", operation="delete").filtered(lambda c: "x_pcg_copy" in c.record_name)
        self.assertEqual(len(deleted), 1)
        self.assertFalse(copies.exists())

