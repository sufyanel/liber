from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

WINDOW_PARAM = 'cold_customer_window_months'   # rolling window; 0 or empty = fixed dates below
START_PARAM = 'cold_customer_start_date'
END_PARAM = 'cold_customer_end_date'


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # The one "Cold Customer" flag (cold_customer_tracker used to define a second, computed field with the same
    # name, so one of the two silently won). Kept up to date by the daily scheduled action.
    is_cold_customer = fields.Boolean(
        string='Cold Customer', default=False, index=True, copy=False,
        help="Customer (or its company) with no posted customer invoice or credit note in the cold-customer "
             "window (Settings > Technical > System Parameters: cold_customer_window_months, default 12).")

    @api.model
    def _cold_customer_window(self):
        """(date_from, date_to) of the window used by the scheduled action."""
        config = self.env['ir.config_parameter'].sudo()
        months = int(config.get_str(WINDOW_PARAM) or 0)
        if months > 0:
            today = fields.Date.context_today(self)
            return today - relativedelta(months=months), today
        start, end = config.get_str(START_PARAM), config.get_str(END_PARAM)
        if not start or not end:
            return None, None
        return fields.Date.to_date(start), fields.Date.to_date(end)

    @api.model
    def _cold_customer_domain(self, date_from, date_to):
        """Customers whose company had no posted customer invoice / credit note between the two dates."""
        groups = self.env['account.move'].sudo()._read_group([
            ('move_type', 'in', ['out_invoice', 'out_refund']),
            ('state', '=', 'posted'),
            ('invoice_date', '>=', date_from),
            ('invoice_date', '<=', date_to),
        ], ['commercial_partner_id'])
        invoiced = [partner.id for (partner,) in groups if partner]
        return [('customer_rank', '>', 0), ('commercial_partner_id', 'not in', invoiced)]

    @api.model
    def _cron_mark_cold_customers(self):
        date_from, date_to = self._cold_customer_window()
        if not date_from or not date_to:
            return
        Partner = self.with_context(active_test=False)
        cold = Partner.search(self._cold_customer_domain(date_from, date_to))
        flagged = Partner.search([('is_cold_customer', '=', True)])
        (flagged - cold).write({'is_cold_customer': False})
        (cold - flagged).write({'is_cold_customer': True})
