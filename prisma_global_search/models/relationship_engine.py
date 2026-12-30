
from odoo import _, api, models
from odoo.exceptions import AccessError
from odoo.tools import format_date

from . import presentation

# One document flow is a picture, not a report.
MAX_NODES = 100
MAX_RECORDS = 10

DATE_FIELDS = {
    "sale.order": ("date_order", "create_date"),
    "purchase.order": ("date_order", "create_date"),
    "account.move": ("invoice_date", "date", "create_date"),
    "stock.picking": ("date_done", "scheduled_date", "date", "create_date"),
    "account.payment": ("date", "create_date"),
}
OTHER_DATE_FIELDS = ("date", "date_order", "invoice_date", "date_done", "scheduled_date", "create_date")

# (column of the flow, order within the graph)
STAGES = {
    "sale.order": ("order", 20),
    "purchase.order": ("order", 20),
    "stock.picking": ("fulfillment", 30),
    "mrp.production": ("fulfillment", 30),
    "account.move": ("billing", 40),
    "account.payment": ("payment", 50),
}

# (target model, path, is the target a later document, order)
BUILTIN_RULES = {
    "sale.order": [
        ("stock.picking", "picking_ids", True, 30),
        ("account.move", "invoice_ids", True, 40),
    ],
    "purchase.order": [
        ("stock.picking", "picking_ids", True, 30),
        ("account.move", "invoice_ids", True, 40),
    ],
    "stock.picking": [
        ("sale.order", "sale_id", False, 20),
        ("purchase.order", "purchase_id", False, 20),
    ],
    "account.move": [
        ("sale.order", "invoice_line_ids.sale_line_ids.order_id", False, 20),
        ("purchase.order", "invoice_line_ids.purchase_line_id.order_id", False, 20),
        ("account.payment", "_get_reconciled_payments", True, 50),
    ],
    "account.payment": [
        ("account.move", "reconciled_invoice_ids", False, 40),
        ("account.move", "reconciled_bill_ids", False, 40),
    ],
    "mrp.production": [
        ("stock.picking", "picking_ids", True, 30),
    ],
}


