"""Unlocking when Studio is clicked: the check behind the Studio icon, reasons, staying unlocked
while working in Studio and locking again when Studio closes. Runs without Studio: the browser
calls these methods, so they are called here the same way."""
from odoo.tests import HttpCase, new_test_user, tagged

P = "prisma_customization_guard."


@tagged("post_install", "-at_install")
class TestStudioGate(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.params = cls.env["ir.config_parameter"].sudo()
        cls.params.set_str(P + "lock_enabled", "True")
        cls.params.set_str(P + "unlock_mode", "password")
        cls.editor = new_test_user(
            cls.env, login="pcg_gate_editor", password="pcg_gate_editor_pw", name="Gina Gate",
            groups="base.group_system,prisma_customization_guard.group_editor")
        cls.admin = new_test_user(
            cls.env, login="pcg_gate_admin", password="pcg_gate_admin_pw", name="Al Admin",
            groups="base.group_system")
        cls.model_id = cls.env["ir.model"]._get("res.partner").id

    def _call(self, model, method, args=None, kwargs=None, context=None):
        kwargs = dict(kwargs or {}, context=context or {})
        return self.make_jsonrpc_request(f"/web/dataset/call_kw/{model}/{method}", {
            "model": model, "method": method, "args": args or [], "kwargs": kwargs})

    def _gate(self, entering=True):
        return self._call("pcg.unlock", "studio_gate", kwargs={"entering": entering})

    def _unlock(self, reason=None, password="pcg_gate_editor_pw"):
        vals = {"reason": reason} if reason else {}
        wizard = self._call("pcg.unlock", "create", [vals], context={"pcg_studio": True})
        return self._call("pcg.unlock", "action_unlock", [[wizard]],
                          context={"pcg_studio": True, "pcg_password": password})

    def _events(self, event_type, user=None):
        return self.env["pcg.event"].search([("user_id", "=", (user or self.editor).id),
                                             ("event_type", "=", event_type)])

    def test_open_when_lock_is_off(self):
        self.params.set_str(P + "lock_enabled", "False")
        self.authenticate("pcg_gate_admin", "pcg_gate_admin_pw")
        self.assertEqual(self._gate()["state"], "open")
        self.assertTrue(self._events("studio_open", self.admin))

    def test_not_editor_is_refused_before_studio_opens(self):
        self.authenticate("pcg_gate_admin", "pcg_gate_admin_pw")
        gate = self._gate()
        self.assertEqual(gate["state"], "refuse")
        self.assertIn("Editors", gate["message"])
        blocked = self._events("blocked", self.admin)
        self.assertTrue(blocked)
        self.assertEqual(blocked[0].reason, "not_editor")
        self.assertFalse(self._events("studio_open", self.admin))

    def test_unlock_once_then_studio_opens(self):
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        gate = self._gate()
        self.assertEqual(gate["state"], "unlock")
        self.assertEqual(gate["action"]["res_model"], "pcg.unlock")
        self.assertTrue(gate["action"]["context"]["pcg_studio"])
        self.assertFalse(self._events("studio_open"), "nothing opens before the unlock")

        result = self._unlock(reason="Delivery date on quotations")
        self.assertEqual(result["type"], "ir.actions.act_window_close")
        unlock = self._events("unlock")
        self.assertIn("to open Studio", unlock.summary)
        self.assertEqual(unlock.note, "Delivery date on quotations")

        gate = self._gate()
        self.assertEqual(gate["state"], "open")
        self.assertTrue(gate["until"])
        self.assertEqual(self._events("studio_open").note, "Delivery date on quotations")

        # moving around inside Studio checks again without logging another opening
        self.assertEqual(self._gate(entering=False)["state"], "open")
        self.assertEqual(len(self._events("studio_open")), 1)

    def test_wrong_password_keeps_studio_closed(self):
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        with self.assertRaises(Exception), self.assertLogs("odoo.http", level="WARNING"):
            self._unlock(password="wrong")
        self.assertEqual(self._gate()["state"], "unlock")

    def test_reason_required(self):
        self.params.set_str(P + "ask_reason", "required")
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        with self.assertRaises(Exception) as caught, self.assertLogs("odoo.http", level="WARNING"):
            self._unlock()
        self.assertIn("usererror", str(caught.exception).lower())
        self.assertEqual(self._gate()["state"], "unlock", "no unlock without a reason")
        self._unlock(reason="Ticket 4711")
        self.assertEqual(self._gate()["state"], "open")

    def test_reason_kept_on_every_change(self):
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self._unlock(reason="Ticket 4712")
        field_id = self._call("ir.model.fields", "create", [{
            "name": "x_pcg_gate_reason", "field_description": "Gate Reason",
            "model_id": self.model_id, "ttype": "char"}], context={"studio": 1})
        change = self.env["pcg.change"].search([("res_model", "=", "ir.model.fields"), ("res_id", "=", field_id)])
        self.assertEqual(change.reason, "Ticket 4712")
        self.assertEqual(change.source, "studio")
        status = self._call("pcg.unlock", "studio_status")
        self.assertEqual(status["reason"], "Ticket 4712")
        self.assertTrue(any(c["id"] == change.id for c in status["changes"]))

    def test_no_reason_asked(self):
        self.params.set_str(P + "ask_reason", "none")
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        wizard = self._call("pcg.unlock", "create", [{}], context={"pcg_studio": True})
        data = self._call("pcg.unlock", "read", [[wizard], ["ask_reason", "for_studio"]],
                          context={"pcg_studio": True})[0]
        self.assertFalse(data["ask_reason"])
        self.assertTrue(data["for_studio"])

    def test_saves_in_studio_keep_it_unlocked(self):
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self.params.set_str(P + "unlock_minutes", "5")
        self._unlock()
        before = self._gate(entering=False)["until"]
        # a longer unlock time set later shows that a Studio save moved the end forward
        self.params.set_str(P + "unlock_minutes", "300")
        self._call("ir.model.fields", "create", [{
            "name": "x_pcg_gate_keep", "field_description": "Gate Keep",
            "model_id": self.model_id, "ttype": "char"}], context={"studio": 1})
        after = self._gate(entering=False)["until"]
        self.assertNotEqual(before, after)

    def test_saves_outside_studio_do_not_extend(self):
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self.params.set_str(P + "unlock_minutes", "5")
        self._unlock()
        before = self._gate(entering=False)["until"]
        self.params.set_str(P + "unlock_minutes", "300")
        self._call("ir.model.fields", "create", [{
            "name": "x_pcg_gate_plain", "field_description": "Gate Plain",
            "model_id": self.model_id, "ttype": "char"}])
        self.assertEqual(self._gate(entering=False)["until"], before)

    def test_stay_unlocked_can_be_switched_off(self):
        self.params.set_str(P + "studio_keep", "False")
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self.params.set_str(P + "unlock_minutes", "5")
        self._unlock()
        before = self._gate(entering=False)["until"]
        self.params.set_str(P + "unlock_minutes", "300")
        self._call("ir.model.fields", "create", [{
            "name": "x_pcg_gate_nokeep", "field_description": "Gate No Keep",
            "model_id": self.model_id, "ttype": "char"}], context={"studio": 1})
        self.assertEqual(self._gate(entering=False)["until"], before)

    def test_lock_when_leaving_studio(self):
        self.params.set_str(P + "studio_lock_on_leave", "True")
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self._unlock()
        self.assertTrue(self._call("pcg.unlock", "studio_left"))
        self.assertIn("locked again", self._events("studio_leave").summary)
        self.assertEqual(self._gate()["state"], "unlock")

    def test_leaving_studio_keeps_unlock_by_default(self):
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self._unlock()
        self.assertFalse(self._call("pcg.unlock", "studio_left"))
        self.assertEqual(self._gate()["state"], "open")

    def test_lock_now_from_studio(self):
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self._unlock()
        self._call("pcg.unlock", "studio_lock")
        self.assertIn("from Studio", self._events("lock").summary)
        self.assertEqual(self._gate()["state"], "unlock")

    def test_change_hours_refuse_studio(self):
        self.params.set_str(P + "window_enabled", "True")
        self.params.set_str(P + "window_days", "none")
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        gate = self._gate()
        self.assertEqual(gate["state"], "refuse")
        self.assertIn("change hours", gate["message"])

    def test_paused_after_wrong_attempts(self):
        self.params.set_str(P + "max_attempts", "2")
        for _attempt in range(2):
            self.env["pcg.event"].create({"user_id": self.editor.id, "event_type": "unlock_failed"})
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        gate = self._gate()
        self.assertEqual(gate["state"], "refuse")
        self.assertIn("paused", gate["message"])

    def test_ask_at_save_when_studio_gate_is_off(self):
        """With Ask When Opening Studio off, Studio opens and the first save asks, as before."""
        self.params.set_str(P + "studio_gate", "False")
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self.assertEqual(self._gate()["state"], "open")
        with self.assertRaises(Exception) as caught, self.assertLogs("odoo.http", level="WARNING"):
            self._call("ir.model.fields", "create", [{
                "name": "x_pcg_gate_off", "field_description": "Gate Off",
                "model_id": self.model_id, "ttype": "char"}], context={"studio": 1})
        self.assertIn("redirectwarning", str(caught.exception).lower())

    def test_no_unlock_step(self):
        self.params.set_str(P + "unlock_mode", "none")
        self.authenticate("pcg_gate_editor", "pcg_gate_editor_pw")
        self.assertEqual(self._gate()["state"], "open")


@tagged("post_install", "-at_install")
class TestSignInAddress(HttpCase):
    """Signing in as an administrator stores the database address. The lock must not refuse it."""

    def test_sign_in_updates_address_without_block(self):
        from unittest.mock import patch
        params = self.env["ir.config_parameter"].sudo()
        params.set_str(P + "lock_enabled", "True")
        user = new_test_user(self.env, login="pcg_signin_admin", name="Sid Signin", groups="base.group_system")
        guard = type(self.env["pcg.guard"])
        with patch.object(guard, "_request_path", lambda self: "/web/login"):
            params.with_user(user).sudo(False).set_str("web.base.url", "http://example.test:8069")
            self.assertEqual(params.get_str("web.base.url"), "http://example.test:8069")
            # any other parameter stays locked, even from the sign in page
            with self.assertRaises(Exception):
                params.with_user(user).sudo(False).set_str("pcg.other.key", "1")
        with patch.object(guard, "_request_path", lambda self: "/odoo/settings"):
            with self.assertRaises(Exception):
                params.with_user(user).sudo(False).set_str("web.base.url", "http://other.test")
