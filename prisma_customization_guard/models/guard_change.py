import difflib
import json
import re

from lxml import etree

from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.exceptions import UserError

from .guard_object import RISK_LEVELS

OPERATIONS = [("create", "Created"), ("update", "Changed"), ("delete", "Deleted"), ("restore", "Restored")]
SOURCES = [
    ("studio", "Studio"),
    ("developer", "Developer Mode"),
    ("screen", "Screens"),
    ("api", "API"),
    ("import", "Import"),
    ("settings", "Settings Screen"),
    ("system", "Scheduled or System"),
]
REVIEW_STATES = [("none", "No Review Needed"), ("to_review", "To Review"), ("approved", "Approved"),
                 ("rejected", "Rejected")]

FIELD_TAG = re.compile(r"<field\b[^>]*\bname=[\"']([^\"']+)[\"']")


class PcgChange(models.Model):
    _name = "pcg.change"
    _description = "Customization Change"
    _order = "date desc, id desc"
    _rec_name = "summary"

    date = fields.Datetime(required=True, default=fields.Datetime.now, readonly=True, index=True)
    user_id = fields.Many2one("res.users", string="Changed By", readonly=True, index=True, ondelete="set null")
    object_id = fields.Many2one("pcg.object", string="Object", readonly=True, index=True, ondelete="set null")
    res_model = fields.Char(string="Technical Object", readonly=True, index=True)
    res_id = fields.Integer(string="Record ID", readonly=True, index=True)
    record_name = fields.Char(string="Record", readonly=True)
    target_model = fields.Char(
        string="Applies To (Technical)", readonly=True, index=True,
        help="The business object the customization changes, for example sale.order for a field on quotations.")
    target_name = fields.Char(string="Applies To", readonly=True)
    operation = fields.Selection(OPERATIONS, required=True, readonly=True, index=True)
    source = fields.Selection(SOURCES, required=True, readonly=True, default="screen", index=True)
    risk = fields.Selection(RISK_LEVELS, required=True, readonly=True, default="medium", index=True)
    summary = fields.Char(readonly=True)
    changed_fields = fields.Char(string="Changed Fields", readonly=True)
    values_json = fields.Text(readonly=True, help="Field by field old and new values, used by the screens and to restore.")
    old_text = fields.Text(string="Before", readonly=True)
    new_text = fields.Text(string="After", readonly=True)
    diff_html = fields.Html(compute="_compute_diff_html", sanitize=False, string="Difference")
    values_html = fields.Html(compute="_compute_diff_html", sanitize=False, string="Values")
    has_text = fields.Boolean(compute="_compute_diff_html")
    ip_address = fields.Char(string="IP Address", readonly=True)
    browser = fields.Char(readonly=True)
    country = fields.Char(readonly=True)
    unlocked = fields.Boolean(string="Made While Unlocked", readonly=True)
    reason = fields.Char(string="Reason", readonly=True, index="trigram",
                         help="The reason the Editor gave when unlocking, kept on every change made during that unlock.")
    review_state = fields.Selection(REVIEW_STATES, string="Review", default="none", required=True, index=True,
                                    readonly=True)
    reviewer_id = fields.Many2one("res.users", string="Reviewed By", readonly=True)
    review_date = fields.Datetime(readonly=True)
    review_note = fields.Text(string="Review Note")
    restored_by_id = fields.Many2one("pcg.change", string="Undone By", readonly=True, ondelete="set null")
    restore_of_id = fields.Many2one("pcg.change", string="Undoes", readonly=True, ondelete="set null")
    can_restore = fields.Boolean(compute="_compute_can_restore")
    record_exists = fields.Boolean(compute="_compute_can_restore")
    day = fields.Date(compute="_compute_day", store=True, string="Day")

    @api.depends("date")
    def _compute_day(self):
        for rec in self:
            rec.day = rec.date.date() if rec.date else False

    def _values(self):
        try:
            return json.loads(self.values_json or "{}")
        except ValueError:
            return {}

    @api.depends("old_text", "new_text", "values_json")
    def _compute_diff_html(self):
        for rec in self:
            rec.has_text = bool(rec.old_text or rec.new_text)
            rec.diff_html = rec._render_diff() if rec.has_text else False
            rec.values_html = rec._render_values()

    def _render_values(self):
        values = self._values().get("fields", {})
        if not values:
            return False
        rows = []
        for item in values.values():
            rows.append(Markup("<tr><td class='pcg-field'>%s</td><td class='pcg-old'>%s</td><td class='pcg-new'>%s</td></tr>") % (
                item.get("label", ""), item.get("old_display", ""), item.get("new_display", "")))
        head = Markup("<tr><th>%s</th><th>%s</th><th>%s</th></tr>") % (
            self.env._("Field"), self.env._("Before"), self.env._("After"))
        return Markup("<table class='table table-sm pcg-values'><thead>%s</thead><tbody>%s</tbody></table>") % (
            head, Markup("").join(rows))

    @staticmethod
    def _readable(text):
        """Put XML on separate lines so the difference shows the changed element, not one long line."""
        text = text or ""
        stripped = text.strip()
        if stripped.startswith("<"):
            try:
                parser = etree.XMLParser(remove_blank_text=True)
                root = etree.fromstring(("<pcg_root>%s</pcg_root>" % stripped).encode(), parser)
                parts = [etree.tostring(child, pretty_print=True, encoding="unicode") for child in root]
                return "".join(parts)
            except (etree.XMLSyntaxError, ValueError):
                return text
        return text

    def _render_diff(self):
        old = self._readable(self.old_text).splitlines()
        new = self._readable(self.new_text).splitlines()
        lines = []
        for line in difflib.unified_diff(old, new, lineterm="", n=3):
            if line.startswith(("---", "+++")):
                continue
            if line.startswith("@@"):
                css = "pcg-hunk"
            elif line.startswith("+"):
                css = "pcg-add"
            elif line.startswith("-"):
                css = "pcg-del"
            else:
                css = "pcg-same"
            lines.append(Markup("<div class='%s'>%s</div>") % (css, line or " "))
        if not lines:
            return Markup("<p class='text-muted'>%s</p>") % self.env._("The text is the same before and after.")
        return Markup("<div class='pcg-diff'>%s</div>") % Markup("").join(lines)

    def _compute_can_restore(self):
        for rec in self:
            exists = bool(rec.res_model and rec.res_id and rec.res_model in self.env
                          and self.env[rec.res_model].sudo().browse(rec.res_id).exists())
            rec.record_exists = exists
            rec.can_restore = bool(
                exists and rec.operation in ("update", "restore") and not rec.restored_by_id
                and rec._values().get("fields"))

    # ------------------------------------------------------------------ summaries

    @api.model
    def _describe(self, operation, record_label, kind, target_name, field_info, old_text, new_text, res_model):
        """One plain sentence about the change, shown in lists and alerts."""
        _ = self.env._
        verb = {"create": _("Added"), "update": _("Changed"), "delete": _("Removed"),
                "restore": _("Undid a change to")}[operation]
        where = _(" on %s", target_name) if target_name else ""
        sentence = "%s %s %s%s" % (verb, kind.lower(), record_label, where)
        if res_model == "ir.ui.view" and operation == "update" and (old_text or new_text):
            before = set(FIELD_TAG.findall(old_text or ""))
            after = set(FIELD_TAG.findall(new_text or ""))
            added, removed = sorted(after - before), sorted(before - after)
            parts = []
            if added:
                parts.append(_("fields added: %s", ", ".join(added)))
            if removed:
                parts.append(_("fields removed: %s", ", ".join(removed)))
            if parts:
                sentence += " (" + "; ".join(parts) + ")"
        elif operation == "update" and field_info:
            labels = [item["label"] for item in field_info.values()][:4]
            more = len(field_info) - len(labels)
            sentence += ": " + ", ".join(labels) + (_(" and %s more", more) if more > 0 else "")
        return sentence[:250]

    # ------------------------------------------------------------------ actions

    def action_open_record(self):
        self.ensure_one()
        if not self.record_exists:
            raise UserError(self.env._("This record no longer exists."))
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "views": [(False, "form")],
            "target": "current",
        }

    def action_approve(self):
        self._set_review("approved")

    def action_reject(self):
        self._set_review("rejected")

    def action_reset_review(self):
        self.filtered(lambda c: c.review_state in ("approved", "rejected")).write(
            {"review_state": "to_review", "reviewer_id": False, "review_date": False})

    def _set_review(self, state):
        if not self.env.user.has_group("prisma_customization_guard.group_auditor"):
            raise UserError(self.env._("Only Auditors can review changes."))
        self.write({"review_state": state, "reviewer_id": self.env.uid, "review_date": fields.Datetime.now()})

    def action_restore(self):
        self.ensure_one()
        if not self.can_restore:
            raise UserError(self.env._("This change cannot be undone."))
        return {
            "type": "ir.actions.act_window",
            "res_model": "pcg.restore",
            "views": [(False, "form")],
            "target": "new",
            "context": {"default_change_id": self.id},
            "name": self.env._("Undo This Change"),
        }

    def _restore(self):
        """Write the values from before this change back to the record."""
        self.ensure_one()
        record = self.env[self.res_model].browse(self.res_id).exists()
        if not record:
            raise UserError(self.env._("This record no longer exists."))
        values = {}
        for name, item in self._values().get("fields", {}).items():
            field = record._fields.get(name)
            if not field or "old" not in item:
                continue
            old = item["old"]
            if field.type == "many2one":
                old = old or False
                if old and not self.env[field.comodel_name].browse(old).exists():
                    continue
            elif field.type == "many2many":
                ids = self.env[field.comodel_name].browse(old or []).exists().ids
                old = [(6, 0, ids)]
            values[name] = old
        if not values:
            raise UserError(self.env._("Nothing to undo."))
        record.with_context(pcg_restore_of=self.id).write(values)
        return record
