from odoo import api, fields, models

EVENT_TYPES = [
    ("unlock", "Unlocked"),
    ("lock", "Locked Again"),
    ("unlock_failed", "Wrong Password or Code"),
    ("lockout", "Unlocking Paused"),
    ("blocked", "Change Blocked"),
    ("restore", "Change Undone"),
    ("settings", "Settings Changed"),
    ("studio_open", "Opened Studio"),
    ("studio_leave", "Left Studio"),
]

BLOCK_REASONS = [
    ("not_editor", "Not an Editor"),
    ("locked", "Customizing Locked"),
    ("window", "Outside Change Hours"),
    ("api", "API Not Allowed"),
    ("lockout", "Unlocking Paused"),
]


class PcgEvent(models.Model):
    _name = "pcg.event"
    _description = "Customization Guard Event"
    _order = "date desc, id desc"
    _rec_name = "summary"

    date = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True, index=True)
    user_id = fields.Many2one("res.users", string="User", readonly=True, index=True, ondelete="set null")
    event_type = fields.Selection(EVENT_TYPES, string="Event", required=True, readonly=True, index=True)
    reason = fields.Selection(BLOCK_REASONS, string="Block Reason", readonly=True)
    summary = fields.Char(readonly=True)
    res_model = fields.Char(string="Object", readonly=True)
    ip_address = fields.Char(string="IP Address", readonly=True)
    browser = fields.Char(readonly=True)
    country = fields.Char(readonly=True)
    unlock_minutes = fields.Integer(string="Unlocked For (Minutes)", readonly=True)
    note = fields.Char(string="Reason Given", readonly=True, help="Why the Editor unlocked, when Settings ask for it.")
    day = fields.Date(compute="_compute_day", store=True)

    @api.depends("date")
    def _compute_day(self):
        for rec in self:
            rec.day = rec.date.date() if rec.date else False
