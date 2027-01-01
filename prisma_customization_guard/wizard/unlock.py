import datetime
import time

from odoo import api, fields, models
from odoo.exceptions import AccessDenied, UserError
from odoo.http import request

from odoo import SUPERUSER_ID

from ..models.guard_service import SESSION_KEY, SESSION_REASON


class PcgUnlock(models.TransientModel):
    _name = "pcg.unlock"
    _description = "Unlock Customizing"

    # Never stored: the values reach the server only in the context of the button, as in Odoo's own password check.
    password = fields.Char(string="Your Password", store=False)
    code = fields.Char(string="2FA Code", store=False, help="The 6 digit code from your authenticator app.")
    need_password = fields.Boolean(compute="_compute_need")
    need_code = fields.Boolean(compute="_compute_need")
    is_editor = fields.Boolean(compute="_compute_need")
    lock_enabled = fields.Boolean(compute="_compute_need")
    minutes = fields.Integer(compute="_compute_need", string="Unlocks For")
    unlocked_until = fields.Char(compute="_compute_need", string="Unlocked Until")
    message = fields.Char(compute="_compute_need")
    reason = fields.Char(string="Reason", help="Why you unlock, for example the ticket or the change you are making.")
    ask_reason = fields.Boolean(compute="_compute_need")
    reason_required = fields.Boolean(compute="_compute_need")
    for_studio = fields.Boolean(compute="_compute_need")

    @api.depends_context("uid")
    def _compute_need(self):
        guard = self.env["pcg.guard"]
        mode = guard._setting("unlock_mode", default="password")
        user = self.env.user
        has_totp = bool("totp_enabled" in user._fields and user.sudo().totp_enabled)
        until = guard._session_unlocked_until()
        for rec in self:
            rec.lock_enabled = guard._setting("lock_enabled", "bool")
            rec.is_editor = user.has_group("prisma_customization_guard.group_editor")
            rec.need_password = mode != "none"
            rec.need_code = mode == "require_2fa" or (mode == "password_2fa" and has_totp)
            rec.minutes = guard._setting("unlock_minutes", "int", 30) or 30
            ask = guard._setting("ask_reason", default="optional") or "optional"
            rec.ask_reason = ask != "none"
            rec.reason_required = ask == "required"
            rec.for_studio = bool(self.env.context.get("pcg_studio"))
            if until > time.time():
                local = fields.Datetime.context_timestamp(rec, datetime.datetime.fromtimestamp(until))
                rec.unlocked_until = local.strftime("%H:%M")
            else:
                rec.unlocked_until = False
            if not rec.lock_enabled:
                rec.message = self.env._("Locking is switched off in Settings. Everyone with the usual rights can customize.")
            elif not rec.is_editor:
                rec.message = self.env._("You are not a Customization Editor, so unlocking will not let you customize.")
            else:
                rec.message = False

    def _failures(self):
        guard = self.env["pcg.guard"]
        minutes = guard._setting("lockout_minutes", "int", 15) or 15
        since = fields.Datetime.subtract(fields.Datetime.now(), minutes=minutes)
        Event = self.env["pcg.event"].sudo()
        last_ok = Event.search([("user_id", "=", self.env.uid), ("event_type", "=", "unlock")], limit=1)
        if last_ok and last_ok.date > since:
            since = last_ok.date
        return Event.search_count([
            ("user_id", "=", self.env.uid), ("event_type", "=", "unlock_failed"), ("date", ">", since)])

    def action_unlock(self):
        self.ensure_one()
        if not request:
            raise UserError(self.env._("Unlocking only works in a browser session."))
        guard = self.env["pcg.guard"]
        user = self.env.user
        if not user.has_group("prisma_customization_guard.group_editor"):
            raise UserError(self.env._("Only Customization Editors can unlock customizing."))
        max_attempts = guard._setting("max_attempts", "int", 5) or 5
        if self._failures() >= max_attempts:
            guard._record_event_outside(
                "lockout", reason="lockout",
                summary=self.env._("%s tried to unlock again while unlocking was paused", user.name))
            raise UserError(self.env._("Too many wrong attempts. Unlocking is paused for a few minutes."))
        mode = guard._setting("unlock_mode", default="password")
        has_totp = bool("totp_enabled" in user._fields and user.sudo().totp_enabled)
        reason = (self.reason or "").strip()[:250]
        if guard._setting("ask_reason", default="optional") == "required" and not reason:
            raise UserError(self.env._("Please give a reason for unlocking."))
        if mode == "require_2fa" and not has_totp:
            raise UserError(self.env._(
                "Two factor authentication is required to unlock. Switch it on in My Preferences, Security."))
        try:
            if mode != "none":
                user._check_credentials(
                    {"login": user.login, "password": self.env.context.get("pcg_password") or "", "type": "password"},
                    {"interactive": True})
            if mode == "require_2fa" or (mode == "password_2fa" and has_totp):
                code = "".join((self.env.context.get("pcg_code") or "").split())
                if not code.isdigit():
                    raise AccessDenied()
                user._check_credentials({"type": "totp", "token": int(code)}, {"interactive": True})
        except AccessDenied:
            left = max_attempts - self._failures() - 1
            guard._record_event_outside(
                "unlock_failed", summary=self.env._("%s entered a wrong password or code", user.name))
            if left <= 0:
                guard._record_event_outside(
                    "lockout", reason="lockout",
                    summary=self.env._("Unlocking paused for %s after too many wrong attempts", user.name))
            raise UserError(self.env._("The password or code is not correct.")) from None
        minutes = guard._setting("unlock_minutes", "int", 30) or 30
        request.session[SESSION_KEY] = time.time() + minutes * 60
        request.session[SESSION_REASON] = reason
        where = self.env._(" to open Studio") if self.env.context.get("pcg_studio") else ""
        guard._record_event("unlock", unlock_minutes=minutes, note=reason or False,
                            summary=self.env._("%(user)s unlocked customizing for %(m)s minutes%(where)s",
                                               user=user.name, m=minutes, where=where))
        if self.env.context.get("pcg_reload"):
            return {"type": "ir.actions.client", "tag": "reload"}
        if self.env.context.get("pcg_studio"):
            # Studio opens as soon as this dialog closes.
            return {"type": "ir.actions.act_window_close"}
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": self.env._("Customizing unlocked"),
                "message": self.env._("You can customize for the next %s minutes. Save your change again.", minutes),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def action_lock(self):
        if request:
            request.session[SESSION_KEY] = 0
            request.session[SESSION_REASON] = ""
        self.env["pcg.guard"]._record_event("lock", summary=self.env._("%s locked customizing", self.env.user.name))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "info",
                "message": self.env._("Customizing is locked again."),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    # ------------------------------------------------------------------ Studio

    @api.model
    def _until_text(self):
        until = self.env["pcg.guard"]._session_unlocked_until()
        if until <= time.time():
            return False
        local = fields.Datetime.context_timestamp(self, datetime.datetime.fromtimestamp(until))
        return local.strftime("%H:%M")

    @api.model
    def studio_gate(self, entering=True):
        """Called when someone clicks the Studio icon. Says whether Studio may open, needs an unlock first
        or stays closed and why."""
        guard = self.env["pcg.guard"]
        user = self.env.user
        lock_enabled = guard._setting("lock_enabled", "bool")
        result = {"state": "open", "until": False, "message": False}

        def opened():
            result["until"] = self._until_text()
            if entering:
                guard._record_event("studio_open", note=guard._session_reason() or False,
                                    summary=self.env._("%s opened Studio", user.name))
            return result

        if not lock_enabled or user.id == SUPERUSER_ID or not guard._setting("studio_gate", "bool", True):
            return opened()
        refuse = False
        if not user.has_group("prisma_customization_guard.group_editor"):
            refuse = ("not_editor", self.env._(
                "Customizing is locked. Only Customization Editors may use Studio. "
                "Ask an administrator to add you to the Editors."))
        elif not guard._in_change_window(user):
            refuse = ("window", self.env._("Customizing is only allowed during the change hours set in Settings."))
        if refuse:
            guard._record_event_outside(
                "blocked", reason=refuse[0], res_model="ir.ui.view",
                summary=self.env._("%(user)s tried to open Studio: %(why)s", user=user.name,
                                   why=dict(self.env["pcg.event"]._fields["reason"].selection)[refuse[0]]))
            return {"state": "refuse", "until": False, "message": refuse[1]}
        if guard._setting("unlock_mode", default="password") == "none" or guard._is_unlocked():
            return opened()
        if self._failures() >= (guard._setting("max_attempts", "int", 5) or 5):
            return {"state": "refuse", "until": False,
                    "message": self.env._("Unlocking is paused after too many wrong attempts. Try again later.")}
        action = self.env["ir.actions.act_window"]._for_xml_id("prisma_customization_guard.action_pcg_unlock")
        action["context"] = {"dialog_size": "medium", "pcg_studio": True}
        action["name"] = self.env._("Unlock to Open Studio")
        return {"state": "unlock", "action": action, "until": False, "message": False}

    @api.model
    def studio_status(self):
        """What the Guard button in Studio shows."""
        guard = self.env["pcg.guard"]
        user = self.env.user
        today = fields.Datetime.subtract(fields.Datetime.now(), hours=12)
        Change = self.env["pcg.change"].sudo()
        changes = Change.search([("user_id", "=", user.id), ("source", "=", "studio"), ("date", ">=", today)],
                                limit=20)
        risk = dict(Change._fields["risk"].selection)
        return {
            "lock_enabled": guard._setting("lock_enabled", "bool"),
            "until": self._until_text(),
            "reason": guard._session_reason() or False,
            "keep": guard._setting("studio_keep", "bool", True),
            "can_lock": guard._setting("lock_enabled", "bool") and guard._setting("unlock_mode", default="password") != "none",
            "is_manager": user.has_group("prisma_customization_guard.group_manager"),
            "changes": [{
                "id": c.id,
                "time": fields.Datetime.context_timestamp(self, c.date).strftime("%H:%M"),
                "summary": c.summary or "",
                "risk": c.risk,
                "risk_label": risk.get(c.risk, c.risk),
                "review": c.review_state,
            } for c in changes],
        }

    @api.model
    def studio_left(self):
        """Called when Studio closes: lock again when Settings ask for it."""
        guard = self.env["pcg.guard"]
        locked = False
        if guard._setting("lock_enabled", "bool") and guard._setting("studio_lock_on_leave", "bool") \
                and guard._is_unlocked() and request:
            request.session[SESSION_KEY] = 0
            request.session[SESSION_REASON] = ""
            locked = True
        guard._record_event("studio_leave", summary=self.env._(
            "%s left Studio and customizing locked again", self.env.user.name) if locked
            else self.env._("%s left Studio", self.env.user.name))
        return locked

    @api.model
    def studio_lock(self):
        """Lock Now from the Guard button in Studio."""
        if request:
            request.session[SESSION_KEY] = 0
            request.session[SESSION_REASON] = ""
        self.env["pcg.guard"]._record_event("lock", summary=self.env._(
            "%s locked customizing from Studio", self.env.user.name))
        return True
