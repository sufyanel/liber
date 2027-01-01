from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import GuardCase


@tagged("post_install", "-at_install")
class TestReviewRestore(GuardCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(
            cls.env, login="pcg_manager", name="Max Manager",
            groups="base.group_system,prisma_customization_guard.group_manager,prisma_customization_guard.group_editor")

    def test_restore_field_label(self):
        field = self.make_field(self.editor)
        field.with_user(self.editor).write({"field_description": "Wrong Label", "readonly": True})
        change = self.changes("ir.model.fields", res_id=field.id, operation="update")
        self.assertTrue(change.can_restore)
        wizard = self.env["pcg.restore"].with_user(self.manager).create({"change_id": change.id})
        wizard.action_confirm()
        self.assertEqual(field.field_description, "Delivery Note")
        self.assertFalse(field.readonly)
        undo = self.changes("ir.model.fields", res_id=field.id, operation="restore")
        self.assertEqual(len(undo), 1)
        self.assertEqual(undo.restore_of_id, change)
        self.assertEqual(change.restored_by_id, undo)
        self.assertFalse(change.can_restore)
        self.assertEqual(undo.user_id, self.manager)
        self.assertTrue(self.env["pcg.event"].search([("event_type", "=", "restore")]))

    def test_restore_view_arch(self):
        view = self.make_view(self.editor)
        old_arch = view.arch_db
        view.with_user(self.editor).write({
            "arch": "<xpath expr=\"//field[@name='name']\" position=\"after\"><field name=\"comment\"/></xpath>"})
        change = self.changes("ir.ui.view", res_id=view.id, operation="update")
        self.assertEqual(len(change), 1)
        change.with_user(self.manager)._restore()
        self.assertEqual(view.arch_db, old_arch)

    def test_restore_many2many(self):
        group = self.env.ref("base.group_partner_manager")
        self.employee.with_user(self.editor).write({"group_ids": [(4, group.id)]})
        change = self.changes("res.users", res_id=self.employee.id, operation="update")
        change.with_user(self.manager)._restore()
        self.assertNotIn(group, self.employee.group_ids)

    def test_deleted_record_cannot_be_restored(self):
        field = self.make_field(self.editor)
        field.with_user(self.editor).write({"field_description": "Other"})
        change = self.changes("ir.model.fields", res_id=field.id, operation="update")
        field.with_user(self.editor).unlink()
        change.invalidate_recordset()
        self.assertFalse(change.can_restore)
        with self.assertRaises(UserError):
            change.action_restore()

    def test_review_by_auditor(self):
        param = self.env["ir.config_parameter"].with_user(self.editor).create({"key": "pcg.review", "value": "1"})
        change = self.changes("ir.config_parameter", res_id=param.id)
        self.assertEqual(change.review_state, "to_review")
        change.with_user(self.auditor).write({"review_note": "Needed for the new mail server"})
        change.with_user(self.auditor).action_approve()
        self.assertEqual(change.review_state, "approved")
        self.assertEqual(change.reviewer_id, self.auditor)
        change.with_user(self.auditor).action_reset_review()
        self.assertEqual(change.review_state, "to_review")
        with self.assertRaises(UserError):
            change.with_user(self.employee).sudo(False)._set_review("approved")

    def test_review_level_setting(self):
        self.set_param("review_from", "none")
        param = self.env["ir.config_parameter"].with_user(self.editor).create({"key": "pcg.noreview", "value": "1"})
        self.assertEqual(self.changes("ir.config_parameter", res_id=param.id).review_state, "none")
        self.set_param("review_from", "low")
        menu = self.env["ir.ui.menu"].with_user(self.editor).create({"name": "PCG Menu"})
        self.assertEqual(self.changes("ir.ui.menu", res_id=menu.id).review_state, "to_review")

    def test_access_rights(self):
        field = self.make_field(self.editor)
        change = self.changes("ir.model.fields", res_id=field.id)
        with self.assertRaises(AccessError):
            change.with_user(self.employee).read(["summary"])
        self.assertTrue(change.with_user(self.auditor).read(["summary"]))
        with self.assertRaises(AccessError):
            self.env.ref("prisma_customization_guard.object_field").with_user(self.auditor).write({"risk": "low"})
        with self.assertRaises(AccessError):
            change.with_user(self.auditor).unlink()
        with self.assertRaises(AccessError):
            self.env["pcg.restore"].with_user(self.auditor).create({"change_id": change.id})

    def test_restore_warns_about_later_changes(self):
        field = self.make_field(self.editor)
        field.with_user(self.editor).write({"field_description": "Second"})
        field.with_user(self.editor).write({"field_description": "Third"})
        first, second = self.changes("ir.model.fields", res_id=field.id, operation="update").sorted("id")
        wizard = self.env["pcg.restore"].with_user(self.manager).create({"change_id": first.id})
        self.assertEqual(wizard.later_count, 1)
        wizard.action_confirm()
        self.assertEqual(field.field_description, "Delivery Note")
