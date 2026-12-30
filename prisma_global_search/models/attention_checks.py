"""Needs Attention items that compare more than one field with a fixed value.

Each check returns (model, domain) or None when it does not apply. Counting and
opening the list happen under the user's own access rights."""
from datetime import datetime, time, timedelta

import pytz

from odoo import api, fields, models

# People who work on the books. Salespeople also read invoices, but closing a
# month is not their task.
ACCOUNTING_GROUPS = (
    "account.group_account_invoice", "account.group_account_readonly", "account.group_account_user",
    "account.group_account_manager",
)
# Checks only shown to these people.
ACCOUNTING_CHECKS = {
    "overdue_payments", "unreconciled_bank", "unreconciled_payments", "unreconciled_items",
    "draft_entries", "entries_to_review", "open_months", "open_years", "closing_tasks",
}


class GlobalSearchAttentionCheck(models.AbstractModel):
    _name = "global.search.attention.check"
    _description = "Global Search Attention Checks"

    @api.model
    def _run(self, check):
        """(model, domain) of a check, or None."""
        if check in ACCOUNTING_CHECKS and not self._is_accountant():
            return None
        found = getattr(self, "_check_%s" % check)()
        return found if found and found[0] in self.env else None

    @api.model
    def _is_accountant(self):
        return any(
            self.env.user.has_group(group) for group in ACCOUNTING_GROUPS
            if self.env.ref(group, raise_if_not_found=False))

    # -- Helpers --------------------------------------------------------------

    @api.model
    def _companies(self):
        return self.env["res.company"].browse(
            self.env.context.get("allowed_company_ids") or self.env.company.ids)

    @api.model
    def _company_domain(self):
        return [("company_id", "in", self._companies().ids)]

    @api.model
    def _day_start(self, day=None):
        """Midnight of a day, by default today, of the user as stored in datetime fields."""
        midnight = datetime.combine(day or fields.Date.context_today(self), time.min)
        zone = pytz.timezone(self.env.context.get("tz") or self.env.user.tz or "UTC")
        return fields.Datetime.to_string(zone.localize(midnight).astimezone(pytz.utc).replace(tzinfo=None))

    @api.model
    def _last_month_end(self):
        return fields.Date.context_today(self).replace(day=1) - timedelta(days=1)

    # -- Operations -----------------------------------------------------------

    @api.model
    def _check_overdue_manufacturing(self):
        """Past the deadline or, for orders without one, past the planned end. Most plants
        replan all the time, so a planned end that has passed says little by itself."""
        start = self._day_start()
        return "mrp.production", self._company_domain() + [
            ("state", "not in", ["done", "cancel"]),
            "|", ("date_deadline", "<", start), "&", ("date_deadline", "=", False), ("date_finished", "<", start),
        ]

    # -- Payments and reconciliation ------------------------------------------

    @api.model
    def _check_overdue_payments(self):
        """Not posted yet, or sent before today and still not seen at the bank."""
        today = fields.Date.to_string(fields.Date.context_today(self))
        return "account.payment", self._company_domain() + [
            "|", ("state", "=", "draft"), "&", "&", ("state", "=", "paid"), ("is_matched", "=", False), ("date", "<", today),
        ]

    @api.model
    def _check_unreconciled_bank(self):
        return "account.bank.statement.line", self._company_domain() + [
            ("is_reconciled", "=", False), ("move_id.state", "!=", "cancel")]

    @api.model
    def _check_unreconciled_payments(self):
        """Payments that no invoice or bill explains."""
        return "account.payment", self._company_domain() + [
            ("state", "=", "paid"), ("is_reconciled", "=", False)]

    @api.model
    def _check_unreconciled_items(self):
        """Open items of manual entries. Those of invoices, payments and bank
        transactions are counted as such."""
        return "account.move.line", self._company_domain() + [
            ("parent_state", "=", "posted"), ("reconciled", "=", False), ("account_id.reconcile", "=", True),
            ("amount_residual", "!=", 0), ("move_id.move_type", "=", "entry"),
            ("payment_id", "=", False), ("statement_line_id", "=", False),
        ]

    # -- Closing --------------------------------------------------------------

    @api.model
    def _check_draft_entries(self):
        """Drafts dated in a month that is over."""
        return "account.move", self._company_domain() + [
            ("state", "=", "draft"), ("date", "<=", fields.Date.to_string(self._last_month_end()))]

    @api.model
    def _check_entries_to_review(self):
        return "account.move", self._company_domain() + [
            ("state", "=", "posted"), ("review_state", "=", "todo"),
            ("date", "<=", fields.Date.to_string(self._last_month_end()))]

    @api.model
    def _locked_until(self, company):
        """The day up to which nobody can post."""
        dates = [
            parent.fiscalyear_lock_date for parent in company.sudo().parent_ids | company.sudo()
            if parent.fiscalyear_lock_date
        ]
        return max(dates, default=None)

    @api.model
    def _open_period(self, get_end):
        """Posted entries after the lock date and up to the end of the period."""
        domain = []
        for company in self._companies():
            end = get_end(company)
            locked = self._locked_until(company)
            if locked and locked >= end:
                continue
            clause = [("company_id", "=", company.id), ("state", "=", "posted"), ("date", "<=", str(end))]
            if locked:
                clause.append(("date", ">", str(locked)))
            clause = ["&"] * (len(clause) - 1) + clause
            domain = ["|"] + domain + clause if domain else clause
        return ("account.move", domain) if domain else None

    @api.model
    def _check_open_months(self):
        return self._open_period(lambda company: self._last_month_end())

    @api.model
    def _check_open_years(self):
        today = fields.Date.context_today(self)
        return self._open_period(
            lambda company: company.sudo().compute_fiscalyear_dates(today)["date_from"] - timedelta(days=1))

    @api.model
    def _count_periods(self, check, domain):
        """How many months or fiscal years a closing check is about."""
        periods = set()
        for company in self._companies():
            own = domain + [("company_id", "=", company.id)]
            Move = self.env["account.move"]
            first = Move.search(own, order="date asc, id asc", limit=1).date
            if not first:
                continue
            if check == "open_months":
                last = self._last_month_end()
                periods.update(
                    (company.id, month) for month in range(first.year * 12 + first.month, last.year * 12 + last.month + 1))
                continue
            day = first
            end = company.sudo().compute_fiscalyear_dates(fields.Date.context_today(self))["date_from"]
            while day < end:
                periods.add((company.id, day))
                day = company.sudo().compute_fiscalyear_dates(day)["date_to"] + timedelta(days=1)
        return len(periods)

    @api.model
    def _check_closing_tasks(self):
        """Tax returns and closings of Odoo Enterprise that are due and not done."""
        Return = self.env.get("account.return")
        if Return is None or not all(
            name in Return._fields and Return._fields[name].store
            for name in ("is_completed", "date_deadline", "company_id")
        ):
            return None
        return "account.return", self._company_domain() + [
            ("is_completed", "=", False),
            ("date_deadline", "<=", fields.Date.to_string(fields.Date.context_today(self))),
        ]
