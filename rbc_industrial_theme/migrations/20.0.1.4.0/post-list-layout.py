"""20.0.1.4.0: the shop opens in the list layout (part-number table), as on 17 where the "List View" option was on
for this website. Odoo 20 keeps the default layout in the website's shop design; the upgrade set the grid."""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if 'x_rbc_theme_active' not in env['website']._fields:
        return
    for website in env['website'].search([('x_rbc_theme_active', '=', True)]):
        classes = (website.shop_opt_products_design_classes or '').split()
        if 'o_wsale_products_opt_layout_list' not in classes:
            classes = [c for c in classes if c != 'o_wsale_products_opt_layout_catalog'] + ['o_wsale_products_opt_layout_list']
            website.shop_opt_products_design_classes = ' '.join(classes)
            _logger.info("RBC 20.0.1.4.0: %s shop opens in the list layout", website.name)
