import logging
import re

from odoo import Command, api, models
from odoo.http import request

from .presentation import guess_app_icon, guess_menu_icon, is_generic_icon
from .question_presets import QUESTIONS, condition_values
from .search_indexes import index_changes, queue_changes

_logger = logging.getLogger(__name__)


# These are install-aware starter presets, not runtime search logic. Administrators
# can change every value. Later releases only update untouched presets.
PRESETS = {
    "contacts": {
        "model": "res.partner", "name": "Contacts", "sequence": 10,
        "prefixes": "contact, contacts, customer, cust, partner, vendor, vend",
        "family": "customer", "icon": "fa-address-book",
        "module_icon": "/contacts/static/description/icon.png", "quick_create": True,
        "attachment_search": True,
        "fields": [
            ("ref", 10, True, "exact_prefix_contains", 130, "reference"),
            ("name", 20, True, "exact_prefix_contains", 110, "title"),
            ("email", 30, True, "exact_prefix_contains", 70, "subtitle"),
            ("phone", 40, True, "contains", 60, "none"),
            ("vat", 60, True, "exact_prefix_contains", 90, "none"),
            ("user_id", 70, False, "exact", 10, "owner"),
        ],
    },
    "products": {
        "model": "product.product", "name": "Products", "sequence": 20,
        "prefixes": "product, p, item, sku", "family": "inventory", "icon": "fa-cube",
        "module_icon": "/product/static/description/icon.png", "quick_create": True,
        "attachment_search": True,
        "fields": [
            ("default_code", 10, True, "exact_prefix_contains", 140, "reference"),
            ("barcode", 20, True, "exact_prefix_contains", 130, "subtitle"),
            ("name", 30, True, "exact_prefix_contains", 90, "title"),
            ("list_price", 40, False, "exact", 10, "amount"),
            ("currency_id", 50, False, "exact", 10, "currency"),
            ("create_date", 60, False, "exact", 10, "date"),
            ("active", 70, False, "exact", 10, "state"),
            ("create_uid", 80, False, "exact", 10, "owner"),
        ],
    },
    "sales": {
        "model": "sale.order", "name": "Sales Orders and Quotations", "sequence": 30,
        "prefixes": "so, sale, sales, quotation, quote", "family": "sales",
        "icon": "fa-shopping-cart", "module_icon": "/sale_management/static/description/icon.png",
        "quick_create": True, "attachment_search": True,
        "fields": [
            ("name", 10, True, "exact_prefix_contains", 140, "reference"),
            ("client_order_ref", 20, True, "exact_prefix_contains", 110, "subtitle"),
            ("partner_id", 30, True, "exact_prefix_contains", 100, "partner"),
            ("amount_total", 40, False, "exact", 10, "amount"),
            ("currency_id", 50, False, "exact", 10, "currency"),
            ("date_order", 60, False, "exact", 10, "date"),
            ("state", 70, False, "exact", 10, "state"),
            ("user_id", 80, False, "exact", 10, "owner"),
        ],
        "relations": [("Deliveries", "picking_ids", "forward", 10), ("Invoices", "invoice_ids", "forward", 10)],
    },
    "accounting": {
        "model": "account.move", "name": "Invoices, Bills, and Journal Entries", "sequence": 40,
        "prefixes": "invoice, inv, bill, journal", "family": "invoice",
        "icon": "fa-file-text-o", "module_icon": "/account/static/description/icon.png",
        "quick_create": True, "attachment_search": True,
        "fields": [
            ("name", 10, True, "exact_prefix_contains", 140, "reference"),
            ("ref", 20, True, "exact_prefix_contains", 115, "subtitle"),
            ("payment_reference", 30, True, "exact_prefix_contains", 105, "none"),
            ("partner_id", 40, True, "exact_prefix_contains", 100, "partner"),
            ("amount_total", 50, False, "exact", 10, "amount"),
            ("currency_id", 60, False, "exact", 10, "currency"),
            ("invoice_date", 70, False, "exact", 10, "date"),
            ("state", 80, False, "exact", 10, "state"),
            ("invoice_user_id", 90, False, "exact", 10, "owner"),
        ],
    },
    "inventory": {
        "model": "stock.picking", "name": "Transfers, Deliveries, and Receipts", "sequence": 50,
        "prefixes": "transfer, delivery, receipt, picking, wh", "family": "inventory",
        "icon": "fa-truck", "module_icon": "/stock/static/description/icon.png",
        "quick_create": True, "attachment_search": True,
        "fields": [
            ("name", 10, True, "exact_prefix_contains", 140, "reference"),
            ("origin", 20, True, "exact_prefix_contains", 110, "subtitle"),
            ("partner_id", 30, True, "exact_prefix_contains", 100, "partner"),
            ("scheduled_date", 40, False, "exact", 10, "date"),
            ("state", 50, False, "exact", 10, "state"),
            ("user_id", 60, False, "exact", 10, "owner"),
        ],
    },
    "lots": {
        "model": "stock.lot", "name": "Lots and Serial Numbers", "sequence": 52,
        "prefixes": "lot, serial, sn", "family": "inventory",
        "icon": "fa-barcode", "module_icon": "/stock/static/description/icon.png",
        "quick_create": False,
        "fields": [
            # As much as before this preset: a bare number means a document first.
            ("name", 10, True, "exact_prefix_contains", 100, "reference"),
            ("ref", 20, True, "exact_prefix_contains", 90, "subtitle"),
            # Shown, not searched: a product name would bring up all its lots.
            ("product_id", 30, False, "exact", 10, "title"),
        ],
    },
    "packages": {
        "model": "stock.package", "name": "Packages", "sequence": 54,
        "prefixes": "package, pack", "family": "inventory",
        "icon": "fa-archive", "module_icon": "/stock/static/description/icon.png",
        "quick_create": False,
        "fields": [
            ("name", 10, True, "exact_prefix_contains", 100, "reference"),
            ("location_id", 20, False, "exact", 10, "title"),
        ],
    },
    "purchase": {
        "model": "purchase.order", "name": "Purchase Orders and RFQs", "sequence": 60,
        "prefixes": "po, purchase, rfq", "family": "purchase", "icon": "fa-shopping-basket",
        "module_icon": "/purchase/static/description/icon.png", "quick_create": True,
        "attachment_search": True,
        "fields": [
            ("name", 10, True, "exact_prefix_contains", 140, "reference"),
            ("partner_ref", 20, True, "exact_prefix_contains", 110, "subtitle"),
            ("partner_id", 30, True, "exact_prefix_contains", 100, "partner"),
            ("amount_total", 40, False, "exact", 10, "amount"),
            ("currency_id", 50, False, "exact", 10, "currency"),
            ("date_order", 60, False, "exact", 10, "date"),
            ("state", 70, False, "exact", 10, "state"),
            ("user_id", 80, False, "exact", 10, "owner"),
        ],
        "relations": [("Receipts", "picking_ids", "forward", 10), ("Vendor Bills", "invoice_ids", "forward", 10)],
    },
    "manufacturing": {
        "model": "mrp.production", "name": "Manufacturing Orders", "sequence": 70,
        "prefixes": "mo, manufacturing, mfg", "family": "manufacturing", "icon": "fa-cogs",
        "module_icon": "/mrp/static/description/icon.png", "quick_create": True,
        "attachment_search": True,
        "fields": [
            ("name", 10, True, "exact_prefix_contains", 140, "reference"),
            ("origin", 20, True, "exact_prefix_contains", 110, "subtitle"),
            ("product_id", 30, True, "exact_prefix_contains", 100, "title"),
            ("date_start", 40, False, "exact", 10, "date"),
            ("state", 50, False, "exact", 10, "state"),
            ("user_id", 60, False, "exact", 10, "owner"),
        ],
    },
    # Only for the tile: without fields to search, activities stay out of the results.
    "activities": {
        "model": "mail.activity", "name": "Activities", "sequence": 110,
        "prefixes": "", "family": "activities", "icon": "fa-clock-o",
        "module_icon": "/mail/static/description/icon.png", "quick_create": False,
        "fields": [],
    },
}


