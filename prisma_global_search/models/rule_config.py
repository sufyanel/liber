import json
import logging
import re
import time
from datetime import timedelta

import psycopg2
from lxml import etree

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from . import presentation
from .compat import has_field_access
from .work_scope import APPROVER_GROUPS, LIST_LIMIT

# Counting stops here: "999+" says enough, and exact totals of a large table are slow.
COUNT_LIMIT = 1000
# Seconds for the whole section; what does not fit is left out rather than awaited.
ATTENTION_BUDGET = 2.0
# Seconds for the value of one tile; without it the tile shows number and age.
VALUE_BUDGET = 0.5

SAFE_OPERATORS = {
    "=", "!=", "in", "not in", "<", "<=", ">", ">=", "ilike", "not ilike",
}
# A symbol, or a picture of an installed app.
SAFE_ICON = re.compile(r"fa-[a-z0-9-]+|/(?!/)[\w./-]+\.(png|svg|jpe?g|gif|webp)")
DEFAULT_SYMBOL = "fa-exclamation-triangle"
_logger = logging.getLogger(__name__)


class GlobalSearchRuleConfig(models.Model):
    _name = "global.search.rule.config"
    _description = "Global Search Operational Rule"
    _order = "sequence, name, id"

    name = fields.Char(required=True, translate=True)
    key = fields.Char(required=True, index=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=50)
    kind = fields.Selection(
        [("intent", "Question"), ("attention", "Start Screen Tile")],
        required=True,
        default="attention",
    )
    provider_id = fields.Many2one(
        "global.search.provider.config", required=True, ondelete="cascade",
    )
    section = fields.Selection(
        [("approvals", "Awaiting Approval"), ("operations", "Overdue Operations"), ("financials", "Overdue Financials"),
         ("closing", "Reconciliation and Closing"), ("general", "Needs Attention")],
        default="general", required=True, help="Heading on the start screen of the search. Reconciliation and Closing is shown "
             "to accounting users only.",
    )
    check = fields.Selection(
        [
            ("overdue_manufacturing", "Overdue manufacturing orders"),
            ("overdue_payments", "Overdue or unposted payments"),
            ("unreconciled_bank", "Unreconciled bank transactions"),
            ("unreconciled_payments", "Unreconciled payments"),
            ("unreconciled_items", "Unreconciled journal items"),
            ("draft_entries", "Draft entries of past months"),
            ("entries_to_review", "Entries to review of past months"),
            ("open_months", "Months without lock date"),
            ("open_years", "Fiscal years without lock date"),
            ("closing_tasks", "Closing tasks that are due"),
        ],
        string="Built-in Check",
        help="Decides what is counted in place of the conditions.",
    )
    provider_model_id = fields.Many2one(related="provider_id.model_id")
    provider_model_name = fields.Char(related="provider_id.model_name")
    owner_field_id = fields.Many2one(
        "ir.model.fields", string="Assigned To Field", ondelete="set null",
        domain="[('model_id', '=', provider_model_id), ('relation', '=', 'res.users'), ('store', '=', True), "
               "('ttype', 'in', ('many2one', 'many2many'))]",
        help="Says whose work a record is, for Mine and Team and for the unassigned ones. "
             "Left empty, Global Search uses the usual person of the document, such as the salesperson.",
    )
    date_field_id = fields.Many2one(
        "ir.model.fields", string="Date Field", ondelete="cascade",
        domain="[('model_id', '=', provider_model_id), ('ttype', 'in', ('date', 'datetime')), ('store', '=', True)]",
        help="A record counts once this date has passed. It also says how old a record is, and sorts the list. "
             "Left empty, only the conditions decide.",
    )
    days_overdue = fields.Integer(
        string="Days Overdue", default=1,
        help="1 counts a record from the day after the date, 5 from the fifth day after it. "
             "0 also counts what was due earlier today, when the date has a time.",
    )
    trigger_phrases = fields.Char(
        help="Comma-separated phrases. Required for natural-language intents.",
    )
    match_all_words = fields.Boolean(default=False)
    condition_mode = fields.Selection(
        [("all", "All Conditions"), ("any", "Any Condition")], default="all", required=True,
    )
    condition_ids = fields.One2many(
        "global.search.rule.condition", "rule_id", string="Conditions", copy=True,
    )
    severity = fields.Selection(
        [("info", "Information"), ("warning", "Warning"), ("danger", "Critical")],
        default="warning",
        required=True,
    )
    icon = fields.Char(
        help="Shown on the tile. Left empty, the tile has the logo of the app.",
    )
    label_template = fields.Char(
        default="%(count)s records need attention",
        help="May contain the placeholder %(count)s.",
        translate=True,
    )

    _key_unique = models.Constraint(
        "unique(key)",
        "Operational rule key must be unique.",
    )

    @api.constrains("kind", "trigger_phrases")
    def _check_trigger_phrases(self):
        for rec in self:
            if rec.kind == "intent" and not rec._get_trigger_phrases():
                raise ValidationError(_("Natural-language intent rules require at least one trigger phrase."))

    @api.constrains("owner_field_id", "date_field_id", "days_overdue", "provider_id")
    def _check_basis(self):
        for rec in self:
            owner, date = rec.owner_field_id.sudo(), rec.date_field_id.sudo()
            if any(field and field.model != rec.provider_id.model_name for field in (owner, date)):
                raise ValidationError(_("The assigned to and date fields must belong to the records of the rule."))
            if owner and (owner.relation != "res.users" or owner.ttype not in ("many2one", "many2many") or not owner.store):
                raise ValidationError(_("The assigned to field must be a stored field with users."))
            if date and (date.ttype not in ("date", "datetime") or not date.store):
                raise ValidationError(_("The date field must be a stored date."))
            if not 0 <= rec.days_overdue <= 3650:
                raise ValidationError(_("Days overdue must be between 0 and 3650."))

    @api.constrains("icon")
    def _check_icon(self):
        for rec in self:
            if rec.icon and not SAFE_ICON.fullmatch(rec.icon):
                raise ValidationError(_("Choose the icon from the list."))

    def _icons(self, model_name):
        """(picture, symbol) of the tile: the chosen icon, or the logo of the app."""
        self.ensure_one()
        if (self.icon or "").startswith("/"):
            return self.icon, DEFAULT_SYMBOL
        if self.icon:
            return "", self.icon
        return presentation.app_icon(self.env, model_name, self.provider_id.module_icon or ""), DEFAULT_SYMBOL

    @api.onchange("provider_id")
    def _onchange_provider_id(self):
        for name in ("owner_field_id", "date_field_id"):
            if self[name] and self[name].model != self.provider_id.model_name:
                self[name] = False

    def _has_basis(self):
        """Whether the fields of the rule count: built-in checks bring their own."""
        return not self.check or self.check == "overdue_manufacturing"

    def _owner_name(self):
        self.ensure_one()
        return (self._has_basis() and self.sudo().owner_field_id.name) or None

    def _date_name(self):
        self.ensure_one()
        return (self._has_basis() and self.sudo().date_field_id.name) or None

    def _may_read_basis(self):
        """Nobody learns anything from a field they may not see."""
        self.ensure_one()
        Model = self.env[self.provider_id.model_name]
        return all(
            name in Model._fields and has_field_access(Model, Model._fields[name])
            for name in (self._owner_name(), self._date_name()) if name)

    def _overdue_domain(self):
        self.ensure_one()
        name = self._date_name()
        if not name:
            return []
        has_time = self.sudo().date_field_id.ttype == "datetime"
        if has_time and not self.days_overdue:
            return [(name, "<", fields.Datetime.to_string(fields.Datetime.now()))]
        # Whole days: one day overdue is everything before today.
        first = fields.Date.context_today(self) - timedelta(days=max(self.days_overdue, 1) - 1)
        if has_time:
            return [(name, "<", self.env["global.search.attention.check"]._day_start(first))]
        return [(name, "<", fields.Date.to_string(first))]

    def _get_trigger_phrases(self):
        self.ensure_one()
        return [phrase.strip().lower() for phrase in (self.trigger_phrases or "").split(",") if phrase.strip()]

    def _match(self, query):
        """(length of the phrase, words left over), or None."""
        self.ensure_one()
        clean = " ".join((query or "").lower().split())
        for phrase in sorted(self._get_trigger_phrases(), key=len, reverse=True):
            if self.match_all_words:
                wanted = phrase.split()
                found = clean.split()
                if all(word in found for word in wanted):
                    return len(phrase), " ".join(word for word in found if word not in wanted)
            elif phrase in clean:
                match = re.search(r"(?<!\w)%s(?!\w)" % re.escape(phrase), clean)
                if match:
                    return len(phrase), " ".join((clean[:match.start()] + clean[match.end():]).split())
        return None

    @api.model_create_multi
    def create(self, vals_list):
        rules = super().create(vals_list)
        rules._sync_tile_views()
        return rules

    def write(self, vals):
        result = super().write(vals)
        if {"date_field_id", "provider_id", "check"} & set(vals):
            self._sync_tile_views()
        basis = {name: vals[name] for name in ("date_field_id", "days_overdue") if name in vals}
        if basis and not self.env.context.get("enterprise_search_preset_sync"):
            # Typing "overdue tasks" finds what the tile counts.
            for rule in self.filtered(lambda item: item.kind == "attention"):
                self.with_context(active_test=False).search([
                    ("key", "=", "%s_intent" % rule.key), ("kind", "=", "intent"),
                    ("provider_id", "=", rule.provider_id.id)]).write(basis)
        return result

    def _tile_view(self, order=0):
        self.ensure_one()
        view = self.env.ref(
            "prisma_global_search.tile_list_%s_%s" % (self.id, order), raise_if_not_found=False)
        return view if view and view.sudo().active else self.env["ir.ui.view"]

    def _tile_base_view(self, domain):
        """Odoo's own list for these records, with its buttons."""
        model_name = self.provider_id.model_name
        names = {
            "sale.order": "sale.view_quotation_tree",
            "purchase.order": "purchase.purchase_order_view_tree",
            "hr.expense": "hr_expense.view_expenses_tree",
            "hr.leave": "hr_holidays.hr_leave_view_tree",
            # A click opens the document of the activity.
            "mail.activity": "mail.mail_activity_view_tree_open_target",
        }
        kinds = str([item for item in domain if isinstance(item, (list, tuple)) and item[0] == "move_type"])
        name = names.get(model_name)
        if model_name == "account.move":
            name = ("account.view_out_invoice_tree" if "out_" in kinds
                    else "account.view_in_invoice_tree" if "in_" in kinds else "account.view_move_tree")
        view = self.env.ref(name, raise_if_not_found=False) if name else None
        return view or self._default_list(model_name)

    @api.model
    def _default_list(self, model_name):
        """The list Odoo opens for a model; empty when the only one is a tile's."""
        View = self.env["ir.ui.view"]
        view = View.browse(View.default_view(model_name, "list"))
        is_ours = self.env["ir.model.data"].sudo().search_count([
            ("module", "=", "prisma_global_search"), ("model", "=", "ir.ui.view"),
            ("res_id", "=", view.id), ("name", "=like", "tile_list_%")], limit=1)
        return View if is_ours else view

    def _sync_tile_views(self):
        """One list per tile. Made here rather than in XML: the models belong to apps
        that may not be installed."""
        View = self.env["ir.ui.view"].sudo()
        scopes = self.env["global.search.work.scope"].sudo()
        for rule in self.sudo().filtered(lambda item: item.kind == "attention"):
            try:
                with self.env.cr.savepoint():
                    model_name = rule.provider_id.model_name
                    if model_name not in self.env:
                        continue
                    if rule.check:
                        found = self.env["global.search.attention.check"].sudo()._run(rule.check)
                        model_name = found[0] if found else model_name
                    domain = [] if rule.check else rule._build_domain()
                    base = rule.with_context(lang=None)._tile_base_view(domain) if (
                        model_name == rule.provider_id.model_name) else rule._default_list(model_name)
                    value = scopes._value_field(model_name, rule.check)
                    for order, name in enumerate(scopes._age_fields(model_name, domain, rule._date_name())):
                        arch = self._tile_arch(
                            model_name, base.sudo(), value, name,
                            name in [rule._date_name(), *rule.condition_ids.field_id.mapped("name")])
                        values = {
                            "name": "%s.list.enterprise.search.%s" % (model_name, rule.key), "model": model_name,
                            "type": "list", "mode": "primary", "priority": 1000,
                            "inherit_id": base.id, "arch_db": arch,
                        }
                        view = rule._tile_view(order).sudo()
                        if not view:
                            view = View.create(values)
                            self.env["ir.model.data"].sudo().create({
                                "module": "prisma_global_search", "name": "tile_list_%s_%s" % (rule.id, order),
                                "model": "ir.ui.view", "res_id": view.id, "noupdate": True,
                            })
                        elif view.arch_db != arch or view.inherit_id != base or view.model != model_name:
                            view.write(values)
            except Exception as exc:  # noqa: BLE001 a list of a customized app may refuse any change
                # The tile then opens the standard list.
                _logger.warning("Global Search list not made rule=%s: %s", rule.key, exc)

    @api.model
    def _tile_arch(self, model_name, base, value, order, show_date=False):
        E = etree.Element
        columns = []
        if value:
            columns = [
                E("field", name=value[0], sum="Total", column_invisible="context.get('global_search_no_value')"),
                E("field", name=value[1], column_invisible="1"),
            ]
        if not base:
            root = E("list", default_order="%s, id" % order, limit=str(LIST_LIMIT), create="0")
            Model = self.env[model_name]
            for name in (order, "name", "payment_ref", "partner_id"):
                if name in Model._fields:
                    root.append(E("field", name=name))
            root.extend(columns)
            return etree.tostring(root, encoding="unicode")
        root = E("data")
        change = etree.SubElement(root, "xpath", expr="/list", position="attributes")
        for name, text in (("default_order", "%s, id" % order), ("limit", str(LIST_LIMIT))):
            etree.SubElement(change, "attribute", name=name).text = text
        standard = etree.fromstring(base.get_combined_arch())
        if standard.get("default_group_by"):
            # Groups would hide which one is the oldest.
            etree.SubElement(change, "attribute", name="default_group_by")
        existing = {node.get("name"): node for node in reversed(standard.findall("field"))}
        if show_date and order not in existing:
            etree.SubElement(root, "xpath", expr="/list", position="inside").append(E("field", name=order))
        elif show_date and existing[order].get("optional") == "hide":
            change = etree.SubElement(root, "xpath", expr="/list/field[@name='%s']" % order, position="attributes")
            etree.SubElement(change, "attribute", name="optional").text = "show"
        for index, column in enumerate(columns):
            if column.get("name") not in existing:
                etree.SubElement(root, "xpath", expr="/list", position="inside").append(column)
            elif not index:
                change = etree.SubElement(
                    root, "xpath", expr="/list/field[@name='%s']" % column.get("name"), position="attributes")
                for name, text in (("optional", None), ("sum", "Total"),
                                   ("column_invisible", column.get("column_invisible"))):
                    etree.SubElement(change, "attribute", name=name).text = text
        if model_name == "mail.activity":
            # A click opens the document, not the activity.
            change = etree.SubElement(root, "xpath", expr="/list", position="attributes")
            etree.SubElement(change, "attribute", name="action").text = "action_open_document"
            etree.SubElement(change, "attribute", name="type").text = "object"
        return etree.tostring(root, encoding="unicode")

    def _resolve(self):
        """(model, domain) of the records, or None when the rule does not apply."""
        self.ensure_one()
        if self.check:
            found = self.env["global.search.attention.check"]._run(self.check)
            if found and self._date_name():
                # One date in place of the deadline or the planned end.
                return found[0], self._company_domain() + [("state", "not in", ["done", "cancel"])] + self._overdue_domain()
            return found
        return self.provider_id.model_name, self._build_domain()

    def _build_domain(self):
        self.ensure_one()
        if self.check:
            found = self._resolve()
            if not found or found[0] != self.provider_id.model_name:
                return [(0, "=", 1)]
            return found[1]
        clauses = [condition._to_domain_leaf() for condition in self.condition_ids.sorted("sequence")]
        clauses = [clause for clause in clauses if clause]
        if self.condition_mode == "any" and len(clauses) > 1:
            domain = ["|"] * (len(clauses) - 1) + clauses
        else:
            domain = clauses
        return self._company_domain() + domain + self._overdue_domain()

    def _company_domain(self):
        model_name = self.provider_id.model_name
        if model_name in self.env and "company_id" in self.env[model_name]._fields:
            allowed = self.env.context.get("allowed_company_ids") or [self.env.company.id]
            field_def = self.env[model_name]._fields["company_id"]
            if getattr(field_def, "required", False):
                return [("company_id", "in", allowed)]
            return ["|", ("company_id", "=", False), ("company_id", "in", allowed)]
        return []


