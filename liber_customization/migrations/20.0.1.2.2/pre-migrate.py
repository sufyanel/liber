"""Odoo 20 go-live: modules imported on 17.0 (Apps > Import Module) that now ship as code in this repository.

Odoo 20 never upgrades a module flagged "imported" (ir.module.module.button_upgrade skips them), so their own
migrations, which drop the flag, could never run and they stayed on their 17.0 data. This module is updated in
every go-live run: it drops the flag on every imported module whose code is in the addons path. The next update
(Odoo.sh updates every module whose version changed) then upgrades them like any other module."""
import logging

from odoo.modules.module import get_module_path

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("SELECT name FROM ir_module_module WHERE imported AND state IN ('installed', 'to upgrade')")
    shipped = [name for name, in cr.fetchall() if get_module_path(name, display_warning=False)]
    if shipped:
        cr.execute("UPDATE ir_module_module SET imported = false WHERE name IN %s", [tuple(shipped)])
        _logger.info("Liber 20.0 go-live: imported modules now shipped in the repository made regular modules "
                     "(the next update upgrades them): %s", ', '.join(shipped))
