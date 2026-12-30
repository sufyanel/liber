"""Whose work a tile of the start screen is about, what it is worth and how old it is.

Everything is searched with the user's own rights. A scope only narrows what they
may open anyway."""
from odoo import _, api, fields, models
from odoo.tools import formatLang

from .compat import filtered_access
from .configured_provider import _any_of, _as_single
from .open_amount import OPEN_AMOUNT, OPEN_CURRENCY

SCOPES = ("mine", "team", "all")
# Values that Odoo cannot add up in the database are read for this many records.
VALUE_LIMIT = 1000
# Odoo totals the rows on screen, so a tile opens this many at once.
LIST_LIMIT = 500

# How a list adds up: (amount, currency).
VALUE_FIELDS = {
    "sale.order": ("amount_total", "currency_id"),
    "purchase.order": ("amount_total", "currency_id"),
    "hr.expense": ("total_amount", "company_currency_id"),
}
# Closing a period is about the number of entries, not their amounts, and in open
# journal items debit and credit cancel out.
WITHOUT_VALUE = {
    "unreconciled_items", "draft_entries", "entries_to_review", "open_months", "open_years", "closing_tasks",
}

# Dates that say how old an item is; the oldest comes first in the list.
AGE_FIELDS = {
    "account.move": ("date",),
    "account.move.line": ("date",),
    "account.payment": ("date",),
    "account.bank.statement.line": ("date",),
    "account.return": ("date_deadline",),
    "sale.order": ("date_order",),
    "purchase.order": ("create_date",),
    "stock.picking": ("scheduled_date",),
    # Late against the deadline, or against the planned end.
    "mrp.production": ("date_deadline", "date_finished"),
    "hr.expense": ("date",),
    "hr.leave": ("create_date",),
    "approval.request": ("date_confirmed", "create_date"),
    "project.task": ("date_deadline",),
    "helpdesk.ticket": ("sla_deadline",),
    "maintenance.request": ("schedule_date",),
    "mail.activity": ("date_deadline",),
}

# Who may approve: the group whose members are shown the tile even when it is empty.
APPROVER_GROUPS = {
    "purchase.order": "purchase.group_purchase_manager",
    "hr.expense": "hr_expense.group_hr_expense_team_approver",
    "hr.leave": "hr_holidays.group_hr_holidays_responsible",
    "approval.request": None,
}