class GlobalRelationshipEngine(models.AbstractModel):
    """Finds the documents that belong together, such as an order with its
    deliveries, invoices and payments, with the access rights of the user.

    Other modules add rules by giving any model a method
    ``_get_custom_relationship_rules`` that returns {model: [rule, ...]}."""
    _name = "global.relationship.engine"
    _description = "Global Search Relationship Engine"

    # -- Rules --------------------------------------------------------------------

    @api.model
    def _configured_rules(self):
        """The relations that an administrator set on the search providers."""
        rules = {}
        relations = self.env["global.search.relation.config"].search(
            [("active", "=", True)], order="provider_id, sequence, id")
        for relation in relations:
            source_model = relation.provider_id.model_name
            if source_model not in self.env or not relation.provider_id._is_enabled_for_company(self.env.company):
                continue
            if relation.direction == "reverse":
                target_model = relation.reverse_model_id.model
                path = "__reverse__:%s:%s" % (target_model, relation.reverse_field_id.name)
            else:
                path = relation.field_path
                target_model = source_model
                for part in path.split("."):
                    field = self.env[target_model]._fields.get(part) if target_model in self.env else None
                    target_model = field.comodel_name if field is not None else None
            if not target_model:
                continue
            rules.setdefault(source_model, []).append({
                "target_model": target_model,
                "path": path,
                "relation_type": "successor",
                "authority": "configured",
                "stage_order": relation.sequence,
                "max_records": relation.max_records,
            })
        return rules

    @api.model
    def _get_relationship_rules(self):
        rules = {
            source: [{
                "target_model": target, "path": path, "authority": "direct", "stage_order": order,
                "relation_type": "successor" if is_later else "predecessor",
            } for target, path, is_later, order in rows]
            for source, rows in BUILTIN_RULES.items()
        }
        # Configuration replaces the built-in rules per model, not globally.
        # Otherwise configuring Sales would erase the invoice and payment links.
        rules.update(self._configured_rules())
        for model_name, model_class in self.env.registry.items():
            if hasattr(model_class, "_get_custom_relationship_rules"):
                for source, custom in self.env[model_name]._get_custom_relationship_rules().items():
                    rules.setdefault(source, []).extend(custom)
        return rules

    # -- Reading --------------------------------------------------------------------

    @api.model
    def _resolve_path(self, record, path):
        """The records at the end of a path, or an empty value."""
        if path.startswith("__reverse__:"):
            _prefix, model_name, field_name = path.split(":", 2)
            if model_name not in self.env or field_name not in self.env[model_name]._fields:
                return None
            return self.env[model_name].search([(field_name, "in", record.ids)], limit=MAX_RECORDS * 5)
        if record._name == "stock.picking" and path in ("sale_id", "purchase_id") and not (
                path in record._fields and record[path]):
            # A transfer made by hand for an order is only in its group.
            path = "group_id.%s" % path
        found = record
        for part in path.split("."):
            if part in found._fields:
                found = found[part]
            elif hasattr(found, part):
                found = getattr(found, part)()
            else:
                return None
            if not found:
                return None
        return found

    @api.model
    def _linked(self, record, rule):
        """The records of one rule that the user may read."""
        manager = self.env["global.search.manager"]
        if not manager._model_has_access(rule["target_model"]):
            return None
        limit = max(1, min(int(rule.get("max_records") or MAX_RECORDS), 50))
        try:
            found = self._resolve_path(record, rule["path"])
        except AccessError:
            # The way there leads through records of an app the user has no access to.
            return None
        if not found or found._name != rule["target_model"]:
            return None
        return manager._only_readable(found[:limit])

    @api.model
    def _linking(self, record, source_model, rule):
        """The records of another model whose rule leads to this one."""
        manager = self.env["global.search.manager"]
        Source = self.env[source_model]
        if source_model == "account.move" and record._name == "account.payment":
            return manager._only_readable(record.reconciled_invoice_ids | record.reconciled_bill_ids)
        field = Source._fields.get(rule["path"])
        if field is None or not field.relational or not (field.store or field.search):
            return None
        domain = [(rule["path"], "in", record.ids)]
        if "company_id" in Source._fields and "company_id" in record._fields and record.company_id:
            domain.append(("company_id", "=", record.company_id.id))
        return Source.search(domain, limit=MAX_RECORDS)

    # -- Presentation -----------------------------------------------------------------

    @api.model
    def _partner_of(self, record):
        if record._name == "res.partner":
            return record
        for name in ("partner_id", "commercial_partner_id", "customer_id"):
            field = record._fields.get(name)
            if field is not None and field.comodel_name == "res.partner" and record[name]:
                return record[name]
        return self.env["res.partner"]

    @api.model
    def _figure_of(self, record):
        """What matters most about a document: an amount, what is open, or how much
        was delivered."""
        def money(amount):
            return (record.currency_id or self.env.company.currency_id).format(amount)

        state = record.state if "state" in record._fields else ""
        if record._name == "stock.picking":
            demand = sum(record.move_ids.mapped("product_uom_qty"))
            done = sum(record.move_ids.mapped("quantity"))
            values = {"done": "%g" % done, "demand": "%g" % demand}
            if state == "cancel" or not (demand or done):
                return ""
            if state == "done":
                return _("%(done)s/%(demand)s Delivered", **values) if demand else _("%(done)s Delivered", **values)
            if state == "assigned" and demand:
                return _("%(done)s/%(demand)s Ready", **values)
            return _("%(demand)s Demanded", **values) if demand else ""
        if record._name == "account.move":
            if state == "posted" and record.payment_state in ("not_paid", "partial"):
                return _("%s Open", money(record.amount_residual))
            return money(record.amount_total)
        if record._name == "mrp.production":
            unit = record["product_uom_id" if "product_uom_id" in record._fields else "uom_id"]
            return "%g %s" % (record.product_qty, unit.name or "")
        for name in ("amount_total", "amount"):
            field = record._fields.get(name)
            if field is not None and field.type in ("monetary", "float") and "currency_id" in record._fields:
                return money(record[name])
        return ""

    @api.model
    def _day_of(self, record):
        for name in DATE_FIELDS.get(record._name, OTHER_DATE_FIELDS):
            if name in record._fields and record[name]:
                return record[name]
        return None

    @api.model
    def _node(self, record, order, is_current=False):
        model_name = record._name
        partner = self._partner_of(record)
        day = self._day_of(record)
        label, tone = presentation.record_status(record)
        stage, order = STAGES.get(model_name, ("order", order))
        reference = record.display_name
        if "name" in record._fields and isinstance(record["name"], str) and record["name"]:
            reference = record["name"]
        return {
            "id": "%s_%s" % (model_name.replace(".", "_"), record.id),
            "model": model_name,
            "res_id": record.id,
            "reference": reference,
            "model_label": presentation.document_type(record, record._description),
            "move_type": record.move_type if model_name == "account.move" else "",
            "stage_key": stage,
            "stage_order": order,
            "partner_id": partner.id,
            "partner_name": partner.name or "",
            "status_label": label,
            "status_tone": tone,
            "is_current": is_current,
            "module_icon": presentation.app_icon(self.env, model_name),
            "amount": self._figure_of(record),
            "date": str(day)[:10] if day else "",
            "date_short": format_date(self.env, day, date_format="MMM d") if day else "",
            "action": {
                "type": "ir.actions.act_window",
                "res_model": model_name,
                "res_id": record.id,
                "views": [[False, "form"]],
                "target": "current",
            },
        }

    @api.model
    def _stages(self, nodes):
        """The documents in columns, in the order they are made."""
        labels = {
            "order": _("Order"), "fulfillment": _("Delivery"), "billing": _("Invoicing"), "payment": _("Payment"),
        }
        return [
            {"key": key, "label": label, "nodes": found}
            for key, label in labels.items()
            if (found := [node for node in nodes if node["stage_key"] == key])
        ]

    # -- The graph ----------------------------------------------------------------------

    @api.model
    def _build_chain_graph(self, root):
        """The documents linked to a record the user may read, directly or through
        others."""
        manager = self.env["global.search.manager"]
        rules = self._get_relationship_rules()
        root_node = self._node(root, 30, is_current=True)
        nodes = {(root._name, root.id): root_node}
        edges = {}
        queue = [root]

        def add(record, order):
            key = (record._name, record.id)
            if key not in nodes:
                if len(nodes) >= MAX_NODES:
                    return None
                nodes[key] = self._node(record, order)
                queue.append(record)
            return nodes[key]["id"]

        def connect(record, others, rule, is_later):
            own = nodes[record._name, record.id]["id"]
            for other in others or ():
                node_id = add(other, rule.get("stage_order", 30))
                if node_id and node_id != own:
                    edge = (own, node_id) if is_later else (node_id, own)
                    edges.setdefault(edge, rule.get("authority", "direct"))

        while queue:
            record = queue.pop(0)
            for rule in rules.get(record._name, ()):
                connect(record, self._linked(record, rule), rule, rule.get("relation_type") == "successor")
            for source_model, source_rules in rules.items():
                if not manager._model_has_access(source_model):
                    continue
                for rule in source_rules:
                    if rule["target_model"] == record._name:
                        connect(
                            record, self._linking(record, source_model, rule), rule,
                            rule.get("relation_type") != "successor")

        ordered = sorted(nodes.values(), key=lambda node: (node["stage_order"], node["model"], node["res_id"]))
        return {
            "success": True,
            "root_id": root_node["id"],
            "root_model": root._name,
            "nodes": ordered,
            "edges": [
                {"source": source, "target": target, "authority": authority}
                for (source, target), authority in edges.items()],
            "stages": self._stages(ordered),
        }
