"""Odoo 20 go-live, part of the normal module update (no shell step needed on Odoo.sh).

Modules retired in the 20.0 branch have no code in the repository any more. After Odoo's database upgrade they stay
"to upgrade" for ever: Odoo cannot load them, logs "inconsistent states" at every start, re-queues them on every
upgrade, and does not run scheduled actions while a module waits. Marking them "to remove" makes this update
uninstall them at its end (Odoo removes modules without code from their data, the way it removes imported modules).
Their data is not needed: account_parent is replaced by Odoo's own parent accounts (liber_account_hierarchy),
bulk_sales_order_confirmation by multiple_order_confirm; the three others were one-off or empty patches."""
import logging

from odoo.modules.module import get_module_path

_logger = logging.getLogger(__name__)

RETIRED = ('account_parent', 'bulk_sales_order_confirmation', 'tc_bordignon_images', 'liber_website_fix',
           'liber_odoo20_action_fix')


def migrate(cr, version):
    cr.execute("SELECT name FROM ir_module_module WHERE name IN %s AND state IN ('installed', 'to upgrade')", [RETIRED])
    gone = [name for name, in cr.fetchall() if not get_module_path(name, display_warning=False)]
    if gone:
        cr.execute("UPDATE ir_module_module SET state = 'to remove' WHERE name IN %s", [tuple(gone)])
        _logger.info("Liber 20.0 go-live: retired modules marked for removal: %s", ', '.join(gone))
    # Apps entries of modules that were imported in 17.0 and uninstalled there (no code exists for them)
    cr.execute("DELETE FROM ir_module_module WHERE imported AND state = 'uninstalled' RETURNING name")
    removed = [r[0] for r in cr.fetchall()]
    if removed:
        _logger.info("Liber 20.0 go-live: removed the Apps entries of uninstalled imported modules: %s", ', '.join(removed))
