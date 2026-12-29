"""20.0.2.4.0: Liber Holdings and Liber Industrial look as they did on Odoo 17.

* The add-on copies that Odoo 20 attached to the websites' own edited pages during the update are taken off again
  (see models/ir_ui_view.py: they were never on those pages on 17).
* Liber Industrial's own footer had its Products link typed as "/sh" (a dead page on 17 too): it now opens /shop.

(Up to 20.0.2.4.1 this step also switched the Liber stylesheets off on the two Liber sites. That was wrong: on 17 they
were loaded on every website through three asset records; 20.0.2.5.0 switches them back on.)
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    View = env['ir.ui.view']
    View._liber_remove_misplaced_addon_copies()
    websites = View._liber_original_design_websites()
    footers = View.with_context(active_test=False).search([
        ('key', '=', 'website.footer_custom'), ('website_id', 'in', websites.ids)])
    for footer in footers:
        arch = footer.arch_db or ''
        if 'href="/sh"' in arch:
            footer.with_context(no_cow=True).write({'arch_db': arch.replace('href="/sh"', 'href="/shop"')})
            _logger.info("Liber 20.0.2.4.0: footer Products link fixed on %s", footer.website_id.name)
