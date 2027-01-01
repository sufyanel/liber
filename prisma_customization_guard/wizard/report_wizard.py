from odoo import api, fields, models

from ..models.guard_change import OPERATIONS, SOURCES
from ..models.guard_object import RISK_LEVELS, RISK_ORDER


class PcgReportWizard(models.TransientModel):
    _name = "pcg.report.wizard"
    _description = "Customization Change Report"

    date_from = fields.Date(string="From", required=True,
                            default=lambda self: fields.Date.subtract(fields.Date.context_today(self), days=30))
    date_to = fields.Date(string="To", required=True, default=fields.Date.context_today)
    user_ids = fields.Many2many("res.users", string="Changed By", help="Leave empty for everyone.")
    object_ids = fields.Many2many("pcg.object", string="Objects", help="Leave empty for every object.")
    min_risk = fields.Selection(RISK_LEVELS, string="Lowest Risk", default="low", required=True)
    operation = fields.Selection(OPERATIONS, string="Only", help="Leave empty for every kind of change.")
    source = fields.Selection(SOURCES, string="Made In", help="Leave empty for every source.")
    show_details = fields.Boolean(string="Show Before and After", default=True)
    show_events = fields.Boolean(string="Add Unlocks and Blocked Changes", default=True)
    change_count = fields.Integer(compute="_compute_change_count", string="Changes Found")

    def _domain(self):
        self.ensure_one()
        start = fields.Datetime.to_datetime(self.date_from)
        end = fields.Datetime.add(fields.Datetime.to_datetime(self.date_to), days=1)
        domain = [("date", ">=", start), ("date", "<", end)]
        if self.user_ids:
            domain.append(("user_id", "in", self.user_ids.ids))
        if self.object_ids:
            domain.append(("object_id", "in", self.object_ids.ids))
        if self.operation:
            domain.append(("operation", "=", self.operation))
        if self.source:
            domain.append(("source", "=", self.source))
        risks = [key for key, _label in RISK_LEVELS if RISK_ORDER[key] >= RISK_ORDER[self.min_risk]]
        domain.append(("risk", "in", risks))
        return domain

    @api.depends("date_from", "date_to", "user_ids", "object_ids", "min_risk", "operation", "source")
    def _compute_change_count(self):
        for rec in self:
            rec.change_count = self.env["pcg.change"].search_count(rec._domain()) if rec.date_from and rec.date_to else 0

    def action_print(self):
        self.ensure_one()
        return self.env.ref("prisma_customization_guard.action_report_changes").report_action(self)

    def action_open_list(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("prisma_customization_guard.action_pcg_change")
        action["domain"] = self._domain()
        action["context"] = {}
        return action

    def _report_data(self):
        self.ensure_one()
        changes = self.env["pcg.change"].search(self._domain(), order="date asc, id asc")
        events = self.env["pcg.event"]
        if self.show_events:
            start = fields.Datetime.to_datetime(self.date_from)
            end = fields.Datetime.add(fields.Datetime.to_datetime(self.date_to), days=1)
            domain = [("date", ">=", start), ("date", "<", end)]
            if self.user_ids:
                domain.append(("user_id", "in", self.user_ids.ids))
            events = events.search(domain, order="date asc, id asc")
        by_user, by_object, by_risk = {}, {}, {}
        for change in changes:
            by_user[change.user_id.name or "-"] = by_user.get(change.user_id.name or "-", 0) + 1
            name = change.object_id.name or change.res_model
            by_object[name] = by_object.get(name, 0) + 1
            by_risk[change.risk] = by_risk.get(change.risk, 0) + 1
        risk_labels = dict(RISK_LEVELS)
        return {
            "changes": changes,
            "events": events,
            "by_user": sorted(by_user.items(), key=lambda kv: -kv[1]),
            "by_object": sorted(by_object.items(), key=lambda kv: -kv[1]),
            "by_risk": [(risk_labels[k], by_risk.get(k, 0)) for k in ("high", "medium", "low")],
            "to_review": len(changes.filtered(lambda c: c.review_state == "to_review")),
            "blocked": len(events.filtered(lambda e: e.event_type == "blocked")),
            "unlocks": len(events.filtered(lambda e: e.event_type == "unlock")),
        }


class ReportPcgChanges(models.AbstractModel):
    _name = "report.prisma_customization_guard.report_changes"
    _description = "Customization Change Report"

    @api.model
    def _get_report_values(self, docids, data=None):
        wizards = self.env["pcg.report.wizard"].browse(docids)
        return {
            "doc_ids": docids,
            "doc_model": "pcg.report.wizard",
            "docs": wizards,
            "report_data": {w.id: w._report_data() for w in wizards},
        }
