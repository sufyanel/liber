from odoo import fields
from odoo.tests import tagged

from .common import GuardCase


@tagged("post_install", "-at_install")
class TestReportsAlerts(GuardCase):

    def test_overview_counts(self):
        self.make_field(self.editor)
        obj = self.env.ref("prisma_customization_guard.object_field")
        obj.invalidate_recordset()
        self.assertGreaterEqual(obj.change_count, 1)
        self.assertTrue(obj.last_change_date)
        action = obj.action_open_changes()
        self.assertEqual(action["res_model"], "pcg.change")

    def test_report_renders(self):
        field = self.make_field(self.editor)
        field.with_user(self.editor).write({"field_description": "Changed"})
        self.env["ir.ui.menu"].with_user(self.editor).create({"name": "PCG Report Menu"})
        wizard = self.env["pcg.report.wizard"].with_user(self.auditor).create({})
        self.assertGreaterEqual(wizard.change_count, 3)
        data = wizard._report_data()
        self.assertTrue(data["by_user"])
        html, _kind = self.env["ir.actions.report"]._render_qweb_html(
            "prisma_customization_guard.report_changes", wizard.ids)
        self.assertIn(b"Customization Changes", html)
        self.assertIn(b"PCG Report Menu", html)
        action = wizard.action_open_list()
        self.assertEqual(action["res_model"], "pcg.change")

    def test_report_filters(self):
        self.make_field(self.editor)
        self.env["ir.ui.menu"].with_user(self.editor).create({"name": "PCG Filter Menu"})
        wizard = self.env["pcg.report.wizard"].create({
            "user_ids": [(6, 0, self.editor.ids)],
            "object_ids": [(6, 0, self.env.ref("prisma_customization_guard.object_menu").ids)]})
        self.assertEqual(wizard.change_count, 1)
        wizard.min_risk = "high"
        self.assertEqual(wizard.change_count, 0)

    def test_alert_and_digest(self):
        self.set_param("alert_user_ids", str(self.auditor.id))
        before = self.env["mail.mail"].sudo().search_count([])
        self.env["ir.config_parameter"].with_user(self.editor).create({"key": "pcg.alert", "value": "1"})
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), before + 1)
        mail = self.env["mail.mail"].sudo().search([], order="id desc", limit=1)
        self.assertIn(self.auditor.partner_id, mail.recipient_ids)
        self.assertIn("pcg.alert", mail.body_html)
        # Low risk changes do not send an alert with the default setting.
        self.env["ir.ui.menu"].with_user(self.editor).create({"name": "PCG Quiet Menu"})
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), before + 1)
        self.set_param("digest", "daily")
        self.set_param("digest_last", "")
        self.env["pcg.guard"]._cron_digest()
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), before + 2)
        # A second run on the same day sends nothing.
        self.env["pcg.guard"]._cron_digest()
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), before + 2)

    def test_object_alert_switch(self):
        self.set_param("alert_user_ids", str(self.auditor.id))
        self.set_param("alert_from", "none")
        self.env.ref("prisma_customization_guard.object_menu").alert = True
        before = self.env["mail.mail"].sudo().search_count([])
        self.env["ir.ui.menu"].with_user(self.editor).create({"name": "PCG Alert Menu"})
        self.assertEqual(self.env["mail.mail"].sudo().search_count([]), before + 1)

    def test_retention(self):
        menu = self.env["ir.ui.menu"].with_user(self.editor).create({"name": "PCG Old Menu"})
        old = self.changes("ir.ui.menu", res_id=menu.id)
        param = self.env["ir.config_parameter"].with_user(self.editor).create({"key": "pcg.old", "value": "1"})
        high = self.changes("ir.config_parameter", res_id=param.id)
        high.write({"review_state": "approved"})
        long_ago = fields.Datetime.subtract(fields.Datetime.now(), days=400)
        self.env.cr.execute("UPDATE pcg_change SET date = %s WHERE id IN %s", [long_ago, tuple((old | high).ids)])
        self.env["pcg.change"].invalidate_model()
        self.set_param("retention_days", "365")
        self.env["pcg.guard"]._cron_retention()
        self.assertFalse(old.exists())
        self.assertTrue(high.exists(), "High risk changes are kept by default")
        self.set_param("keep_high_risk", "False")
        self.env["pcg.guard"]._cron_retention()
        self.assertFalse(high.exists())

    def test_settings_are_saved_and_logged(self):
        self.set_param("lock_enabled", "False")
        settings = self.env["res.config.settings"].create({
            "pcg_lock_enabled": True, "pcg_unlock_minutes": 45, "pcg_window_sat": True, "pcg_window_mon": False,
            "pcg_alert_user_ids": [(6, 0, self.auditor.ids)]})
        settings.execute()
        guard = self.env["pcg.guard"]
        self.assertTrue(guard._setting("lock_enabled", "bool"))
        self.assertEqual(guard._setting("unlock_minutes", "int"), 45)
        days = guard._setting("window_days").split(",")
        self.assertIn("sat", days)
        self.assertNotIn("mon", days)
        self.assertEqual(guard._alert_partners(), self.auditor.partner_id)
        event = self.env["pcg.event"].search([("event_type", "=", "settings")], limit=1)
        self.assertIn("Lock Customizing", event.summary)
        fresh = self.env["res.config.settings"].create({})
        self.assertTrue(fresh.pcg_window_sat)
        self.assertFalse(fresh.pcg_window_mon)
        self.assertEqual(fresh.pcg_alert_user_ids, self.auditor)