class GlobalSearchWorkScope(models.AbstractModel):
    _name = "global.search.work.scope"
    _description = "Global Search Work Scope"

    # -- The choice of the user -------------------------------------------------

    @api.model
    def _current(self):
        preference = self.env["global.search.preference"].sudo().search([("user_id", "=", self.env.uid)])
        return preference.scope or "mine"

    @api.model
    def _remember(self, scope):
        if scope not in SCOPES:
            raise ValueError(_("Unknown scope: %s", scope))
        Preference = self.env["global.search.preference"].sudo()
        preference = Preference.search([("user_id", "=", self.env.uid)])
        if preference:
            preference.scope = scope
        else:
            Preference.create({"user_id": self.env.uid, "scope": scope})
        return scope

    # -- People -----------------------------------------------------------------

    @api.model
    def _reports(self):
        """Users who report to this user, directly or through others."""
        if "hr.employee" not in self.env:
            return self.env["res.users"]
        # Only who reports to whom is read here; salespeople may not open employees.
        Employee = self.env["hr.employee"].sudo().with_context(
            allowed_company_ids=self.env.user.sudo().company_ids.ids)
        own = Employee.search([("user_id", "=", self.env.uid)])
        if not own:
            return self.env["res.users"]
        return Employee.search([("id", "child_of", own.ids), ("id", "not in", own.ids)]).user_id - self.env.user

    @api.model
    def _sales_teams(self):
        if "crm.team" not in self.env:
            return []
        return self.env["crm.team"].sudo().search([
            "|", ("user_id", "=", self.env.uid), ("crm_team_member_ids.user_id", "=", self.env.uid)]).ids

    # -- Owners -----------------------------------------------------------------

    @api.model
    def _owner_paths(self, model_name):
        """Where the person responsible is found, best place first. Each is a function
        from (operator, value) to a domain."""
        Model = self.env[model_name]
        can_read = self.env["global.search.manager"]._model_has_access

        def leaf(path):
            return lambda operator, value: [(path, operator, value)]

        paths = []
        if model_name == "account.move":
            paths.append(leaf("invoice_user_id"))
            Line = self.env["account.move.line"]
            if "purchase_line_id" in Line._fields and can_read("purchase.order.line") and can_read("purchase.order"):
                # Odoo leaves the buyer of a bill empty; its purchase order has one.
                paths.append(lambda operator, value: [
                    ("invoice_line_ids", "any", [("purchase_line_id.order_id.user_id", operator, value)])])
            return paths
        if model_name == "stock.picking" and "purchase_id" in Model._fields and can_read("purchase.order"):
            # "any", because Odoo 17 finds too little when it negates a path of fields.
            paths.append(lambda operator, value: [
                ("move_ids", "any", [("purchase_line_id.order_id.user_id", operator, value)])])
        # One person responsible, or several as on tasks.
        for name in ("user_id", "user_ids"):
            field = Model._fields.get(name)
            if field and field.comodel_name == "res.users" and (field.store or field.search):
                paths.append(leaf(name))
                break
        return paths

    @api.model
    def _without_owner(self, paths):
        return [item for path in paths for item in ["!", *path("!=", False)]]

    @api.model
    def _owned_by(self, paths, user_ids):
        """The first place that names someone decides."""
        clauses = []
        for index, path in enumerate(paths):
            clauses.append(path("in", list(user_ids)) + self._without_owner(paths[:index]))
        return self._joined(clauses)

    @staticmethod
    def _joined(clauses):
        return _any_of([_as_single(clause) for clause in clauses])

    @api.model
    def _narrow(self, model_name, domain, scope, owner=None):
        """(domain of the scope, domain of the work without an owner), or None when
        the records have no owner and everyone sees the same. ``owner`` is the field
        chosen on the rule."""
        paths = [lambda operator, value: [(owner, operator, value)]] if owner else self._owner_paths(model_name)
        if not paths:
            return None
        if scope == "all":
            return domain, None
        nobody = self._without_owner(paths)
        if scope == "mine":
            return domain + self._owned_by(paths, [self.env.uid]), domain + nobody
        by_people = self._owned_by(paths, self._reports().ids)
        by_sales_team = model_name in ("sale.order", "account.move") and owner in (None, "user_id", "invoice_user_id")
        if "team_id" not in self.env[model_name]._fields or not by_sales_team:
            return domain + by_people, domain + nobody
        by_team = [("team_id", "in", self._sales_teams())]
        if model_name == "account.move":
            sales = ("move_type", "in", ["out_invoice", "out_refund", "out_receipt"])
            by_team = self._joined([[sales, *by_team], ["!", sales, *by_people]])
        # A record of the team without a salesperson is in the team's number already.
        return domain + _as_single(by_team), domain + nobody + ["!", *_as_single(by_team)]

    # -- Approvals --------------------------------------------------------------

    @api.model
    def _approvable(self, records, user):
        """The records this person can approve, as Odoo itself decides it."""
        companies = [cid for cid in (
            self.env.context.get("allowed_company_ids") or self.env.company.ids) if cid in user.sudo().company_ids.ids]
        if not companies or not records:
            return records.browse()
        theirs = records.with_user(user).with_context(allowed_company_ids=companies)
        theirs = filtered_access(theirs, "read")
        if records._name == "purchase.order":
            theirs = filtered_access(theirs, "write").filtered(lambda order: order._approval_allowed())
        elif records._name == "hr.expense":
            theirs = theirs.filtered(lambda expense: expense.can_approve)
        elif records._name == "hr.leave":
            theirs = theirs.filtered(lambda leave: leave.can_approve or leave.can_validate)
        return records.browse(theirs.ids)

    @api.model
    def _narrow_approvals(self, model_name, domain, scope):
        if scope == "all":
            return domain
        people = self.env.user if scope == "mine" else self._reports()
        if model_name == "approval.request":
            return domain + [("approver_ids", "any", [("user_id", "in", people.ids), ("status", "=", "pending")])]
        if scope == "team":
            group = APPROVER_GROUPS[model_name]
            people = people.filtered(lambda user: user.has_group(group))
        records = self.env[model_name].search(
            domain, order="%s, id" % self._age_fields(model_name, domain)[0], limit=VALUE_LIMIT)
        found = records.browse()
        for person in people:
            found |= self._approvable(records - found, person)
        return [("id", "in", found.ids)]

    @api.model
    def _is_approver(self, model_name):
        """Whether approving is part of this user's job, or of their team's."""
        group = APPROVER_GROUPS.get(model_name)
        if model_name == "approval.request":
            return bool(self.env["approval.request"].search_count(
                [("approver_ids.user_id", "=", self.env.uid)], limit=1))
        return bool(group) and self.env.user.has_group(group)

    # -- Value and age ----------------------------------------------------------

    @api.model
    def _count(self, model_name, domain, limit):
        """Number of records up to the limit. Odoo limits activities before it leaves
        out those the user may not see, which can make the number too low."""
        Model = self.env[model_name]
        found = Model.search_count(domain, limit=limit)
        if model_name == "mail.activity" and found < limit <= Model.sudo().search_count(domain, limit=limit):
            found = min(limit, Model.search_count(domain))
        return found

    @api.model
    def _value_field(self, model_name, check=None):
        """(amount, currency) shown and added up in the list, or None."""
        if check in WITHOUT_VALUE:
            return None
        Model = self.env[model_name]
        found = (OPEN_AMOUNT, OPEN_CURRENCY) if OPEN_AMOUNT in Model._fields else VALUE_FIELDS.get(model_name)
        return found if found and all(name in Model._fields for name in found) else None

    @api.model
    def _age_fields(self, model_name, domain=(), date=None):
        if date:
            return (date,)
        names = AGE_FIELDS.get(model_name, ())
        if model_name == "account.move":
            used = {item[0] for item in domain if isinstance(item, (list, tuple))}
            names = ("invoice_date_due",) if "invoice_date_due" in used else names
        Model = self.env[model_name]
        names = tuple(name for name in names if name in Model._fields)
        return names if model_name == "mrp.production" else (names[:1] or ("create_date",))

    @api.model
    def _within(self, model_name, domain, period, date=None):
        """Limits work to a period by the date that also says how old it is."""
        days = self.env["global.search.period"]._day_domain
        return _any_of([days(model_name, name, *period) for name in self._age_fields(model_name, domain, date)])

    @api.model
    def _oldest(self, model_name, domain, date=None):
        """(day of the oldest item, index of the date it was found by)."""
        found = []
        for index, name in enumerate(self._age_fields(model_name, domain, date)):
            dated, order = domain + [(name, "!=", False)], "%s, id" % name
            record = self.env[model_name].search(dated, order=order, limit=1)
            if not record and model_name == "mail.activity":
                # The first one may be hidden from this user; see count().
                record = self.env[model_name].search(dated, order=order)[:1]
            value = record[name]
            if value:
                if self.env[model_name]._fields[name].type == "datetime":
                    value = fields.Datetime.context_timestamp(self, value).date()
                found.append((value, index))
        return min(found, default=(None, 0))

    @api.model
    def _value(self, model_name, domain, count, check=None):
        """Total in the currency of the current company, or None when there is none
        or this user may not see it."""
        found = self._value_field(model_name, check)
        Model = self.env[model_name]
        if not found or not Model.fields_get([found[0]], ["type"]):
            return None
        amount, currency = found
        company, today = self.env.company, fields.Date.context_today(self)
        if model_name == "account.move":
            # Adds up in the database what the field shows for each document.
            total = 0.0
            incoming = [("move_type", "in", ["in_invoice", "in_refund", "in_receipt"])]
            for sign, part in ((-1, incoming), (1, ["!", *incoming])):
                for owner, residual in Model._read_group(
                        domain + part, ["company_id"], ["amount_residual_signed:sum"]):
                    total += sign * owner.sudo().currency_id._convert(
                        residual or 0.0, company.currency_id, company, today)
            return total
        if amount == OPEN_AMOUNT:
            if count > VALUE_LIMIT:
                return None
            values = self.env["global.search.open.amount"]._amounts(Model.search(domain))
            return None if None in values.values() else sum(values.values())
        if currency == "company_currency_id":
            groups = [(owner.sudo().currency_id, total) for owner, total in Model._read_group(
                domain, ["company_id"], ["%s:sum" % amount])]
        else:
            groups = Model._read_group(domain, [currency], ["%s:sum" % amount])
        return sum(
            source._convert(total or 0.0, company.currency_id, company, today) if source else total or 0.0
            for source, total in groups)

    # -- Wording ----------------------------------------------------------------

    @api.model
    def _value_label(self, value):
        currency = self.env.company.currency_id
        return "%s %s" % (currency.name, formatLang(self.env, currency.round(value), digits=0))

    @api.model
    def _age_label(self, day):
        days = (fields.Date.context_today(self) - day).days
        if days < 1:
            return _("oldest today")
        return _("oldest 1 day") if days == 1 else _("oldest %s days", days)