RULE_PRESETS = [
    {
        "key": "overdue_customer_invoices", "provider": "accounting",
        "name": "Overdue Customer Invoices", "severity": "danger", "section": "financials",
        "triggers": "overdue invoices, overdue customer invoices",
        "late": ("invoice_date_due", 1),
        "conditions": [
            ("move_type", "=", "literal", "out_invoice", 0),
            ("state", "=", "literal", "posted", 0),
            ("payment_state", "in", "literal", '["not_paid", "partial"]', 0),
        ],
    },
    {
        "key": "late_deliveries", "provider": "inventory",
        "name": "Overdue Deliveries", "severity": "danger", "section": "operations",
        "triggers": "late deliveries, overdue deliveries",
        "late": ("scheduled_date", 1),
        "conditions": [
            ("picking_type_code", "=", "literal", "outgoing", 0),
            ("state", "not in", "literal", '["done", "cancel"]', 0),
        ],
    },
    {
        "key": "expiring_quotations", "provider": "sales",
        "name": "Expiring Quotations", "severity": "warning",
        "triggers": "expiring quotations, quotations expiring soon",
        "conditions": [
            ("state", "in", "literal", '["draft", "sent"]', 0),
            ("validity_date", "<=", "today_offset", "", 3),
        ],
    },
    {
        "key": "purchase_approval", "provider": "purchase",
        "name": "Purchase Orders to Approve", "severity": "warning", "section": "approvals",
        "triggers": "purchases awaiting approval, purchase orders to approve",
        "conditions": [("state", "=", "literal", "to approve", 0)],
    },
    {
        "key": "overdue_receipts", "provider": "inventory",
        "name": "Overdue Receipts", "severity": "danger", "section": "operations",
        "triggers": "overdue receipts, late receipts",
        "late": ("scheduled_date", 1),
        "conditions": [
            ("picking_type_code", "=", "literal", "incoming", 0),
            ("state", "not in", "literal", '["done", "cancel"]', 0),
        ],
    },
    {
        "key": "overdue_manufacturing", "provider": "manufacturing",
        "name": "Overdue Manufacturing Orders", "severity": "danger", "section": "operations",
        "triggers": "overdue manufacturing orders, late manufacturing orders, overdue manufacturing, overdue mos",
        "check": "overdue_manufacturing",
        "conditions": [],
    },
    {
        "key": "overdue_vendor_bills", "provider": "accounting",
        "name": "Overdue Vendor Bills", "severity": "danger", "section": "financials",
        "triggers": "overdue vendor bills, overdue bills",
        "late": ("invoice_date_due", 1),
        "conditions": [
            ("move_type", "=", "literal", "in_invoice", 0),
            ("state", "=", "literal", "posted", 0),
            ("payment_state", "in", "literal", '["not_paid", "partial"]', 0),
        ],
    },
    {
        "key": "overdue_payments", "provider": "accounting",
        "name": "Overdue Payments", "severity": "danger", "section": "financials",
        "check": "overdue_payments",
        "conditions": [],
    },
    {
        "key": "unreconciled_bank", "provider": "accounting",
        "name": "Unreconciled Bank Transactions", "severity": "warning", "section": "closing",
        "check": "unreconciled_bank",
        "conditions": [],
    },
    {
        "key": "unreconciled_payments", "provider": "accounting",
        "name": "Unreconciled Payments", "severity": "warning", "section": "closing",
        "check": "unreconciled_payments",
        "conditions": [],
    },
    {
        "key": "unreconciled_invoices", "provider": "accounting",
        "name": "Unreconciled Invoices", "severity": "info", "section": "closing",
        "triggers": "unreconciled invoices, open invoices",
        "conditions": [
            ("move_type", "in", "literal", '["out_invoice", "out_refund"]', 0),
            ("state", "=", "literal", "posted", 0),
            ("payment_state", "in", "literal", '["not_paid", "partial"]', 0),
        ],
    },
    {
        "key": "unreconciled_bills", "provider": "accounting",
        "name": "Unreconciled Bills", "severity": "info", "section": "closing",
        "triggers": "unreconciled bills, open bills",
        "conditions": [
            ("move_type", "in", "literal", '["in_invoice", "in_refund"]', 0),
            ("state", "=", "literal", "posted", 0),
            ("payment_state", "in", "literal", '["not_paid", "partial"]', 0),
        ],
    },
    {
        "key": "unreconciled_items", "provider": "accounting",
        "name": "Unreconciled Journal Items", "severity": "info", "section": "closing",
        "check": "unreconciled_items",
        "conditions": [],
    },
    {
        "key": "draft_entries", "provider": "accounting",
        "name": "Draft Entries of Past Months", "severity": "warning", "section": "closing",
        "check": "draft_entries",
        "conditions": [],
    },
    {
        "key": "entries_to_review", "provider": "accounting",
        "name": "Entries to Review", "severity": "warning", "section": "closing",
        "check": "entries_to_review",
        "conditions": [],
    },
    {
        "key": "open_months", "provider": "accounting",
        "name": "Months Not Closed", "severity": "warning", "section": "closing",
        "check": "open_months",
        "conditions": [],
    },
    {
        "key": "open_years", "provider": "accounting",
        "name": "Fiscal Years Not Closed", "severity": "danger", "section": "closing",
        "check": "open_years",
        "conditions": [],
    },
    # Apps found by discovery: the provider is looked up by its model.
    {
        "key": "expense_approval", "provider": "auto_hr_expense", "model": "hr.expense",
        "name": "Expenses to Approve", "severity": "warning", "section": "approvals",
        "conditions": [("state", "=", "literal", "submitted", 0)],
    },
    {
        "key": "time_off_approval", "provider": "auto_hr_leave", "model": "hr.leave",
        "name": "Time Off to Approve", "severity": "warning", "section": "approvals",
        "conditions": [("state", "in", "literal", '["confirm", "validate1"]', 0)],
    },
    {
        "key": "request_approval", "provider": "auto_approval_request", "model": "approval.request",
        "name": "Requests to Approve", "severity": "warning", "section": "approvals",
        "conditions": [("request_status", "=", "literal", "pending", 0)],
    },
    {
        "key": "overdue_tasks", "provider": "auto_project_task", "model": "project.task",
        "name": "Overdue Tasks", "severity": "danger", "section": "operations",
        "triggers": "overdue tasks, late tasks",
        "late": ("date_deadline", 0), "owner": "user_ids",
        "conditions": [
            ("state", "not in", "literal", '["1_done", "1_canceled"]', 0),
        ],
    },
    {
        "key": "overdue_tickets", "provider": "auto_helpdesk_ticket", "model": "helpdesk.ticket",
        "name": "Tickets Past Their SLA", "severity": "danger", "section": "operations",
        "triggers": "overdue tickets, late tickets, tickets past sla",
        "late": ("sla_deadline", 0), "owner": "user_id",
        "conditions": [
            ("close_date", "=", "false", "", 0),
        ],
    },
    {
        "key": "overdue_maintenance", "provider": "auto_maintenance_request", "model": "maintenance.request",
        "name": "Overdue Maintenance", "severity": "danger", "section": "operations",
        "triggers": "overdue maintenance, late maintenance",
        "late": ("schedule_date", 1), "owner": "user_ids",
        "conditions": [
            ("state", "not in", "literal", '["done", "cancelled"]', 0),
        ],
    },
    {
        "key": "overdue_activities", "provider": "activities", "model": "mail.activity",
        "name": "Overdue Activities", "severity": "danger", "section": "operations",
        "late": ("date_deadline", 1), "owner": "user_id",
        "conditions": [],
    },
]