class GlobalSearchRuleCondition(models.Model):
    _name = "global.search.rule.condition"
    _description = "Global Search Rule Condition"
    _order = "sequence, id"

    rule_id = fields.Many2one("global.search.rule.config", required=True, ondelete="cascade", index=True)
    provider_model_id = fields.Many2one(
        "ir.model", related="rule_id.provider_id.model_id", readonly=True,
    )
    sequence = fields.Integer(default=10)
    field_id = fields.Many2one("ir.model.fields", required=True, ondelete="cascade")
    operator = fields.Selection(
        [(operator, operator) for operator in sorted(SAFE_OPERATORS)], required=True, default="=",
    )
    value_source = fields.Selection(
        [
            ("literal", "Fixed Value"),
            ("now", "Now"),
            ("today", "Today"),
            ("today_offset", "Today Plus or Minus Days"),
            ("current_user", "The User Who Searches"),
            ("current_company", "Their Company"),
            ("allowed_companies", "Their Allowed Companies"),
            ("false", "Empty"),
        ],
        default="literal",
        required=True,
    )
    literal_value = fields.Char(
        help="For 'in' operators, enter a JSON array such as [\"draft\", \"sent\"].",
    )
    day_offset = fields.Integer(default=0)

    @api.constrains("field_id", "rule_id", "operator", "value_source", "literal_value")
    def _validate_condition(self):
        for rec in self:
            if rec.field_id.model != rec.rule_id.provider_id.model_name:
                raise ValidationError(_("Rule condition fields must belong to the provider model."))
            if rec.operator not in SAFE_OPERATORS:
                raise ValidationError(_("This domain operator is not allowed."))
            if rec.value_source == "now" and rec.field_id.sudo().ttype != "datetime":
                raise ValidationError(_("Now can only be compared with a date and time."))
            if rec.value_source == "literal" and rec.operator in {"in", "not in"}:
                try:
                    value = json.loads(rec.literal_value or "")
                except (TypeError, ValueError):
                    raise ValidationError(_("Values for 'in' operators must be a valid JSON array."))
                if not isinstance(value, list) or len(value) > 100:
                    raise ValidationError(_("Values for 'in' operators must be a JSON array of at most 100 items."))
            elif rec.value_source == "literal":
                try:
                    rec._literal()
                except (TypeError, ValueError, json.JSONDecodeError):
                    raise ValidationError(_("The literal value does not match the selected field type."))

    def _literal(self):
        self.ensure_one()
        raw = self.literal_value or ""
        if self.operator in {"in", "not in"}:
            return json.loads(raw)
        field_type = self.field_id.sudo().ttype
        if field_type == "boolean":
            return raw.strip().lower() in {"1", "true", "yes", "on"}
        if field_type == "integer":
            return int(raw)
        if field_type in {"float", "monetary"}:
            return float(raw)
        return raw

    def _to_domain_leaf(self):
        self.ensure_one()
        if self.value_source == "now":
            value = fields.Datetime.to_string(fields.Datetime.now())
        elif self.value_source == "today":
            value = fields.Date.to_string(fields.Date.context_today(self))
        elif self.value_source == "today_offset":
            value = fields.Date.to_string(
                fields.Date.context_today(self) + timedelta(days=self.day_offset))
        elif self.value_source == "current_user":
            value = self.env.user.id
        elif self.value_source == "current_company":
            value = self.env.company.id
        elif self.value_source == "allowed_companies":
            value = self.env.context.get("allowed_company_ids") or [self.env.company.id]
        elif self.value_source == "false":
            value = False
        else:
            value = self._literal()
        # Only administrators may read ir.model.fields. The name of the field is not
        # a secret; the records are searched with the user's own rights.
        return (self.field_id.sudo().name, self.operator, value)


