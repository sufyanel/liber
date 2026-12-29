"""20.0.1.4.0: Odoo 17 behaviour on the Tooling Components website.

1. The shop opens in the list layout (part-number table), as on 17 where the "List View" option was on for this
   website. Odoo 20 keeps the default layout in the website's shop design; the upgrade set the grid.
2. Product pages show the terms, guarantee and shipping lines again. Odoo's upgrade moved that text into the
   "below product details" area of each website that had the option on; this website showed it on 17 too but its
   own (unused) copy of the option was off, so it got none. It gets the same text and translations as the others.
"""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

DROPZONE = 'website_sale.container_dropzone_below_product_details'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'x_tc_theme_active' not in env['website']._fields:
        return
    View = env['ir.ui.view'].with_context(active_test=False)
    for website in env['website'].search([('x_tc_theme_active', '=', True)]):
        classes = (website.shop_opt_products_design_classes or '').split()
        if 'o_wsale_products_opt_layout_list' not in classes:
            classes = [c for c in classes if c != 'o_wsale_products_opt_layout_catalog'] + ['o_wsale_products_opt_layout_list']
            website.shop_opt_products_design_classes = ' '.join(classes)
            _logger.info("TC 20.0.1.4.0: %s shop opens in the list layout", website.name)
        if View.search_count([('key', '=', DROPZONE), ('website_id', '=', website.id)]):
            continue
        source = View.search([('key', '=', DROPZONE), ('website_id', '!=', False),
                              ('arch_db', 'ilike', '/terms')], order='id', limit=1)
        if not source:
            continue
        copy = View.create({'name': source.name, 'type': 'qweb', 'key': DROPZONE, 'website_id': website.id,
                            'arch_db': source.with_context(lang='en_US').arch_db})
        # same text in every language as the other websites
        cr.execute("UPDATE ir_ui_view SET arch_db = (SELECT arch_db FROM ir_ui_view WHERE id = %s) WHERE id = %s",
                   [source.id, copy.id])
        copy.invalidate_recordset(['arch_db', 'arch'])
        _logger.info("TC 20.0.1.4.0: terms, guarantee and shipping lines on %s product pages", website.name)
