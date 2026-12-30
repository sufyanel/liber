from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import search_text

CREATE_PARAM = "prisma_global_search.create_key"
CREATE_MODES = [
    ("text", "Type a sign or a word"),
    ("enter", "Press Enter"),
    ("shift", "Press Shift"),
    ("shift+enter", "Press Shift + Enter"),
]


def stored_create_key(env, mode, text):
    """One value for both fields: "+", "new", or "<shift+enter>" for keys."""
    if mode in search_text.CREATE_PRESSES:
        return "<%s>" % mode
    text = (text or "").strip()
    if text and not search_text.is_create_text(text):
        raise ValidationError(env._(
            "The create shortcut must be one word, such as new, or up to three symbols, such "
            "as + or *. Digits, quotes, brackets < > and / have another meaning in the search."))
    return text


class GlobalSearchPreference(models.Model):
    """Search preferences of a user. Not columns of res.users: those would keep
    everyone from logging in between a restart with new code and the upgrade."""
    _name = "global.search.preference"
    _description = "Global Search Preference"
    _rec_name = "user_id"

    user_id = fields.Many2one("res.users", required=True, ondelete="cascade")
    create_key = fields.Char(help="Empty for the setting of the database.")
    # Read on its own: the create key must stay readable between a restart with new
    # code and the upgrade that adds this column.
    scope = fields.Selection(
        [("mine", "Mine"), ("team", "Team"), ("all", "All")], prefetch=False,
        help="Whose work the start screen shows.")
    # A key of global.search.period, "custom", or empty for all dates.
    period = fields.Char(prefetch=False, help="The documents of which days the search window shows.")
    period_from = fields.Date(prefetch=False)
    period_to = fields.Date(prefetch=False)

    _user_unique = models.Constraint(
        "UNIQUE (user_id)",
        "A user has one set of search preferences.",
    )


class ResUsers(models.Model):
    _inherit = "res.users"

    global_search_create_mode = fields.Selection(
        [("default", "As in the settings"), *CREATE_MODES],
        string="Create a Record", compute="_compute_global_search_create",
        inverse="_inverse_global_search_create", user_writeable=True,
        help="How to create a record from the search after typing a document shortcut such as so.")
    global_search_create_key = fields.Char(
        string="Sign or Word", compute="_compute_global_search_create",
        inverse="_inverse_global_search_create", user_writeable=True,
        help="Typed after a document shortcut in the search to create a new record: with + it is "
             "\"so+\", with * it is \"so*\", with new it is \"so new\".")

    def write(self, vals):
        if "global_search_create_key" in vals and "global_search_create_mode" not in vals:
            # A sign on its own means typing it; clearing it returns to the setting.
            typed = (vals["global_search_create_key"] or "").strip()
            vals = dict(vals, global_search_create_mode="text" if typed else "default")
        return super().write(vals)

    @api.model
    def _global_search_default_create_key(self):
        return self.env["ir.config_parameter"].sudo().get_str(CREATE_PARAM) or search_text.CREATE_KEY

    def _global_search_create(self):
        """(key to press or None, text to type) of this user."""
        self.ensure_one()
        own = self.env["global.search.preference"].sudo().search([("user_id", "=", self.id)]).create_key
        return search_text.split_create_key(own or self._global_search_default_create_key())

    # Access to the user is what counts, and Odoo has checked it: people may change
    # their own preferences, administrators anyone's.
    def _compute_global_search_create(self):
        preferences = self.env["global.search.preference"].sudo().search([("user_id", "in", self.ids)])
        keys = {preference.user_id.id: preference.create_key for preference in preferences}
        for user in self:
            own = keys.get(user._origin.id)
            press, text = search_text.split_create_key(own)
            user.global_search_create_mode = press or ("text" if own else "default")
            user.global_search_create_key = text

    def action_global_search_reports(self):
        """The reports on the start screen of the current user, whoever's form it is."""
        return self.env["global.search.financial.report"].action_open_own()

    def _inverse_global_search_create(self):
        Preference = self.env["global.search.preference"].sudo()
        for user in self:
            mode = user.global_search_create_mode
            key = "" if mode == "default" else stored_create_key(
                self.env, mode, user.global_search_create_key or search_text.CREATE_KEY)
            preference = Preference.search([("user_id", "=", user.id)])
            if preference:
                preference.create_key = key
            elif key:
                Preference.create({"user_id": user.id, "create_key": key})