class GlobalSearchRuleService(models.AbstractModel):
    _name = "global.search.rule.service"
    _description = "Global Search Safe Rule Execution Service"

    @api.model
    def _match_intent(self, query):
        rules = self.env["global.search.rule.config"].search([
            ("active", "=", True),
            ("kind", "=", "intent"),
        ], order="sequence, id")
        found = [(rule, match) for rule in rules if (match := rule._match(query))]
        # "Purchase orders to invoice" is more exact than "orders to invoice". With
        # equal phrases the order of the list decides.
        for rule, (_length, residual) in sorted(found, key=lambda item: -item[1][0]):
            if not rule.provider_id._is_enabled_for_company(self.env.company):
                continue
            model_name = rule.provider_id.model_name
            if model_name not in self.env or not rule._may_read_basis():
                continue
            return {
                "intent": rule.key,
                "title": rule.name,
                "target_model": model_name,
                "model_label": rule.provider_id.name,
                "domain": rule._build_domain(),
                "rule_id": rule.id,
                "icon": rule._icons(model_name)[1],
                "severity": rule.severity,
                "residual": self.env["global.query.interpreter"].residual_text(residual, ""),
            }
        return None

    @api.model
    def _attention_alerts(self, scope=None, period=None):
        """The tiles of the start screen for "mine", "team" or "all"; without a scope,
        for what this user chose last. A period limits them to the work of these days."""
        alerts = []
        rules = self.env["global.search.rule.config"].search([
            ("active", "=", True),
            ("kind", "=", "attention"),
        ], order="sequence, id")
        scopes = self.env["global.search.work.scope"]
        scope = scope or scopes._current()
        manager = self.env["global.search.manager"]
        deadline = time.monotonic() + ATTENTION_BUDGET
        is_accountant = self.env["global.search.attention.check"]._is_accountant()
        for rule in rules:
            provider = rule.provider_id
            if not provider._is_enabled_for_company(self.env.company):
                continue
            if rule.section == "closing" and not is_accountant:
                continue
            if time.monotonic() >= deadline:
                _logger.warning("Global Search attention rules stopped at rule=%s: out of time", rule.key)
                break
            try:
                with manager._bounded_query(deadline):
                    alert = self._tile(rule, scope, deadline, period)
            except Exception as exc:  # noqa: BLE001 one rule must not take the others with it
                _logger.warning(
                    "Global Search attention rule failed rule=%s category=%s",
                    rule.key, type(exc).__name__,
                )
                continue
            if alert:
                alerts.append(alert)
        return alerts

    @api.model
    def _tile(self, rule, scope, deadline, period=None):
        """One tile, or None when there is nothing to show."""
        scopes = self.env["global.search.work.scope"]
        manager = self.env["global.search.manager"]
        found = rule._resolve() if rule._may_read_basis() else None
        if not found:
            return None
        model_name, everything = found
        if model_name not in self.env or not manager._model_has_access(model_name, "read"):
            return None
        if period:
            everything = everything + scopes._within(model_name, everything, period, rule._date_name())

        def count_of(domain):
            if rule.check in ("open_months", "open_years"):
                return self.env["global.search.attention.check"]._count_periods(rule.check, domain)
            return scopes._count(model_name, domain, COUNT_LIMIT)

        nobody = None
        is_approval = rule.section == "approvals" and model_name in APPROVER_GROUPS
        if is_approval:
            domain = scopes._narrow_approvals(model_name, everything, scope)
        else:
            narrowed = None if rule.section == "closing" else scopes._narrow(
                model_name, everything, scope, rule._owner_name())
            # Work without an individual owner is the same for everyone.
            domain, nobody = narrowed or (everything, None)
            if not narrowed:
                scope = "all"
        count = count_of(domain)
        if is_approval and (scope == "all" or not count) and not scopes._is_approver(model_name):
            # Requests of their own are no work for people who approve nothing.
            return None
        total = count if scope == "all" or count else count_of(everything)
        if not total:
            return None

        picture, symbol = rule._icons(model_name)
        tile = {
            "id": "configured_rule_%s" % rule.id,
            "title": rule.name,
            "type_label": rule.provider_id.name,
            "module_icon": picture,
            "section": rule.section,
            "severity": rule.severity,
            "icon": symbol,
            "model": model_name,
            "scope": scope,
            "value": None, "value_label": "", "oldest_days": None, "age_label": "",
        }
        order, value = 0, None
        if count:
            day, order = scopes._oldest(model_name, domain, rule._date_name())
            if day:
                tile.update(
                    oldest_days=max(0, (fields.Date.context_today(self) - day).days),
                    age_label=scopes._age_label(day))
            if rule.check in ("open_months", "open_years"):
                # The tile counts periods, its list the entries in them.
                entries = self.env[model_name].search_count(domain, limit=COUNT_LIMIT)
                tile["value_label"] = _("1 entry") if entries == 1 else (
                    _("%s+ entries", COUNT_LIMIT - 1) if entries >= COUNT_LIMIT else _("%s entries", entries))
            else:
                count, value = self._measure(rule, model_name, domain, count, deadline)
        has_more = False
        if count is None:
            count, has_more = COUNT_LIMIT - 1, True
        if value is not None:
            tile.update(value=value, value_label=scopes._value_label(value))
        try:
            label = (rule.label_template or "%(count)s records need attention") % {"count": count}
        except (KeyError, TypeError, ValueError):
            label = _("%(count)s records need attention", count=count)
        tile.update(
            count=count, has_more=has_more, label=label, is_empty=not count,
            all_count=None if count else min(total, COUNT_LIMIT - 1), all_has_more=not count and total >= COUNT_LIMIT,
            # An empty tile leads to the work of everyone.
            action=self._attention_action(
                rule, model_name, domain if count else everything, order, bool(count) and value is None),
        )
        ownerless = scopes._count(model_name, nobody, COUNT_LIMIT) if nobody else 0
        tile["unassigned"] = {
            "count": min(ownerless, COUNT_LIMIT - 1), "has_more": ownerless >= COUNT_LIMIT,
            "action": self._attention_action(rule, model_name, nobody, order, False),
        } if ownerless else None
        return tile

    @api.model
    def _measure(self, rule, model_name, domain, count, deadline):
        """(exact number, value). The number is None when counting all of a very
        large table takes too long; the tile then says "999+"."""
        limit = min(deadline, time.monotonic() + VALUE_BUDGET)
        try:
            with self.env["global.search.manager"]._bounded_query(limit):
                if count >= COUNT_LIMIT:
                    count = self.env[model_name].search_count(domain)
                return count, self.env["global.search.work.scope"]._value(model_name, domain, count, rule.check)
        except (psycopg2.Error, AccessError) as exc:
            _logger.warning("Global Search tile value skipped rule=%s category=%s", rule.key, type(exc).__name__)
            return (None if count >= COUNT_LIMIT else count), None

    @api.model
    def _attention_action(self, rule, model_name, domain, order=0, without_value=False):
        if rule.check in ("open_months", "open_years") and self.env.user.has_group("account.group_account_manager"):
            # Odoo Enterprise has a screen for lock dates; elsewhere the entries
            # of the open period are shown.
            wizard = self.env["ir.actions.act_window"].sudo().search(
                [("res_model", "=", "account.change.lock.date")], limit=1)
            if wizard and "account.change.lock.date" in self.env:
                return self.env["ir.actions.actions"]._for_xml_id(wizard.xml_id) if wizard.xml_id else {
                    "type": "ir.actions.act_window", "name": wizard.name, "res_model": wizard.res_model,
                    "views": [[False, "form"]], "target": "new",
                }
        context = {"global_search_no_value": True} if without_value else {}
        if model_name == "account.move":
            # As in Odoo's own lists: they show the customer or vendor only with this.
            kinds = str([item for item in domain if isinstance(item, (list, tuple)) and item[0] == "move_type"])
            kind = next((kind for kind in ("out_invoice", "in_invoice") if kind in kinds), None)
            if kind:
                context["default_move_type"] = kind
        if model_name == "mail.activity":
            # As in Odoo's own list: pages stay right when rows are left out for access.
            context["force_search_count"] = 1
        return {
            "type": "ir.actions.act_window",
            "name": rule.name,
            "res_model": model_name,
            # The list of the tile: oldest first, with the amount that adds up to it.
            "views": [[rule._tile_view(order).id, "list"], [False, "form"]],
            "domain": domain,
            "context": context,
            "target": "current",
        }
