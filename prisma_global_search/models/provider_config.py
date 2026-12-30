import hashlib
import json
import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

from . import presentation
from .compat import check_access

SEARCHABLE_TYPES = {
    "char", "text", "selection", "integer", "float", "monetary",
    "date", "datetime", "many2one",
}
TEXT_TYPES = {"char", "text", "selection", "many2one"}
SAFE_PREFIX_RE = re.compile(r"^[a-z0-9_-]+$")


class GlobalSearchProviderConfig(models.Model):
    _name = "global.search.provider.config"
    _description = "Global Search Provider Configuration"
    _order = "sequence, name, id"

    name = fields.Char(required=True, translate=True)
    key = fields.Char(required=True, index=True, copy=False)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=50)
    model_id = fields.Many2one(
        "ir.model", required=True, ondelete="cascade", string="Search Model",
        domain=[("transient", "=", False)],
    )
    model_name = fields.Char(related="model_id.model", store=True, index=True)
    prefixes = fields.Char(
        help="Comma-separated shortcuts, for example: product, p, item.",
    )
    family = fields.Char(default="business_records", required=True)
    icon = fields.Char(
        string="Symbol", default="fa-file-text-o",
        help="Shown beside results when there is no app logo.",
    )
    module_icon = fields.Char(
        string="App Logo",
        help="Shown beside results. Filled in from the app the model belongs to; "
             "choose another one if you like.",
    )
    result_limit = fields.Integer(default=10)
    allow_quick_create = fields.Boolean(default=False)
    quick_create_label = fields.Char(
        translate=True, help="What the search offers for a new record. Empty for Odoo's own name, "
        "such as New Quotation. A shortcut for another kind of document keeps that name.")
    attachment_search = fields.Boolean(
        string="Search Linked Attachment Metadata", default=False,
        help="Searches metadata only. File contents and OCR are never searched.",
    )
    attachment_field_ids = fields.Many2many(
        "ir.model.fields",
        "global_search_provider_attachment_field_rel",
        "provider_id",
        "field_id",
        string="Attachment Metadata Fields",
        domain=[("model", "=", "ir.attachment"), ("ttype", "in", ["char", "text", "selection"])],
    )
    field_ids = fields.One2many(
        "global.search.field.config", "provider_id", string="Search and Display Fields",
        copy=True,
    )
    relation_ids = fields.One2many(
        "global.search.relation.config", "provider_id", string="Related Records",
        copy=True,
    )
    company_override_ids = fields.One2many(
        "global.search.company.override", "provider_id", string="Company Overrides",
        copy=True,
    )
    preset_key = fields.Char(index=True, copy=False)
    preset_version = fields.Integer(default=0, copy=False)
    preset_signature = fields.Char(copy=False)
    customized = fields.Boolean(
        readonly=True,
        help="Set automatically after an administrator changes an auto-created preset.",
    )

    _key_unique = models.Constraint(
        "unique(key)",
        "Provider key must be unique.",
    )
    _model_unique = models.Constraint(
        "unique(model_id)",
        "Only one provider can configure a model.",
    )

    @api.constrains("key", "family")
    def _check_registry_keys(self):
        for rec in self:
            if not SAFE_PREFIX_RE.match(rec.key or ""):
                raise ValidationError(_("Provider keys may contain only lowercase letters, numbers, dashes, and underscores."))
            if not SAFE_PREFIX_RE.match(rec.family or ""):
                raise ValidationError(_("Family keys may contain only lowercase letters, numbers, dashes, and underscores."))

    @api.constrains("result_limit")
    def _check_result_limit(self):
        for rec in self:
            if not 1 <= rec.result_limit <= 100:
                raise ValidationError(_("Provider result limit must be between 1 and 100."))

    @api.constrains("prefixes")
    def _check_prefixes(self):
        for rec in self:
            prefixes = rec._get_prefixes()
            if len(prefixes) != len(set(prefixes)):
                raise ValidationError(_("A provider cannot contain duplicate prefixes."))
            invalid = [prefix for prefix in prefixes if not SAFE_PREFIX_RE.match(prefix)]
            if invalid:
                raise ValidationError(_("Prefixes may contain only lowercase letters, numbers, dashes, and underscores."))

    @api.constrains("attachment_field_ids")
    def _check_attachment_fields(self):
        for rec in self:
            for field_rec in rec.attachment_field_ids:
                if field_rec.model != "ir.attachment" or field_rec.ttype not in TEXT_TYPES:
                    raise ValidationError(_("Attachment search fields must be safe text metadata fields on ir.attachment."))
                runtime_field = self.env["ir.attachment"]._fields.get(field_rec.name)
                if not runtime_field or not (runtime_field.store or getattr(runtime_field, "search", None)):
                    raise ValidationError(_("Attachment metadata fields must be stored or define a search method."))

    def write(self, vals):
        if not self.env.context.get("enterprise_search_preset_sync"):
            preset_records = self.filtered("preset_key")
            if preset_records and set(vals) - {"customized", "preset_signature"}:
                vals = dict(vals, customized=True)
            self.env["global.search.preset.service"]._schedule_sync()
        return super().write(vals)

    @api.model
    def available_app_icons(self):
        """Logos to choose from in the settings."""
        check_access(self, "write")
        return presentation.installed_app_icons(self.env)

    def _get_prefixes(self):
        self.ensure_one()
        return [
            value.strip().lower()
            for value in (self.prefixes or "").split(",")
            if value.strip()
        ]

    def _is_enabled_for_company(self, company):
        self.ensure_one()
        override = self.company_override_ids.filtered(lambda item: item.company_id == company)[:1]
        if override and override.enabled != "inherit":
            return override.enabled == "enabled"
        return self.active

    def _get_effective_limit(self, company):
        self.ensure_one()
        override = self.company_override_ids.filtered(lambda item: item.company_id == company)[:1]
        return override.result_limit if override and override.result_limit else self.result_limit

    def _configuration_signature(self):
        self.ensure_one()
        payload = {
            "key": self.key,
            "model": self.model_name,
            "prefixes": self._get_prefixes(),
            "family": self.family,
            "fields": [
                (line.field_name, line.use_in_search, line.match_mode, line.weight, line.display_role)
                for line in self.field_ids.sorted(lambda line: (line.sequence, line.id))
            ],
            "relations": [
                (line.field_path, line.direction, line.label, line.max_records)
                for line in self.relation_ids.sorted(lambda line: (line.sequence, line.id))
            ],
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def action_reset_to_preset(self):
        for rec in self:
            if rec.preset_key:
                rec.with_context(enterprise_search_preset_sync=True).write({"customized": False})
        self.env["global.search.preset.service"]._sync_presets(force=True, keys=self.mapped("preset_key"))
        return {"type": "ir.actions.client", "tag": "reload"}

    def action_sync_installed_modules(self):
        """Form-button entry point; Odoo passes the selected provider IDs."""
        summary = self.env["global.search.preset.service"]._sync_presets()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Global Search synchronized"),
                "message": _("Created %(created)s and updated %(updated)s provider presets.", **summary),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }


