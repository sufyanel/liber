"""Cold customers: rolling 12-month window instead of the fixed 2025-01-01..2026-04-28 dates (which never
moved, so the flag went stale: 1,891 of 2,562 customers). The dates stay as a fallback (window 0).
Flags are recomputed once now; the daily scheduled action keeps them current."""
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    config = env['ir.config_parameter'].sudo()
    if not config.get_str('cold_customer_window_months'):
        config.set_str('cold_customer_window_months', '12')
    env['res.partner']._cron_mark_cold_customers()
