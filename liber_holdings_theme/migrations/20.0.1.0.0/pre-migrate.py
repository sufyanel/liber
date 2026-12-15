"""17.0 -> 20.0: park the website theme views before their new archs load.

On update Odoo validates the whole inheritance tree of a template each time one view of it is written.
The four Liber themes inherit the same website_sale templates, and their 17.0 xpaths no longer match
Odoo 20, so a view that is not yet reloaded breaks the validation of the one being loaded. The inheriting
views of the four themes are switched off here (their content and translations are untouched) and every
module turns its own views back on in its post-migrate, once the new archs are in place.
"""
import logging

_logger = logging.getLogger(__name__)
THEMES = ('liber_holdings_theme', 'rbc_industrial_theme', 'tooling_components_theme', 'globe_electric_theme')


def park(cr, modules):
    cr.execute("""CREATE TABLE IF NOT EXISTS liber_v20_parked_view (view_id integer PRIMARY KEY, module varchar NOT NULL)""")
    cr.execute("""
        INSERT INTO liber_v20_parked_view (view_id, module)
             SELECT v.id, d.module
               FROM ir_ui_view v
               JOIN ir_model_data d ON d.res_id = v.id AND d.model = 'ir.ui.view'
              WHERE d.module IN %s AND v.inherit_id IS NOT NULL AND v.active
        ON CONFLICT (view_id) DO NOTHING
    """, [tuple(modules)])
    cr.execute("""UPDATE ir_ui_view SET active = false WHERE id IN (SELECT view_id FROM liber_v20_parked_view WHERE module IN %s)""",
               [tuple(modules)])
    return cr.rowcount


def drop_dead_shop_copies(cr):
    """Website-specific copies of the shop / product page that the Odoo 20 upgrade switched off (17.0 layout).

    They no longer render (the website falls back to Odoo's page), but Odoo still copies every new child view
    under them, which fails on their 17.0 layout, and their own children hide the standard ones on that
    website. Removing them is what the website editor's "Reset" does. Active copies are kept.
    Real data, Dec 2026: Tooling Components' product page (inactive) and the shop page copies of
    Roger Brown Co. and Tooling Components (inactive); their editor zones were empty.
    """
    cr.execute("""
        SELECT id FROM ir_ui_view
         WHERE website_id IS NOT NULL AND inherit_id IS NULL AND NOT active
           AND key IN ('website_sale.product', 'website_sale.products')
    """)
    dead = [r[0] for r in cr.fetchall()]
    if not dead:
        return
    cr.execute("SELECT id FROM ir_ui_view WHERE inherit_id = ANY(%s)", [dead])
    children = [r[0] for r in cr.fetchall()]
    _logger.info("Liber 20.0: removing switched-off website copies of the shop/product page %s and their children %s",
                 dead, children)
    cr.execute("DELETE FROM ir_ui_view WHERE id = ANY(%s)", [children + dead])
    cr.execute("DELETE FROM ir_model_data WHERE model = 'ir.ui.view' AND res_id = ANY(%s)", [children + dead])


def migrate(cr, version):
    if version and version.startswith('17.'):
        drop_dead_shop_copies(cr)
        park(cr, THEMES)
