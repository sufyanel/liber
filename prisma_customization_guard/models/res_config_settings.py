from odoo import api, fields, models

P = "prisma_customization_guard."


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pcg_lock_enabled = fields.Boolean(
        string="Lock Customizing", config_parameter=P + "lock_enabled",
        help="Only Customization Editors can change locked objects, in Studio, in developer mode and through the API.")
    pcg_unlock_mode = fields.Selection(
        [("none", "No unlock step"), ("password", "Own password"),
         ("password_2fa", "Own password and 2FA code when the user has 2FA"),
         ("require_2fa", "Own password and 2FA code, 2FA required")],
        string="Unlock With", default="password", config_parameter=P + "unlock_mode",
        help="What an Editor enters to unlock customizing. Nobody shares a password: each Editor uses their own.")
    pcg_unlock_minutes = fields.Integer(
        string="Unlocked For", default=30, config_parameter=P + "unlock_minutes",
        help="Minutes customizing stays unlocked in that browser session. It locks again on its own.")
    pcg_max_attempts = fields.Integer(
        string="Wrong Attempts Allowed", default=5, config_parameter=P + "max_attempts",
        help="After this many wrong passwords or codes in a row, unlocking is paused.")
    pcg_lockout_minutes = fields.Integer(
        string="Pause After Wrong Attempts", default=15, config_parameter=P + "lockout_minutes")
    pcg_studio_gate = fields.Boolean(
        string="Ask When Opening Studio", default=True, config_parameter=P + "studio_gate",
        help="Editors unlock when they click the Studio icon, once, instead of when they first save in Studio. "
             "People who may not customize are told so before Studio opens.")
    pcg_studio_keep = fields.Boolean(
        string="Stay Unlocked While Working in Studio", default=True, config_parameter=P + "studio_keep",
        help="Each save in Studio moves the end of the unlock forward, so nobody is stopped in the middle of work.")
    pcg_studio_lock_on_leave = fields.Boolean(
        string="Lock When Leaving Studio", config_parameter=P + "studio_lock_on_leave",
        help="Closing Studio locks customizing again for that browser.")
    pcg_ask_reason = fields.Selection(
        [("none", "Do not ask"), ("optional", "Ask, may stay empty"), ("required", "Required")],
        string="Reason for Unlocking", default="optional", config_parameter=P + "ask_reason",
        help="The reason is kept on the unlock event and on every change made while unlocked.")
    pcg_allow_api = fields.Boolean(
        string="Allow API Changes", config_parameter=P + "allow_api",
        help="Let Editors change locked objects through XML-RPC, JSON-RPC and JSON-2 without unlocking. "
             "Use it for deployment scripts.")
    pcg_allow_background = fields.Boolean(
        string="Allow Scheduled Actions", default=True, config_parameter=P + "allow_background",
        help="Scheduled actions and server scripts that run as an Editor can change locked objects.")
    pcg_window_enabled = fields.Boolean(string="Change Hours", config_parameter=P + "window_enabled")
    pcg_window_mon = fields.Boolean(string="Monday", default=True)
    pcg_window_tue = fields.Boolean(string="Tuesday", default=True)
    pcg_window_wed = fields.Boolean(string="Wednesday", default=True)
    pcg_window_thu = fields.Boolean(string="Thursday", default=True)
    pcg_window_fri = fields.Boolean(string="Friday", default=True)
    pcg_window_sat = fields.Boolean(string="Saturday")
    pcg_window_sun = fields.Boolean(string="Sunday")
    pcg_window_start = fields.Float(string="From", default=8.0, config_parameter=P + "window_start")
    pcg_window_end = fields.Float(string="To", default=18.0, config_parameter=P + "window_end")

    pcg_log_ip = fields.Boolean(string="Record IP Address", default=True, config_parameter=P + "log_ip")
    pcg_log_browser = fields.Boolean(string="Record Browser", default=True, config_parameter=P + "log_browser")
    pcg_log_country = fields.Boolean(
        string="Record Country", default=True, config_parameter=P + "log_country",
        help="Looked up in Odoo's own local GeoIP file when the server has one. No address is sent outside.")
    pcg_log_sudo = fields.Boolean(
        string="Record Automatic Changes", config_parameter=P + "log_sudo",
        help="Also record changes Odoo makes on its own while someone works, for example when Settings are saved.")
    pcg_log_background = fields.Boolean(
        string="Record Scheduled Changes", default=True, config_parameter=P + "log_background",
        help="Record changes made by scheduled actions and server scripts.")
    pcg_log_settings = fields.Boolean(
        string="Record Changes Made By Saving Settings", default=True, config_parameter=P + "log_settings",
        help="Odoo switches views and groups on and off when Settings are saved. These are recorded but never "
             "locked, reviewed or alerted.")
    pcg_ignore_website = fields.Boolean(
        string="Leave Website Pages Out", default=True, config_parameter=P + "ignore_website",
        help="Pages and blocks changed in the website editor are content, not customizations.")

    pcg_review_from = fields.Selection(
        [("none", "No review"), ("high", "High risk changes"), ("medium", "Medium and high risk changes"),
         ("low", "Every change")],
        string="Changes To Review", default="high", config_parameter=P + "review_from")
    pcg_alert_from = fields.Selection(
        [("none", "No alerts"), ("high", "High risk changes"), ("medium", "Medium and high risk changes"),
         ("low", "Every change")],
        string="Alert On", default="high", config_parameter=P + "alert_from")
    pcg_alert_blocked = fields.Boolean(
        string="Alert On Blocked Changes", default=True, config_parameter=P + "alert_blocked")
    pcg_alert_user_ids = fields.Many2many(
        "res.users", string="Alert Recipients", compute="_compute_pcg_alert_user_ids",
        inverse="_inverse_pcg_alert_user_ids", domain=[("share", "=", False)])
    pcg_digest = fields.Selection(
        [("none", "No summary"), ("daily", "Daily"), ("weekly", "Weekly")],
        string="Summary Email", default="weekly", config_parameter=P + "digest")
    pcg_retention_days = fields.Integer(
        string="Keep Log For", default=0, config_parameter=P + "retention_days",
        help="Days to keep changes and events. 0 keeps them for ever. Changes still to review are always kept.")
    pcg_keep_high_risk = fields.Boolean(
        string="Always Keep High Risk Changes", default=True, config_parameter=P + "keep_high_risk")
    pcg_editor_count = fields.Integer(compute="_compute_pcg_counts")
    pcg_object_count = fields.Integer(compute="_compute_pcg_counts")

    def _compute_pcg_counts(self):
        group = self.env.ref("prisma_customization_guard.group_editor", raise_if_not_found=False)
        editors = group.sudo().all_user_ids.filtered(lambda u: not u.share) if group else self.env["res.users"]
        objects = self.env["pcg.object"].sudo().search_count([("active", "=", True)])
        for rec in self:
            rec.pcg_editor_count = len(editors)
            rec.pcg_object_count = objects

    @api.depends("company_id")
    def _compute_pcg_alert_user_ids(self):
        raw = self.env["ir.config_parameter"].sudo().get_str(P + "alert_user_ids")
        ids = [int(x) for x in raw.split(",") if x.strip().isdigit()]
        users = self.env["res.users"].sudo().browse(ids).exists()
        for rec in self:
            rec.pcg_alert_user_ids = users

    def _inverse_pcg_alert_user_ids(self):
        for rec in self:
            self.env["ir.config_parameter"].sudo().set_str(
                P + "alert_user_ids", ",".join(str(i) for i in rec.pcg_alert_user_ids.ids))

    @api.model
    def get_values(self):
        res = super().get_values()
        raw = self.env["ir.config_parameter"].sudo().get_str(P + "window_days", "mon,tue,wed,thu,fri")
        days = set(raw.split(","))
        for day in ("mon", "tue", "wed", "thu", "fri", "sat", "sun"):
            res["pcg_window_" + day] = day in days
        return res

    def set_values(self):
        before = {}
        params = self.env["ir.config_parameter"].sudo()
        tracked = ("lock_enabled", "unlock_mode", "unlock_minutes", "allow_api", "window_enabled", "review_from",
                   "alert_from", "retention_days", "studio_gate", "studio_keep", "studio_lock_on_leave", "ask_reason")
        for key in tracked:
            before[key] = params.get_str(P + key)
        super().set_values()
        for rec in self:
            days = [d for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun") if rec["pcg_window_" + d]]
            params.set_str(P + "window_days", ",".join(days) or "none")
        changed = [key for key in tracked if params.get_str(P + key) != before[key]]
        if changed:
            labels = {name: self._fields["pcg_" + name].string for name in changed}
            self.env["pcg.guard"]._record_event(
                "settings", summary=self.env._("Settings changed: %s", ", ".join(labels.values())))

    def execute(self):
        return super(ResConfigSettings, self.with_context(pcg_settings=True)).execute()

    def action_pcg_open_editors(self):
        group = self.env.ref("prisma_customization_guard.group_editor")
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Customization Editors"),
            "res_model": "res.groups",
            "res_id": group.id,
            "views": [(False, "form")],
            "target": "current",
        }
