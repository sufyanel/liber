"""The dashboards are no longer recomputed inside the module update (that made every upgrade of Accounting slow and
could fail it). After this update the nightly refresh job is started once in the background, so the figures are
recalculated with the Odoo 20 code within minutes instead of the next night."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    cron = env.ref('axiom_invoice_comparison.cron_invcmp_refresh', raise_if_not_found=False)
    if cron:
        cron._trigger()
