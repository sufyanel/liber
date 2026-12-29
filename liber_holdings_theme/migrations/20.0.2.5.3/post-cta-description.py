"""Odoo 20: database views under the product buttons block that still target the 17.0 product page.

On 17.0, liber_die_set_contact.product_cta inherited the whole product page; the upgrade re-attached it to
website_sale.cta_wrapper (Odoo 20 moved the buttons there). Views made on it later (e.g.
website.rbc_grove_57011_cta_route, 23 Dec 2026: RBC quote links) can still hold an xpath on the product's sales
description <p t-field="product.description_sale"/>, which is not part of the buttons block on Odoo 20: every product
page of that website then failed with "cannot be located in parent view". Odoo 20 does not show that paragraph
on RBC/TC product pages (liber_holdings_theme.product_short_description skips those sites), so the xpath is dropped;
the rest of the view (the quote links) is kept. Nothing changes for the visitor."""
import json
import logging

from lxml import etree

_logger = logging.getLogger(__name__)

STALE = "//p[@t-field='product.description_sale']"


def _cta_views(cr):
    cr.execute("""
        WITH RECURSIVE tree(id) AS (
            SELECT id FROM ir_ui_view WHERE key = 'website_sale.cta_wrapper'
            UNION SELECT v.id FROM ir_ui_view v JOIN tree t ON v.inherit_id = t.id
        )
        SELECT v.id, v.key, v.arch_db FROM ir_ui_view v JOIN tree t ON t.id = v.id
        WHERE v.arch_db::text LIKE %s
    """, ['%product.description_sale%'])
    return cr.fetchall()


def migrate(cr, version):
    fixed = []
    for view_id, key, arch in _cta_views(cr):
        new_arch = {}
        for lang, value in (arch or {}).items():
            try:
                root = etree.fromstring(value)
            except (etree.XMLSyntaxError, ValueError, TypeError):
                new_arch[lang] = value
                continue
            for node in root.xpath("//xpath[@expr=$e]", e=STALE):
                node.getparent().remove(node)
            new_arch[lang] = etree.tostring(root, encoding='unicode')
        if new_arch != arch:
            cr.execute("UPDATE ir_ui_view SET arch_db = %s::jsonb WHERE id = %s", [json.dumps(new_arch), view_id])
            fixed.append(key or view_id)
    if fixed:
        _logger.info("Liber 20.0.2.5.3: dropped the 17.0 sales-description xpath from product button views %s", fixed)
