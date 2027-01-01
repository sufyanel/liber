from odoo import api, fields, models
from odoo.exceptions import ValidationError

RISK_LEVELS = [("low", "Low"), ("medium", "Medium"), ("high", "High")]
RISK_ORDER = {"low": 1, "medium": 2, "high": 3}

# Fields that change on their own (dates, counters, caches) and say nothing about a customization.
IGNORED_FIELDS = {
    "id", "write_date", "write_uid", "create_date", "create_uid", "display_name", "__last_update",
    "last_run", "nextcall", "lastcall", "failure_count", "first_failure_date", "arch_updated",
    "arch_prev", "arch_fs", "arch_base", "arch", "model_data_id", "xml_id", "binding_model_id",
    "webhook_uuid", "url", "state_from_id", "is_standard", "kind",
}

# The objects this app can watch. The key is the technical model, the value the field that holds
# the long text shown as a difference (empty when the object has none).
SUPPORTED = {
    "ir.ui.view": "arch_db",
    "ir.model": "",
    "ir.model.fields": "",
    "ir.model.fields.selection": "",
    "ir.ui.menu": "",
    "ir.actions.act_window": "",
    "ir.actions.server": "code",
    "ir.actions.report": "",
    "base.automation": "",
    "ir.cron": "",
    "ir.access": "",
    "res.groups": "",
    "res.users": "",
    "ir.config_parameter": "value",
    "mail.template": "body_html",
    "ir.default": "",
}


class PcgObject(models.Model):
    _name = "pcg.object"
    _description = "Watched Object"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    model_id = fields.Many2one(
        "ir.model", string="Object", required=True, ondelete="cascade",
        domain=[("model", "in", list(SUPPORTED))],
        help="The kind of customization this line watches, such as Views or Fields.")
    model = fields.Char(related="model_id.model", store=True, string="Technical Name")
    active = fields.Boolean(default=True, help="Changes are recorded only for active objects.")
    log_changes = fields.Boolean(
        string="Record Changes", default=True,
        help="Keep a line in the change log for every creation, change and deletion.")
    lock = fields.Boolean(
        string="Lock", default=True,
        help="When locking is switched on in Settings, only Editors can change this object, "
             "and only while customizing is unlocked.")
    risk = fields.Selection(
        RISK_LEVELS, string="Risk", required=True, default="medium",
        help="Used for alerts, reviews and the reports. Server actions and automations that run "
             "Python code are always high risk.")
    alert = fields.Boolean(
        string="Alert", default=False,
        help="Send an alert to the alert recipients in Settings on every change of this object.")
    tracked_field_ids = fields.Many2many(
        "ir.model.fields", string="Only These Fields",
        domain="[('model_id', '=', model_id), ('store', '=', True)]",
        help="Leave empty to record every stored field. Fill it to record only these fields.")
    ignored_field_ids = fields.Many2many(
        "ir.model.fields", "pcg_object_ignored_field_rel", "object_id", "field_id",
        string="Never Record",
        domain="[('model_id', '=', model_id), ('store', '=', True)]",
        help="Fields that change often and mean nothing to you. Changes to only these fields are not recorded.")
    description = fields.Text(translate=True)
    change_ids = fields.One2many("pcg.change", "object_id", string="Changes")
    change_count = fields.Integer(compute="_compute_stats", string="Changes in 30 Days")
    review_count = fields.Integer(compute="_compute_stats", string="To Review")
    last_change_date = fields.Datetime(compute="_compute_stats", string="Last Change")
    color = fields.Integer(compute="_compute_stats")
    lock_active = fields.Boolean(compute="_compute_stats", string="Locked Now")

    _model_unique = models.Constraint("UNIQUE(model_id)", "Each object can be watched only once.")

    @api.constrains("model_id")
    def _check_supported(self):
        for rec in self:
            if rec.model_id.model not in SUPPORTED:
                raise ValidationError(self.env._("%s cannot be watched by this app.", rec.model_id.name))

    def _compute_stats(self):
        since = fields.Datetime.subtract(fields.Datetime.now(), days=30)
        Change = self.env["pcg.change"]
        counts = dict(Change._read_group(
            [("object_id", "in", self.ids), ("date", ">=", since)], ["object_id"], ["__count"]))
        reviews = dict(Change._read_group(
            [("object_id", "in", self.ids), ("review_state", "=", "to_review")], ["object_id"], ["__count"]))
        last = dict(Change._read_group([("object_id", "in", self.ids)], ["object_id"], ["date:max"]))
        locking = self.env["pcg.guard"]._setting("lock_enabled", "bool")
        for rec in self:
            rec.lock_active = locking and rec.lock and rec.active
            rec.change_count = counts.get(rec, 0)
            rec.review_count = reviews.get(rec, 0)
            rec.last_change_date = last.get(rec)
            rec.color = {"high": 1, "medium": 2, "low": 10}[rec.risk] if rec.active else 0

    # Rules are read on every write of a watched object, so they are cached per model name.
    @api.model
    @api.ormcache("model_name")
    def _get_rule(self, model_name):
        rec = self.sudo().search([("model", "=", model_name), ("active", "=", True)], limit=1)
        if not rec:
            return None
        Model = self.env[model_name]
        if rec.tracked_field_ids:
            names = set(rec.tracked_field_ids.mapped("name"))
        else:
            names = {
                name for name, field in Model._fields.items()
                if field.store and not field.compute and name not in IGNORED_FIELDS
                and field.type not in ("binary", "one2many")
            }
            # Automations and menus list their children; keep those that people edit.
            for keep in ("action_server_ids", "on_change_field_ids", "trigger_field_ids"):
                if keep in Model._fields:
                    names.add(keep)
        names -= set(rec.ignored_field_ids.mapped("name"))
        if model_name == "ir.ui.view":
            names.add("arch_db")
        return {
            "id": rec.id,
            "log": rec.log_changes,
            "lock": rec.lock,
            "risk": rec.risk,
            "alert": rec.alert,
            "fields": frozenset(names),
            "text_field": SUPPORTED.get(model_name) or "",
        }

    @api.model_create_multi
    def create(self, vals_list):
        res = super().create(vals_list)
        self.env.transaction.invalidate_ormcache()
        return res

    def write(self, vals):
        res = super().write(vals)
        self.env.transaction.invalidate_ormcache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.transaction.invalidate_ormcache()
        return res

    def action_open_changes(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("prisma_customization_guard.action_pcg_change")
        action["domain"] = [("object_id", "=", self.id)]
        action["context"] = {"search_default_last_30_days": 1}
        action["name"] = self.name
        return action

    def action_open_reviews(self):
        action = self.action_open_changes()
        action["context"] = {"search_default_to_review": 1}
        return action
