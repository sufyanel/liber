"""What the search learns from the company: words that mean the same, and what
people search without finding anything."""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from . import search_text

STATS_PARAM = "prisma_global_search.keep_statistics"
KEEP_STATS_DAYS = 180
MAX_ALTERNATIVES = 6


def _words(text):
    return [part.strip() for part in (text or "").split(",") if part.strip()]


class GlobalSearchSynonym(models.Model):
    _name = "global.search.synonym"
    _description = "Global Search Synonym"
    _order = "name"

    name = fields.Char(
        string="Word", required=True,
        help="A word people type, such as client. When a search finds nothing, it is "
             "searched again with each word that means the same.")
    synonyms = fields.Char(
        string="Means the Same As", required=True,
        help="Other words for the same thing, separated by commas, such as customer, buyer. "
             "It works both ways: a search for customer also tries client.")
    active = fields.Boolean(default=True)
    note = fields.Char(help="Why this was added, for the next person who maintains it.")

    @api.constrains("name", "synonyms")
    def _check_words(self):
        for synonym in self:
            word = search_text.fold(synonym.name or "")
            others = [search_text.fold(other) for other in _words(synonym.synonyms)]
            if not others:
                raise ValidationError(self.env._("Give at least one word that means the same as \"%s\".", synonym.name))
            if word in others:
                raise ValidationError(self.env._("\"%s\" cannot be a synonym of itself.", synonym.name))

    @api.model
    def _groups(self):
        """Every set of words that mean the same, folded (no case, no accents)."""
        groups = []
        for synonym in self.sudo().search([]):
            members = [synonym.name] + _words(synonym.synonyms)
            groups.append([search_text.fold(member) for member in members if member.strip()])
        return groups

    @api.model
    def _alternatives(self, tokens):
        """Other ways to say the same words: lists of tokens, one per alternative.
        A whole phrase ("sales order") or a single word may be replaced."""
        if not tokens:
            return []
        folded = [search_text.fold(token) for token in tokens]
        phrase = " ".join(folded)
        found = []
        for group in self._groups():
            if phrase in group and len(folded) > 1:
                found += [member.split() for member in group if member != phrase]
            for index, token in enumerate(folded):
                if token not in group:
                    continue
                for member in group:
                    if member != token:
                        found.append(list(tokens[:index]) + member.split() + list(tokens[index + 1:]))
        unique = []
        for alternative in found:
            if alternative not in unique and [search_text.fold(t) for t in alternative] != folded:
                unique.append(alternative)
        return unique[:MAX_ALTERNATIVES]


class GlobalSearchStatistic(models.Model):
    """What people search, without saying who: one line per search and day."""
    _name = "global.search.stat"
    _description = "Global Search Statistic"
    _order = "searched_on desc, times desc"
    _rec_name = "query"

    query = fields.Char(string="Search", required=True, readonly=True)
    query_key = fields.Char(index=True, readonly=True)
    searched_on = fields.Date(string="Day", required=True, readonly=True, default=fields.Date.context_today, index=True)
    times = fields.Integer(string="Times Searched", default=1, readonly=True,
                           help="How often this was searched that day, by anyone.")
    found = fields.Integer(string="Results", readonly=True,
                           help="How many records the last of these searches found.")
    has_results = fields.Boolean(string="Found Something", compute="_compute_has_results", store=True)
    result = fields.Selection(
        [("found", "Found Something"), ("nothing", "Found Nothing")], string="Result",
        compute="_compute_has_results", store=True,
        help="Whether the search found anything, for the graph and the pivot.")
    answered_as = fields.Char(
        string="Answered As", readonly=True,
        help="When nothing matched as typed: the spelling or the synonym that found the results.")
    company_id = fields.Many2one("res.company", readonly=True, default=lambda self: self.env.company)

    @api.depends("found")
    def _compute_has_results(self):
        for stat in self:
            stat.has_results = stat.found > 0
            stat.result = "found" if stat.found > 0 else "nothing"

    @api.model
    def _enabled(self):
        return self.env["ir.config_parameter"].sudo().get_bool(STATS_PARAM, True)

    @api.model
    def _note(self, query, found, answered_as=None):
        """Count a finished search (the one people stopped at, not every letter)."""
        query = search_text.clean_input(query or "")[:120]
        if len(query) < 2 or not self._enabled():
            return
        Stat = self.sudo()
        key = search_text.fold(query)
        today = fields.Date.context_today(self)
        same = Stat.search([
            ("query_key", "=", key), ("searched_on", "=", today), ("company_id", "=", self.env.company.id)], limit=1)
        values = {"found": max(0, int(found or 0)), "answered_as": (answered_as or "")[:120] or False}
        if same:
            same.write(dict(values, times=same.times + 1, query=query))
        else:
            Stat.create(dict(values, query=query, query_key=key, searched_on=today))

    def action_add_synonym(self):
        """The fix for a search that finds nothing: say what the word means."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Add a Synonym"),
            "res_model": "global.search.synonym",
            "view_mode": "form",
            "target": "new",
            "context": {"default_name": self.query, "default_note": self.env._("Searched without results")},
        }

    def action_try_search(self):
        """Show what the search finds for it now."""
        self.ensure_one()
        found = self.env["global.search.manager"].execute_search(self.query, limit=5)
        count = len(found.get("results") or []) and (found.get("total_count") or len(found["results"]))
        names = ", ".join(str(result.get("reference") or result.get("name") or "") for result in (found.get("results") or [])[:5])
        message = (self.env._("Now finds %(count)s: %(names)s", count=count, names=names) if count
                   else self.env._("Still finds nothing. Add a synonym, or a search field in What Is Searched."))
        return {
            "type": "ir.actions.client", "tag": "display_notification",
            "params": {"title": self.query, "message": message, "type": "success" if count else "warning", "sticky": False},
        }

    @api.autovacuum
    def _gc_statistics(self):
        self.sudo().search([("searched_on", "<", fields.Date.today() - timedelta(days=KEEP_STATS_DAYS))]).unlink()
