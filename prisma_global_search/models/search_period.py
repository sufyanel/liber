"""The period a user chose for the search window: the start screen and every search show
the documents of these days. Fiscal years follow the definition of the company."""
from datetime import date, datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models

from . import presentation

# Defined by the module Fiscal Year Grouping, which may not be installed.
FISCAL_YEAR_MODEL = "x_fiscal_year_grouping"
DAYS_IN_MONTH = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)


class GlobalSearchPeriod(models.AbstractModel):
    _name = "global.search.period"
    _description = "Global Search Period"

    # -- Fiscal years -----------------------------------------------------------

    @api.model
    def _fiscal_definition(self):
        """The fiscal year of the current company in Fiscal Year Grouping, if any."""
        if FISCAL_YEAR_MODEL not in self.env:
            return None
        # When a fiscal year starts is no secret. Like that module, the first one counts.
        return self.env[FISCAL_YEAR_MODEL].sudo().search(
            [("x_company_id", "=", self.env.company.id)], order="id", limit=1) or None

    @api.model
    def _fiscal_year(self, day):
        """(first day, last day) of the fiscal year that contains a day."""
        definition = self._fiscal_definition()
        if definition:
            month = int(definition.x_start_month or 1)
            start = date(day.year, month, min(max(definition.x_start_day or 1, 1), DAYS_IN_MONTH[month - 1]))
            if day < start:
                start -= relativedelta(years=1)
            return start, start + relativedelta(years=1, days=-1)
        company = self.env.company.sudo()
        if hasattr(company, "compute_fiscalyear_dates"):
            found = company.compute_fiscalyear_dates(day)
            return found["date_from"], found["date_to"]
        return date(day.year, 1, 1), date(day.year, 12, 31)

    @api.model
    def _fiscal_quarter(self, day):
        """(first day, last day) of the fiscal quarter that contains a day."""
        year_start, year_end = self._fiscal_year(day)
        first = year_start.replace(day=1)
        starts = [
            first + relativedelta(months=months) + timedelta(days=year_start.day - 1) for months in (0, 3, 6, 9)]
        start = max(item for item in starts if item <= day)
        later = [item for item in starts if item > start]
        return start, later[0] - timedelta(days=1) if later else year_end

    @api.model
    def _fiscal_year_name(self, start, end):
        """As Fiscal Year Grouping writes it, such as FY 2026-27."""
        definition = self._fiscal_definition()
        style = definition and definition.x_label_format or "span"
        prefix = (definition.x_prefix or "").strip() if definition else "FY"
        if style == "start" or start.year == end.year:
            year = str(start.year)
        elif style == "end":
            year = str(end.year)
        else:
            year = "%s-%s" % (start.year, str(end.year)[-2:])
        return ("%s %s" % (prefix, year)).strip()

    # -- Periods ----------------------------------------------------------------

    @api.model
    def _choices(self):
        """[(key, label, first day, last day)] in the order of the list."""
        today = fields.Date.context_today(self)
        month = today.replace(day=1)
        quarter = date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
        one_day = timedelta(days=1)
        choices = [
            ("today", _("Today"), today, today),
            ("last_7_days", _("Last 7 days"), today - timedelta(days=6), today),
            ("last_30_days", _("Last 30 days"), today - timedelta(days=29), today),
            ("this_month", _("This month"), month, month + relativedelta(months=1, days=-1)),
            ("last_month", _("Last month"), month - relativedelta(months=1), month - one_day),
            ("this_quarter", _("This quarter"), quarter, quarter + relativedelta(months=3, days=-1)),
            ("last_quarter", _("Last quarter"), quarter - relativedelta(months=3), quarter - one_day),
            ("this_year", _("This year"), date(today.year, 1, 1), date(today.year, 12, 31)),
            ("last_year", _("Last year"), date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)),
        ]
        year = self._fiscal_year(today)
        if (year[0].month, year[0].day) == (1, 1):
            # The same days as the calendar periods above.
            return choices
        last_year = self._fiscal_year(year[0] - one_day)
        this_quarter = self._fiscal_quarter(today)
        return choices + [
            ("this_fiscal_quarter", _("This fiscal quarter"), *this_quarter),
            ("last_fiscal_quarter", _("Last fiscal quarter"), *self._fiscal_quarter(this_quarter[0] - one_day)),
            ("this_fiscal_year", _("This fiscal year (%s)", self._fiscal_year_name(*year)), *year),
            ("last_fiscal_year", _("Last fiscal year (%s)", self._fiscal_year_name(*last_year)), *last_year),
        ]

    # -- The choice of the user -------------------------------------------------

    @api.model
    def _preference(self):
        return self.env["global.search.preference"].sudo().search([("user_id", "=", self.env.uid)])

    @api.model
    def _current(self):
        """(first day, last day) this user chose, either may be open, or None for all."""
        preference = self._preference()
        if preference.period == "custom":
            days = preference.period_from or None, preference.period_to or None
            return days if any(days) else None
        return next(((start, end) for key, _label, start, end in self._choices() if key == preference.period), None)

    @api.model
    def _remember(self, key, date_from=None, date_to=None):
        if key not in ("all", "custom") and key not in {choice[0] for choice in self._choices()}:
            raise ValueError(_("Unknown period: %s", key))
        start = date.fromisoformat(date_from) if key == "custom" and date_from else False
        end = date.fromisoformat(date_to) if key == "custom" and date_to else False
        if start and end and start > end:
            start, end = end, start
        if key == "custom" and not (start or end):
            key = "all"
        values = {"period": False if key == "all" else key, "period_from": start, "period_to": end}
        preference = self._preference()
        if preference:
            preference.write(values)
        else:
            preference.create({"user_id": self.env.uid, **values})

    @api.model
    def _label(self, period):
        """The days themselves, so nobody has to know when a fiscal year starts."""
        start, end = (presentation.company_date(self.env, day) for day in period)
        if start and end:
            return start if start == end else "%s – %s" % (start, end)
        return _("From %s", start) if start else _("Until %s", end)

    @api.model
    def _payload(self):
        """What the browser needs to show the choice."""
        period = self._current()
        preference = self._preference()
        start, end = period or (None, None)
        return {
            "id": preference.period if period else "all",
            "label": self._label(period) if period else "",
            "date_from": start and start.isoformat(),
            "date_to": end and end.isoformat(),
            "date_format": presentation.company_date_format(self.env),
            "choices": [{"id": "all", "label": _("All dates")}] + [
                {"id": key, "label": label} for key, label, _start, _end in self._choices()
            ] + [{"id": "custom", "label": _("Custom dates")}],
        }

    # -- Domains ----------------------------------------------------------------

    @api.model
    def _day_domain(self, model_name, field_name, start, end):
        """Inclusive day range, using the user's time zone for datetimes."""
        if self.env[model_name]._fields[field_name].type == "date":
            return (
                ([(field_name, ">=", start)] if start else [])
                + ([(field_name, "<=", end)] if end else [])
            )
        try:
            zone = pytz.timezone(self.env.context.get("tz") or self.env.user.tz or "UTC")
        except pytz.UnknownTimeZoneError:
            zone = pytz.utc

        def midnight(day):
            local = zone.localize(datetime.combine(day, time.min))
            return local.astimezone(pytz.utc).replace(tzinfo=None)

        return (
            ([(field_name, ">=", midnight(start))] if start else [])
            + ([(field_name, "<", midnight(end + timedelta(days=1)))] if end else [])
        )
