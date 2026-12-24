"""20.0.2.5.0: Odoo 17 behaviour on the group websites, found by comparing every page of the 17 production database
with the upgraded database (same data, desktop and phone).

1. Liber design back on for Liber Holdings and Liber Industrial. On 17 the Liber stylesheets and scripts loaded on
   every website (three asset records left by an earlier import); 20.0.2.4.0 had switched them off on these two.
2. Add-on copies that Odoo 20 attached to other websites' edited pages are taken off (see models/ir_ui_view.py).
3. Liber Holdings search results without prices: now done in Python (product.template); the two database views of
   17 that did it no longer have an anchor in Odoo 20 and are removed.
4. Search box on product pages: on in 17 ("Search Box" option), Odoo 20 has it as "Searchbar On Product Page",
   which the upgrade left off.
5. News page blog cards show the date and the blog again: Odoo 20's card shows them only when the section says so,
   and the 17 section had no such setting.
Every step is safe to run again.
"""
import json
import logging
import re

from odoo import api, SUPERUSER_ID

_logger = logging.getLogger(__name__)

OBSOLETE_DB_VIEWS = ('liber_catalog_no_prices.search_results', 'liber_catalog_no_prices.autocomplete')
BLOG_CARD_SETTINGS = '{"blog_posts_post_date_active":true, "blog_posts_post_category_active":true}'


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    View = env['ir.ui.view'].with_context(active_test=False)

    # 1
    liber_sites = View._liber_original_design_websites()
    liber_sites.write({'liber_design': True})
    _logger.info("Liber 20.0.2.5.0: Liber design on for %s", liber_sites.mapped('name'))

    # 2
    View._liber_remove_misplaced_addon_copies()

    # 3
    obsolete = View.search([('key', 'in', OBSOLETE_DB_VIEWS)])
    if obsolete:
        _logger.info("Liber 20.0.2.5.0: obsolete no-prices views removed: %s", obsolete.mapped('key'))
        obsolete.with_context(no_cow=True).unlink()

    # 4
    searchbar = View.search([('key', '=', 'website_sale.product_search'), ('active', '=', False)])
    if searchbar:
        searchbar.write({'active': True})
        _logger.info("Liber 20.0.2.5.0: product page search box on (%s views)", len(searchbar))

    # 5 (every language of the page, the setting is not translated)
    cr.execute("""SELECT id, arch_db FROM ir_ui_view
                   WHERE type = 'qweb' AND arch_db::text LIKE '%%s_dynamic_snippet_blog_posts%%'
                     AND arch_db::text NOT LIKE '%%data-custom-template-data%%'""")
    for view_id, arch in cr.fetchall():
        new = {lang: re.sub(r'(<section[^>]*\bs_dynamic_snippet_blog_posts\b[^>]*?)(\s*/?>)',
                            lambda m: m.group(1) + " data-custom-template-data='%s'" % BLOG_CARD_SETTINGS + m.group(2),
                            text)
               for lang, text in arch.items()}
        if new != arch:
            cr.execute("UPDATE ir_ui_view SET arch_db = %s::jsonb WHERE id = %s", [json.dumps(new), view_id])
            View.browse(view_id).invalidate_recordset(['arch_db', 'arch'])
            _logger.info("Liber 20.0.2.5.0: blog cards of view %s show date and blog", view_id)