class GlobalSearchFieldConfig(models.Model):
    _name = "global.search.field.config"
    _description = "Global Search Field Configuration"
    _order = "sequence, id"

    provider_id = fields.Many2one(
        "global.search.provider.config", required=True, ondelete="cascade", index=True,
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    field_id = fields.Many2one("ir.model.fields", required=True, ondelete="cascade")
    field_name = fields.Char(related="field_id.name", store=True)
    field_type = fields.Selection(related="field_id.ttype", store=True)
    use_in_search = fields.Boolean(default=True)
    match_mode = fields.Selection(
        [
            ("exact", "Exact Only"),
            ("exact_prefix", "Exact, Then Starts With"),
            ("exact_prefix_contains", "Exact, Starts With, Then Contains"),
            ("prefix_contains", "Starts With, Then Contains"),
            ("contains", "Contains Only"),
        ],
        default="exact_prefix_contains",
        required=True,
    )
    weight = fields.Integer(default=50)
    display_role = fields.Selection(
        [
            ("none", "Not Shown"),
            ("reference", "Reference"),
            ("title", "Title"),
            ("subtitle", "Subtitle"),
            ("partner", "Partner / Contact"),
            ("amount", "Amount"),
            ("currency", "Currency"),
            ("date", "Date"),
            ("state", "Status"),
            ("owner", "Owner"),
        ],
        default="none",
        required=True,
    )

    _provider_field_unique = models.Constraint(
        "unique(provider_id, field_id)",
        "A field can only appear once per provider.",
    )

    @api.constrains("field_id", "provider_id", "use_in_search", "match_mode", "weight", "display_role")
    def _validate_field(self):
        for rec in self:
            if rec.field_id.model != rec.provider_id.model_name:
                raise ValidationError(_("The selected field must belong to the provider model."))
            if rec.use_in_search and rec.field_id.ttype not in SEARCHABLE_TYPES:
                raise ValidationError(_("Field type %(type)s is not supported for search.", type=rec.field_id.ttype))
            runtime_field = self.env[rec.provider_id.model_name]._fields.get(rec.field_name)
            if rec.use_in_search and (
                not runtime_field or not (runtime_field.store or getattr(runtime_field, "search", None))
            ):
                raise ValidationError(_("Search fields must be stored or define a search method."))
            if rec.use_in_search and not 1 <= rec.weight <= 200:
                raise ValidationError(_("Search field weight must be between 1 and 200."))
            if rec.match_mode != "exact" and rec.field_id.ttype not in TEXT_TYPES:
                raise ValidationError(_("Prefix and contains matching are available only for text-like fields."))
            if rec.display_role == "amount" and rec.field_id.ttype not in {"integer", "float", "monetary"}:
                raise ValidationError(_("Amount display fields must be numeric or monetary."))
            if rec.display_role in {"partner", "currency", "owner"} and rec.field_id.ttype != "many2one":
                raise ValidationError(_("Partner, currency, and owner display fields must be many-to-one fields."))
            if rec.display_role == "date" and rec.field_id.ttype not in {"date", "datetime"}:
                raise ValidationError(_("Date display fields must be date or datetime fields."))

    def _mark_provider_customized(self):
        if not self.env.context.get("enterprise_search_preset_sync"):
            self.env["global.search.preset.service"]._schedule_sync()
            self.mapped("provider_id").filtered("preset_key").write({"customized": True})

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._mark_provider_customized()
        return records

    def write(self, vals):
        result = super().write(vals)
        self._mark_provider_customized()
        return result

    def unlink(self):
        providers = self.mapped("provider_id")
        result = super().unlink()
        if not self.env.context.get("enterprise_search_preset_sync"):
            providers.filtered("preset_key").write({"customized": True})
        return result


class GlobalSearchCompanyOverride(models.Model):
    _name = "global.search.company.override"
    _description = "Global Search Company Override"

    provider_id = fields.Many2one(
        "global.search.provider.config", required=True, ondelete="cascade", index=True,
    )
    company_id = fields.Many2one("res.company", required=True, ondelete="cascade", index=True)
    enabled = fields.Selection(
        [("inherit", "As in Settings"), ("enabled", "Always On"), ("disabled", "Off")],
        default="inherit",
        required=True,
    )
    result_limit = fields.Integer(help="Leave empty to use the provider result limit.")

    _provider_company_unique = models.Constraint(
        "unique(provider_id, company_id)",
        "Only one override is allowed per provider and company.",
    )

    @api.constrains("result_limit")
    def _check_result_limit(self):
        for rec in self:
            if rec.result_limit and not 1 <= rec.result_limit <= 100:
                raise ValidationError(_("Company result limit must be between 1 and 100."))


class GlobalSearchRelationConfig(models.Model):
    _name = "global.search.relation.config"
    _description = "Global Search Relationship Configuration"
    _order = "sequence, id"

    provider_id = fields.Many2one(
        "global.search.provider.config", required=True, ondelete="cascade", index=True,
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    label = fields.Char(required=True, translate=True)
    field_path = fields.Char(
        help="Validated relational path from the provider model, for example picking_ids or order_id.invoice_ids.",
    )
    direction = fields.Selection(
        [("forward", "Follow a Field"), ("reverse", "Records Pointing Here")],
        default="forward",
        required=True,
    )
    reverse_model_id = fields.Many2one("ir.model", string="Reverse Model", ondelete="cascade")
    reverse_field_id = fields.Many2one("ir.model.fields", string="Reverse Relation Field", ondelete="cascade")
    max_records = fields.Integer(default=10)

    @api.constrains("field_path", "provider_id", "direction", "reverse_model_id", "reverse_field_id", "max_records")
    def _validate_relation(self):
        for rec in self:
            if not 1 <= rec.max_records <= 50:
                raise ValidationError(_("Related-record limit must be between 1 and 50."))
            if rec.direction == "reverse":
                if not rec.reverse_model_id or not rec.reverse_field_id:
                    raise ValidationError(_("Reverse relationships require a model and relation field."))
                if rec.reverse_field_id.model != rec.reverse_model_id.model:
                    raise ValidationError(_("The reverse relation field must belong to the reverse model."))
                relation = rec.reverse_field_id.relation
                if relation != rec.provider_id.model_name:
                    raise ValidationError(_("The reverse relation field must point to the provider model."))
                continue
            parts = [part for part in (rec.field_path or "").split(".") if part]
            if not parts or len(parts) > 3:
                raise ValidationError(_("Relationship paths must contain between one and three fields."))
            model_name = rec.provider_id.model_name
            for part in parts:
                if model_name not in self.env or part not in self.env[model_name]._fields:
                    raise ValidationError(_("Relationship path %(path)s is not valid.", path=rec.field_path))
                field_def = self.env[model_name]._fields[part]
                if field_def.type not in {"many2one", "one2many", "many2many"} or not field_def.comodel_name:
                    raise ValidationError(_("Every part of a relationship path must be relational."))
                model_name = field_def.comodel_name

    def _mark_provider_customized(self):
        if not self.env.context.get("enterprise_search_preset_sync"):
            self.env["global.search.preset.service"]._schedule_sync()
            self.mapped("provider_id").filtered("preset_key").write({"customized": True})

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._mark_provider_customized()
        return records

    def write(self, vals):
        result = super().write(vals)
        self._mark_provider_customized()
        return result

    def unlink(self):
        providers = self.mapped("provider_id")
        result = super().unlink()
        if not self.env.context.get("enterprise_search_preset_sync"):
            providers.filtered("preset_key").write({"customized": True})
        return result
