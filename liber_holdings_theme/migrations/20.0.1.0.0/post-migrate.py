"""Turn this module's parked views back on (see pre-migrate). Odoo validates each view as it is
re-activated, so a view that still does not fit Odoo 20 fails here instead of breaking a web page."""
import logging

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

MODULE = 'liber_holdings_theme'


def unpark(cr, module):
    cr.execute("SELECT to_regclass('liber_v20_parked_view')")
    if not cr.fetchone()[0]:
        return 0
    cr.execute("SELECT view_id FROM liber_v20_parked_view WHERE module = %s", [module])
    ids = [r[0] for r in cr.fetchall()]
    if ids:
        env = api.Environment(cr, SUPERUSER_ID, {})
        views = env['ir.ui.view'].with_context(active_test=False).browse(ids).exists()
        # only views still shipped by the module (loaded in this update); views dropped from the module
        # are deleted by Odoo at the end of the update and stay off until then
        loaded = env.registry.loaded_xmlids
        xmlids = views.get_external_id()
        for view in views.sorted(lambda v: (v.priority, v.id)):
            if xmlids.get(view.id) in loaded:
                view.write({'active': True})
    cr.execute("DELETE FROM liber_v20_parked_view WHERE module = %s", [module])
    cr.execute("SELECT count(*) FROM liber_v20_parked_view")
    if not cr.fetchone()[0]:
        cr.execute("DROP TABLE liber_v20_parked_view")
    return len(ids)


# Views made directly in the database in Nov-Dec 2026 (no module owns them). Their anchors moved in Odoo 20;
# the content, conditions and translations are kept, only the anchor changes. Without this the product page
# raises an error on every website (the upgraded database already has the problem).
CUSTOM_VIEW_FIXES = [
    # (view key, replacements, new parent xmlid or None)
    ('liber_die_set_contact.product_cta', [], 'website_sale.cta_wrapper'),          # buttons moved to cta_wrapper
    ('liber_die_set_contact.product_price', [("//div[@itemprop='offers']", "//div[@name='product_price']")], None),
    ('liber_catalog_no_prices.product_price', [("//div[@itemprop='offers']", "//div[@name='product_price']")], None),
    ('rbc_industrial.brands_primary_family', [("i[@class='fa fa-cogs fa-2x']", "i[@data-icon='settings_applications']")], None),
    # RBC catalog quick-add: Odoo 20 has no /shop/cart/update form route (the theme JS posts to /shop/cart/add)
    ('liber_die_set_contact.rbc_row_cta', [
        ('<form action="/shop/cart/update" method="post" class="m-0">', '<form t-att-action="product.website_url" method="get" class="m-0">'),
        ('<input type="hidden" name="csrf_token" t-att-value="request.csrf_token()"/>', '<input type="hidden" name="product_template_id" t-att-value="product.id"/>'),
    ], None),
    # TC: an empty t-else no longer compiles in Odoo 20; removing the branch renders the same (nothing)
    ('liber_die_set_contact.tc_row_cta', [('position="replace">\n    <t t-else=""/>\n  </xpath>', 'position="replace"/>')], None),
]


def fix_custom_views(cr):
    env = api.Environment(cr, SUPERUSER_ID, {})
    View = env['ir.ui.view'].with_context(active_test=False)
    for key, replacements, parent in CUSTOM_VIEW_FIXES:
        for view in View.search([('key', '=', key)]):
            vals = {}
            if parent:
                new_parent = env.ref(parent)
                if view.website_id:  # a website copy hangs under that website's copy of the parent, if any
                    new_parent = View.search([('key', '=', new_parent.key), ('website_id', '=', view.website_id.id)], limit=1) or new_parent
                if view.inherit_id != new_parent:
                    vals['inherit_id'] = new_parent.id
            if replacements:
                cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %s", [view.id])
                arch = cr.fetchone()[0] or {}
                new = {}
                for lang, text in arch.items():
                    for old, rep in replacements:
                        text = text.replace(old, rep)
                    new[lang] = text
                if new != arch:
                    import json
                    cr.execute("UPDATE ir_ui_view SET arch_db = %s::jsonb WHERE id = %s", [json.dumps(new), view.id])
                    view.invalidate_recordset(['arch_db', 'arch'])
            if vals:
                view.write(vals)
            view._check_xml()


def drop_upgrade_blog_menus(cr):
    """The Odoo 20 upgrade added a "Blog" item (website_blog.menu_blog) to the menu bar of every website.
    None of the six websites had it on 17.0: RBC (Knowledge), Tooling Components (Technical Resources) and
    Roger Brown (Blogs) already link to the blog, and the Liber Holdings menu is Dale's own layout. The copies
    created by the upgrade are removed so each menu bar is as it was; the generic record (no website) stays."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    generic = env.ref('website_blog.menu_blog', raise_if_not_found=False)
    if not generic:
        return []
    cr.execute("""
        SELECT m.id FROM website_menu m
         WHERE m.website_id IS NOT NULL AND m.id != %s
           AND m.name->>'en_US' = %s AND m.manual_url = %s AND m.create_uid = %s
           AND m.create_date BETWEEN %s - interval '1 hour' AND %s + interval '1 hour'
    """, [generic.id, generic.with_context(lang='en_US').name, generic.manual_url or '/blog', SUPERUSER_ID,
          generic.create_date, generic.create_date])
    ids = [r[0] for r in cr.fetchall()]
    if ids:
        env['website.menu'].sudo().browse(ids).unlink()
        _logger.warning("Liber 20.0: removed the Blog menu items added by the upgrade: %s", ids)
    return ids


def migrate(cr, version):
    _logger.warning("Liber 20.0 post-migrate %s from %s", MODULE, version)
    if version and version.startswith('17.'):
        _logger.warning("Liber 20.0: %s views re-activated", unpark(cr, MODULE))
        fix_custom_views(cr)
        drop_upgrade_blog_menus(cr)
