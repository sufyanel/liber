"""Key figures of the company for the start screen, from posted entries."""
import logging
import time

from odoo import _, api, fields, models

from . import presentation

_logger = logging.getLogger(__name__)

# Company results are not for every employee. The Invoicing role is left out:
# it writes invoices but has no access to the books.
FINANCIAL_GROUPS = (
    "account.group_account_readonly", "account.group_account_user", "account.group_account_manager",
)
# Seconds for all figures; a card that does not fit is left out.
BUDGET = 2.0
DEBIT_TYPES = ("asset", "expense")


class GlobalSearchFinancials(models.AbstractModel):
    _name = "global.search.financials"
    _description = "Global Search Financial Summary"

    @api.model
    def _is_allowed(self):
        return "account.move.line" in self.env and any(
            self.env.user.has_group(group) for group in FINANCIAL_GROUPS)

    @api.model
    def _summary(self, period=None):
        """The reports of this user, as far as they may see them, with their figures:
        results of the period, and balances at its end."""
        manager = self.env["global.search.manager"]
        has_accounting = self._is_allowed() and manager._model_has_access("account.move.line", "read")
        deadline = time.monotonic() + BUDGET
        shared, cards = {"period": period}, []
        for report in self.env["global.search.financial.report"]._of_user():
            # The rights people already have decide: accounting for figures, the
            # menu for any other report.
            if report.kind != "action" and not has_accounting:
                continue
            if time.monotonic() >= deadline:
                _logger.warning("Global Search financials stopped at report=%s: out of time", report.id)
                break
            try:
                with manager._bounded_query(deadline):
                    card = (self._link(report) if report.kind == "action"
                            else getattr(self, "_%s" % report.kind)(shared))
            except Exception as exc:  # noqa: BLE001 one report must not take the others with it
                _logger.warning(
                    "Global Search financials failed report=%s category=%s", report.id, type(exc).__name__)
                continue
            if card:
                cards.append(dict(card, id="report_%s" % report.id, kind=report.kind, title=report.name))
        return cards

    @api.model
    def _link(self, report):
        action = report._action()
        return action and {
            "rows": [], "action": action,
            "module_icon": presentation.app_icon(self.env, action.get("res_model") or "account.move", ""),
        }

    # -- Figures --------------------------------------------------------------

    @api.model
    def _companies(self):
        return self.env["res.company"].browse(
            self.env.context.get("allowed_company_ids") or self.env.company.ids)

    @api.model
    def _today(self):
        return fields.Date.context_today(self)

    @api.model
    def _posted(self, *more, until=None):
        return [("parent_state", "=", "posted"), ("company_id", "in", self._companies().ids),
                ("date", "<=", str(until or self._today())), *more]

    @api.model
    def _until(self, shared):
        """The day of the balances: the end of the period, but never after today."""
        end = (shared.get("period") or (None, None))[1]
        return min(end, self._today()) if end else self._today()

    @api.model
    def _converted(self, company, amount):
        """In the currency of the current company, at today's rate."""
        source, target = company.sudo().currency_id, self.env.company.sudo().currency_id
        return amount if source == target else source._convert(amount, target, self.env.company, self._today())

    @api.model
    def _year_start(self, company):
        return company.sudo().compute_fiscalyear_dates(self._today())["date_from"]

    @api.model
    def _result_domain(self, period=None):
        """Income and expense entries of the period, or else of the running fiscal year
        of each company."""
        results = ("account_id.internal_group", "in", ["income", "expense"])
        if period:
            start = [("date", ">=", str(period[0]))] if period[0] else []
            return self._posted(results, *start, until=self._until({"period": period}))
        domain = []
        for company in self._companies():
            clause = ["&", ("company_id", "=", company.id), ("date", ">=", str(self._year_start(company)))]
            domain = ["|"] + domain + clause if domain else clause
        return self._posted(results) + domain

    @api.model
    def _totals(self, domain, period=None):
        """[(account type, start of the month, amount)], positive for the normal
        side of the account."""
        groups = ["company_id", "account_id"] + ([period] if period else [])
        lines = self.env["account.move.line"]._read_group(domain, groups, ["balance:sum"])
        totals = []
        for company, account, *rest in lines:
            kind = account.sudo().account_type
            amount = self._converted(company, rest[-1])
            totals.append((kind, rest[0] if period else None,
                           amount if kind.split("_")[0] in DEBIT_TYPES else -amount))
        return totals

    @api.model
    def _profit_and_loss(self, shared):
        period = shared.get("period")
        totals = self._totals(self._result_domain(period), period="date:month")
        if not totals:
            return None
        month = self._today().replace(day=1)
        domain = self._result_domain(period)
        start = period[0] if period else self._year_start(self.env.company)
        if not start:
            start = self.env["account.move.line"].search(domain, order="date", limit=1).date

        def both(match):
            if period:
                return [sum(amount for kind, _start, amount in totals if match(kind))]
            return [
                sum(amount for kind, start, amount in totals if match(kind) and start == month),
                sum(amount for kind, _start, amount in totals if match(kind)),
            ]
        income = both(lambda kind: kind.startswith("income"))
        direct = both(lambda kind: kind == "expense_direct_cost")
        other = both(lambda kind: kind.startswith("expense") and kind != "expense_direct_cost")
        return self._card(
            [self.env["global.search.period"]._label(period)] if period else [_("This month"), _("Year to date")],
            [(_("Revenue"), income), (_("Cost of revenue"), direct), (_("Expenses"), other),
             (_("Net profit"), [i - d - o for i, d, o in zip(income, direct, other)])],
            self._report("account_reports.action_account_report_pl", start, self._until(shared))
            or self._entries(_("Profit and Loss"), domain),
        )

    @api.model
    def _balances(self, shared):
        """{account type: balance}, read once for the cards that need it."""
        if "balances" not in shared:
            balances = {}
            # Sections and notes of an invoice are lines without an account.
            domain = self._posted(
                ("account_id", "!=", False), ("account_id.account_type", "!=", "off_balance"),
                until=self._until(shared))
            for kind, _start, amount in self._totals(domain):
                balances[kind] = balances.get(kind, 0.0) + amount
            shared["balances"] = balances
        return shared["balances"]

    @api.model
    def _day_column(self, day):
        return [presentation.company_date(self.env, day)]

    @api.model
    def _financial_position(self, shared):
        balances = self._balances(shared)
        if not balances:
            return None
        assets = sum(amount for kind, amount in balances.items() if kind.startswith("asset"))
        liabilities = sum(amount for kind, amount in balances.items() if kind.startswith("liability"))
        working = sum(balances.get(kind, 0) for kind in (
            "asset_receivable", "asset_cash", "asset_current", "asset_prepayments",
        )) - sum(balances.get(kind, 0) for kind in (
            "liability_payable", "liability_credit_card", "liability_current"))
        until = self._until(shared)
        return self._card(
            self._day_column(until),
            # What is left after the debts, the result of the running year included.
            [(_("Assets"), [assets]), (_("Liabilities"), [liabilities]),
             (_("Working capital"), [working]), (_("Equity"), [assets - liabilities])],
            self._report("account_reports.action_account_report_bs", None, until) or self._entries(
                _("Financial Position"),
                self._posted(("account_id.internal_group", "in", ["asset", "liability", "equity"]), until=until)),
        )

    @api.model
    def _cash_and_debts(self, shared):
        balances = self._balances(shared)
        if not balances:
            return None
        overdue = sum(
            self._converted(company, amount) for company, amount in self.env["account.move.line"]._read_group(
                self._open_items("asset_receivable") + [("date_maturity", "<", str(self._today()))],
                ["company_id"], ["amount_residual:sum"]))
        until = self._until(shared)
        # Odoo knows what is open now, not what was open on an earlier day.
        late = [(_("of which overdue"), [overdue])] if until == self._today() else []
        return self._card(
            self._day_column(until),
            [(_("Bank and cash"), [balances.get("asset_cash", 0)]),
             (_("Customers owe"), [balances.get("asset_receivable", 0)]), *late,
             (_("Owed to vendors"), [balances.get("liability_payable", 0)])],
            self._report("account.open_account_journal_dashboard_kanban"),
            has_total=False,
        )

    @api.model
    def _open_items(self, account_type):
        return self._posted(("account_id.account_type", "=", account_type), ("reconciled", "=", False))

    @api.model
    def _aged(self, account_type, title, report):
        """Open items by the days since they were due."""
        domain = self._open_items(account_type)
        groups = self.env["account.move.line"]._read_group(
            domain, ["company_id", "date_maturity:day"], ["amount_residual:sum"])
        if not groups:
            return None
        sign = 1 if account_type.startswith("asset") else -1
        periods = [0.0] * 4
        for company, due, amount in groups:
            days = (self._today() - due).days if due else 0
            periods[(days > 0) + (days > 30) + (days > 90)] += sign * self._converted(company, amount)
        return self._card(
            self._day_column(self._today()),
            [(_("Not due"), [periods[0]]), (_("1 to 30 days late"), [periods[1]]),
             (_("31 to 90 days late"), [periods[2]]), (_("Over 90 days late"), [periods[3]]),
             (_("Total"), [sum(periods)])],
            self._report(report) or self._entries(title, domain, "partner_id"),
        )

    @api.model
    def _aged_receivables(self, shared):
        return self._aged("asset_receivable", _("Aged Receivables"), "account_reports.action_account_report_ar")

    @api.model
    def _aged_payables(self, shared):
        return self._aged("liability_payable", _("Aged Payables"), "account_reports.action_account_report_ap")

    # -- Presentation ---------------------------------------------------------

    @api.model
    def _card(self, columns, rows, action, has_total=True):
        currency = self.env.company.sudo().currency_id.name
        largest = max(abs(amount) for _label, amounts in rows for amount in amounts)
        scale, unit = 1, currency
        if largest >= 1e11:
            scale, unit = 1e6, _("%(currency)s millions", currency=currency)
        elif largest >= 1e8:
            scale, unit = 1e3, _("%(currency)s thousands", currency=currency)
        language = self.env["res.lang"]._lang_get(self.env.user.lang or "en_US") or self.env["res.lang"].search([], limit=1)
        return {
            "unit": unit, "columns": columns,
            "companies": ", ".join(self._companies().sudo().mapped("name")),
            "rows": [{
                "label": label,
                "is_total": has_total and index == len(rows) - 1,
                # "+ 0.0" turns a rounded -0 into 0.
                "cells": [{"text": language.format("%.0f", round(amount / scale) + 0.0, grouping=True),
                           "negative": round(amount / scale) < 0} for amount in amounts],
            } for index, (label, amounts) in enumerate(rows)],
            "action": action,
        }

    @api.model
    def _report(self, xmlid, start=None, until=None):
        """The report of Odoo Enterprise, when it is installed. With an end it opens on
        the dates of the card, not on those it was last used with."""
        if not self.env.ref(xmlid, raise_if_not_found=False):
            return None
        action = self.env["ir.actions.actions"]._for_xml_id(xmlid)
        if until:
            dates = {"filter": "custom", "mode": "range" if start else "single",
                     "date_from": str(start or until), "date_to": str(until)}
            action["params"] = {"ignore_session": True, "options": {"date": dates}}
        return action

    @api.model
    def _entries(self, title, domain, group="account_id"):
        return {
            "type": "ir.actions.act_window", "name": title, "res_model": "account.move.line",
            "views": [[False, "list"], [False, "pivot"], [False, "form"]], "domain": domain,
            "context": {"group_by": [group], "create": False}, "target": "current",
        }