# Generic discovery covers record models exposed by business-app menus. It
# deliberately excludes configuration, reporting, internal, and child-line
# models; registering every ORM model would leak technical clutter into the
# palette and exhaust the global search deadline.
NON_RECORD_MENU_SEGMENTS = {
    "configuration", "settings", "technical", "reporting", "reports",
    "analysis", "review", "administration",
}
GENERIC_REFERENCE_FIELDS = (
    "default_code", "barcode", "code", "ref", "number", "reference",
)
GENERIC_TITLE_FIELDS = ("name", "title", "subject")
GENERIC_SECONDARY_FIELDS = ("email", "origin", "description")
GENERIC_EXCLUDED_MODELS = {
    # Repeats the order number on a record nobody opens.
    "stock.reference",
    "ir.module.module", "mail.message", "stock.picking.type",
    # Left out on purpose: ledger accounts crowd out documents.
    "account.account",
}


class GlobalSearchPresetService(models.AbstractModel):
    _name = "global.search.preset.service"
    _description = "Global Search Preset Synchronization Service"

    def _register_hook(self):
        """Backfill only after Odoo has loaded every installed app and menu."""
        result = super()._register_hook()
        try:
            with self.env.cr.savepoint():
                summary = self._sync_presets()
                if summary["created"] or summary["updated"]:
                    _logger.info("Global Search registry discovery: %s", summary)
        except Exception as exc:  # noqa: BLE001 see below
            # Discovery is retried by cron; it must never prevent an unrelated
            # Odoo app from loading its registry.
            _logger.warning(
                "Global Search registry discovery deferred category=%s",
                type(exc).__name__,
            )
        return result

    @api.model
    def _sync_presets(self, force=False, keys=None):
        Config = self.env["global.search.provider.config"].with_context(
            enterprise_search_preset_sync=True,
        )
        IrModel = self.env["ir.model"]
        IrField = self.env["ir.model.fields"]
        selected_keys = set(keys or PRESETS)
        summary = {"created": 0, "updated": 0, "skipped": 0}

        attachment_fields = IrField.search([
            ("model", "=", "ir.attachment"),
            ("name", "in", ["name", "description", "mimetype", "res_name"]),
        ])
        attachment_fields = attachment_fields.filtered(
            lambda field: (
                field.name in self.env["ir.attachment"]._fields
                and (
                    self.env["ir.attachment"]._fields[field.name].store
                    or getattr(self.env["ir.attachment"]._fields[field.name], "search", None)
                )
            ),
        )

        for key, preset in PRESETS.items():
            if key not in selected_keys or preset["model"] not in self.env:
                continue
            model_rec = IrModel.search([("model", "=", preset["model"])], limit=1)
            if not model_rec:
                continue
            config = Config.search([("preset_key", "=", key)], limit=1)
            if not config:
                config = Config.search([("model_id", "=", model_rec.id)], limit=1)
                if config and not config.preset_key:
                    summary["skipped"] += 1
                    continue
            if config and config.customized and not force:
                summary["skipped"] += 1
                continue
            if config and config.preset_version >= 1 and not force:
                summary["skipped"] += 1
                continue

            values = {
                "name": preset["name"],
                "key": key,
                "active": True,
                "sequence": preset["sequence"],
                "model_id": model_rec.id,
                "prefixes": preset["prefixes"],
                "family": preset["family"],
                "icon": preset["icon"],
                "module_icon": preset["module_icon"],
                "allow_quick_create": preset["quick_create"],
                "attachment_search": preset.get("attachment_search", False),
                "attachment_field_ids": [(6, 0, attachment_fields.ids)],
                "preset_key": key,
                "preset_version": 1,
                "customized": False,
            }
            if config:
                config.write(values)
                config.field_ids.unlink()
                config.relation_ids.unlink()
                summary["updated"] += 1
            else:
                config = Config.create(values)
                summary["created"] += 1

            available_fields = IrField.search([
                ("model_id", "=", model_rec.id),
                ("name", "in", [row[0] for row in preset["fields"]]),
            ])
            field_by_name = {field.name: field for field in available_fields}
            field_values = []
            for field_name, sequence, searchable, match_mode, weight, role in preset["fields"]:
                field_rec = field_by_name.get(field_name)
                if not field_rec:
                    continue
                field_values.append({
                    "provider_id": config.id,
                    "field_id": field_rec.id,
                    "sequence": sequence,
                    "use_in_search": searchable,
                    "match_mode": match_mode,
                    "weight": weight,
                    "display_role": role,
                })
            if field_values:
                self.env["global.search.field.config"].with_context(
                    enterprise_search_preset_sync=True,
                ).create(field_values)

            for label, path, direction, max_records in preset.get("relations", []):
                relation_model = preset["model"]
                valid_path = True
                for part in path.split("."):
                    if relation_model not in self.env or part not in self.env[relation_model]._fields:
                        valid_path = False
                        break
                    field_def = self.env[relation_model]._fields[part]
                    if field_def.type not in {"many2one", "one2many", "many2many"}:
                        valid_path = False
                        break
                    relation_model = field_def.comodel_name
                if valid_path:
                    self.env["global.search.relation.config"].with_context(
                        enterprise_search_preset_sync=True,
                    ).create({
                        "provider_id": config.id,
                        "label": label,
                        "field_path": path,
                        "direction": direction,
                        "max_records": max_records,
                    })
            config.with_context(enterprise_search_preset_sync=True).write({
                "preset_signature": config._configuration_signature(),
                "customized": False,
            })

        self._sync_menu_providers(summary, force=force, selected_keys=keys)
        self._sync_app_icons()
        self._sync_rule_presets(selected_keys)
        self._sync_question_presets()
        try:
            with self.env.cr.savepoint():
                self.env["global.search.open.amount"]._sync_fields()
        except Exception as exc:  # noqa: BLE001 amounts are an extra
            # Tiles then show the number and age only.
            _logger.warning("Global Search open amounts not added: %s", exc)
        self.env["global.search.rule.config"].with_context(active_test=False).search([])._sync_tile_views()
        return summary

    @api.model
    def _sync_app_icons(self):
        """Give providers without an icon the icon of their app. Earlier versions
        stored Odoo's placeholder cube, which looked the same for every model."""
        providers = self.env["global.search.provider.config"].with_context(
            active_test=False, enterprise_search_preset_sync=True).search([])
        for provider in providers.filtered(lambda item: is_generic_icon(item.module_icon)):
            icon = (
                guess_app_icon(self.env, provider.model_name)
                or guess_menu_icon(self.env, provider.model_name)
            )
            values = {"module_icon": icon} if (provider.module_icon or False) != icon else {}
            if provider.icon == "fa-search":
                values["icon"] = "fa-file-text-o"
            if values:
                provider.write(values)

    @api.model
    def _sync_menu_providers(self, summary, force=False, selected_keys=None):
        """Create editable defaults for installed apps' navigable record models."""
        Config = self.env["global.search.provider.config"].with_context(
            enterprise_search_preset_sync=True,
        )
        Field = self.env["global.search.field.config"].with_context(
            enterprise_search_preset_sync=True,
        )
        model_records = {
            record.model: record
            for record in self.env["ir.model"].search([("transient", "=", False)])
        }
        existing_by_model = {
            provider.model_name: provider for provider in Config.search([])
        }
        candidates = {}
        for menu in self.env["ir.ui.menu"].search([("action", "!=", False)]):
            action = menu.action
            if action._name != "ir.actions.act_window":
                continue
            model_name = action.res_model
            if (
                not model_name or model_name not in self.env
                or model_name not in model_records
                or model_name in GENERIC_EXCLUDED_MODELS
                or model_name.startswith(("ir.", "mail.", "res.config.", "global.search."))
                or model_name.endswith((".line", ".report", ".wizard"))
            ):
                continue
            Model = self.env[model_name]
            if Model._transient or not Model._auto:
                continue
            path = (menu.complete_name or "").split("/")
            if any(part.strip().lower() in NON_RECORD_MENU_SEGMENTS for part in path):
                continue
            root = path[0].strip() if path else ""
            family = re.sub(r"[^a-z0-9_]+", "_", root.lower()).strip("_") or "business_records"
            candidates.setdefault(model_name, family)

        for model_name, family in sorted(candidates.items()):
            key = "auto_" + re.sub(r"[^a-z0-9_]+", "_", model_name.lower()).strip("_")
            if selected_keys is not None and key not in selected_keys:
                continue
            current = existing_by_model.get(model_name)
            if current and (current.preset_key != key or (not force and current.preset_version)):
                continue
            model_rec = model_records[model_name]
            runtime_fields = self.env[model_name]._fields
            rec_name = getattr(self.env[model_name], "_rec_name", None)
            title_candidates = tuple(dict.fromkeys(
                ((rec_name,) if rec_name else ()) + GENERIC_TITLE_FIELDS,
            ))
            field_names = set(
                GENERIC_REFERENCE_FIELDS + title_candidates + GENERIC_SECONDARY_FIELDS,
            )
            field_records = self.env["ir.model.fields"].search([
                ("model_id", "=", model_rec.id), ("name", "in", list(field_names)),
                ("ttype", "in", ["char", "text"]),
            ])
            by_name = {
                field.name: field for field in field_records
                if field.name in runtime_fields and (
                    runtime_fields[field.name].store
                    or getattr(runtime_fields[field.name], "search", None)
                )
            }
            title = next((name for name in title_candidates if name in by_name), None)
            reference = next((name for name in GENERIC_REFERENCE_FIELDS if name in by_name), None)
            if not title and not reference:
                continue
            values = {
                "name": model_rec.name,
                "key": key,
                "active": True,
                "sequence": 100,
                "model_id": model_rec.id,
                "prefixes": model_name.replace(".", "_"),
                "family": family,
                "result_limit": 5,
                "allow_quick_create": False,
                "attachment_search": False,
                "preset_key": key,
                "preset_version": 1,
                "customized": False,
            }
            if current:
                current.write(values)
                current.field_ids.unlink()
                summary["updated"] += 1
                provider = current
            else:
                provider = Config.create(values)
                summary["created"] += 1
            lines = []
            subtitle = next((name for name in GENERIC_SECONDARY_FIELDS if name in by_name), None)
            ordered_names = list(dict.fromkeys(
                GENERIC_REFERENCE_FIELDS + title_candidates + GENERIC_SECONDARY_FIELDS,
            ))
            for index, field_name in enumerate(ordered_names, start=1):
                field_rec = by_name.get(field_name)
                if not field_rec:
                    continue
                role = (
                    "reference" if field_name == reference else
                    "title" if field_name == title else
                    "subtitle" if field_name == subtitle else
                    "none"
                )
                lines.append({
                    "provider_id": provider.id,
                    "field_id": field_rec.id,
                    "sequence": index * 10,
                    "use_in_search": True,
                    "match_mode": "exact_prefix_contains",
                    "weight": 130 if field_name == reference else 100 if field_name == title else 60,
                    "display_role": role,
                })
            Field.create(lines)
            provider.write({"preset_signature": provider._configuration_signature()})

    @api.model
    def _sync_rule_presets(self, selected_provider_keys):
        Rule = self.env["global.search.rule.config"]
        Condition = self.env["global.search.rule.condition"]
        IrField = self.env["ir.model.fields"]
        for preset in RULE_PRESETS:
            if "model" not in preset and preset["provider"] not in selected_provider_keys:
                continue
            provider = self.env["global.search.provider.config"].search([
                ("model_name", "=", preset["model"]) if "model" in preset
                else ("preset_key", "=", preset["provider"]),
            ], limit=1)
            if not provider or Rule.with_context(active_test=False).search_count([
                ("key", "=", preset["key"])]):
                continue
            date, days = preset.get("late", (None, 1))
            owner = preset.get("owner")
            needed = [condition[0] for condition in preset["conditions"]] + [name for name in (date, owner) if name]
            field_records = IrField.search([
                ("model_id", "=", provider.model_id.id), ("name", "in", needed),
            ])
            by_name = {field.name: field for field in field_records}
            if any(name not in by_name for name in needed):
                continue
            basis = {"date_field_id": by_name[date].id, "days_overdue": days} if date else {}
            rules = Rule.create({
                "name": preset["name"], "key": preset["key"], "kind": "attention",
                "provider_id": provider.id, "severity": preset["severity"],
                "section": preset.get("section", "general"), "check": preset.get("check"),
                "sequence": RULE_PRESETS.index(preset) * 10 + 10,
                "label_template": "%(count)s " + preset["name"].lower(),
                "owner_field_id": by_name[owner].id if owner else False, **basis,
            })
            if preset.get("triggers"):
                rules |= Rule.create({
                    "name": preset["name"], "key": "%s_intent" % preset["key"], "kind": "intent",
                    "provider_id": provider.id, "severity": preset["severity"],
                    "check": preset.get("check"), "trigger_phrases": preset["triggers"], **basis,
                })
            for rule in rules:
                Condition.create([{
                    "rule_id": rule.id,
                    "sequence": index * 10,
                    "field_id": by_name[field_name].id,
                    "operator": operator,
                    "value_source": source,
                    "literal_value": literal,
                    "day_offset": offset,
                } for index, (field_name, operator, source, literal, offset) in enumerate(
                    preset["conditions"], start=1,
                )])

    @api.model
    def _sync_question_presets(self):
        """Adds the questions of the installed apps that are not there yet. One that was
        changed or switched off is left alone."""
        Rule = self.env["global.search.rule.config"]
        keys = {"ask_%s" % row[0] for rows in QUESTIONS.values() for row in rows}
        known = set(Rule.with_context(active_test=False).search([("key", "in", list(keys))]).mapped("key"))
        providers = {}
        for provider in self.env["global.search.provider.config"].search([("model_name", "in", list(QUESTIONS))]):
            providers.setdefault(provider.model_name, provider)
        values, sequence = [], 100
        for model_name, rows in QUESTIONS.items():
            provider = providers.get(model_name)
            for key, name, phrases, basis, *late in rows:
                sequence += 1
                if not provider or model_name not in self.env or "ask_%s" % key in known:
                    continue
                rule = {
                    "name": name, "key": "ask_%s" % key, "kind": "intent", "provider_id": provider.id,
                    "severity": "danger" if late else "info", "trigger_phrases": phrases, "sequence": sequence,
                }
                if isinstance(basis, str):
                    values.append(dict(rule, check=basis))
                    continue
                needed = [condition[0] for condition in basis] + [item[0] for item in late]
                fields_by_name = {
                    field.name: field for field in self.env["ir.model.fields"].search([
                        ("model_id", "=", provider.model_id.id), ("name", "in", needed)])}
                if set(needed) - set(fields_by_name) or set(needed) - set(self.env[model_name]._fields):
                    continue
                if late:
                    rule.update(date_field_id=fields_by_name[late[0][0]].id, days_overdue=late[0][1])
                rule["condition_ids"] = [Command.create({
                    "sequence": index * 10, "field_id": fields_by_name[field].id, **condition_values(operator, value),
                }) for index, (field, operator, value) in enumerate(basis, start=1)]
                values.append(rule)
        return Rule.create(values)

    @api.model
    def _schedule_sync(self):
        """Run the job soon, once however much changes in this transaction."""
        cron = self.env.ref(
            "prisma_global_search.ir_cron_enterprise_search_sync_presets",
            raise_if_not_found=False)
        pending = self.env.cr.precommit.data
        if cron and not pending.get("enterprise_search_sync"):
            pending["enterprise_search_sync"] = True
            cron._trigger()

    @api.model
    def _cron_sync_presets(self):
        summary = self._sync_presets()
        # Not only when this run discovered something: loading the registry after
        # an installation usually registers the new app first.
        changes = index_changes(self.env)
        if any(changes):
            if request:
                # Started by hand: people should not wait for a build.
                self._schedule_sync()
            else:
                queue_changes(changes)
        if summary["created"] or summary["updated"]:
            _logger.info("Global Search provider preset sync: %s", summary)
        return summary
