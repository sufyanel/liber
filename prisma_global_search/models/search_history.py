from datetime import timedelta

from odoo import api, fields, models

from . import search_text

KEEP_RECENT = 50
KEEP_DAYS = 90


class GlobalSearchHistory(models.Model):
    """Searches a user ran, to run them again on any device. A record rule limits
    everyone, administrators included, to their own."""
    _name = "global.search.history"
    _description = "Global Search History"
    _order = "pinned desc, last_used desc, id desc"
    _rec_name = "query"

    user_id = fields.Many2one(
        "res.users", required=True, index=True, ondelete="cascade", default=lambda self: self.env.user)
    query = fields.Char(required=True)
    pinned = fields.Boolean()
    last_used = fields.Datetime(required=True, default=fields.Datetime.now)

    @api.model
    def _find(self, query):
        """The user's entries for a query, whatever its case or accents."""
        key = search_text.fold(search_text.clean_input(query))
        return self.search([("user_id", "=", self.env.uid)]).filtered(
            lambda entry: search_text.fold(entry.query) == key)

    @api.model
    def remember(self, query):
        query = search_text.clean_input(query)
        if len(query) < 2:
            return
        now = fields.Datetime.now()
        entries = self.search([("user_id", "=", self.env.uid)])
        key = search_text.fold(query)
        same = entries.filtered(lambda entry: search_text.fold(entry.query) == key)
        # "atl" was a step on the way to "atlas".
        steps = entries.filtered(
            lambda entry: not entry.pinned and entry not in same
            and key.startswith(search_text.fold(entry.query))
            and entry.last_used >= now - timedelta(minutes=5))
        if same:
            same[0].write({"query": query, "last_used": now, "pinned": any(same.mapped("pinned"))})
        else:
            self.create({"query": query, "last_used": now})
        outdated = entries.filtered(lambda entry: not entry.pinned and entry not in same)[KEEP_RECENT - 1:]
        (same[1:] | steps | outdated).unlink()

    @api.model
    def set_pinned(self, query, pinned=True):
        entries = self._find(query)
        if not entries and pinned:
            self.remember(query)
            entries = self._find(query)
        entries.write({"pinned": bool(pinned)})

    @api.model
    def forget(self, query):
        self._find(query).unlink()

    @api.model
    def clear(self):
        """Forget everything that is not pinned."""
        self.search([("user_id", "=", self.env.uid), ("pinned", "=", False)]).unlink()

    @api.model
    def latest(self, limit=6):
        """Every pinned search, then the latest others."""
        entries = self.search([("user_id", "=", self.env.uid)])
        pinned = entries.filtered("pinned")
        return [
            {"query": entry.query, "pinned": entry.pinned}
            for entry in (pinned | (entries - pinned)[:max(2, limit - len(pinned))])
        ]

    @api.autovacuum
    def _gc_history(self):
        self.search([
            ("pinned", "=", False), ("last_used", "<", fields.Datetime.now() - timedelta(days=KEEP_DAYS)),
        ]).unlink()
