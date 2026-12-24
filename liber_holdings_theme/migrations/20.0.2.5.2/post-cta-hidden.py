"""Odoo 20: "Request Quote" products keep their (hidden) Add to Cart button.

The database view liber_die_set_contact.product_cta (made on 17.0, no module) removed the whole CTA block with a
t-if on products tagged "Request Quote" and shows Request a Quote / Call instead. Odoo 20's product page reads the
product from the Add to Cart button (#add_to_cart_wrap button[name=add_to_cart]) to load prices and variants:
without it every visitor of those product pages got an "Oops! Something went wrong" error (Expected singleton:
product.template()). The block is now hidden with an inline style instead of removed (a class would be dropped:
liber_holdings_theme.product_liber_ctas sets the wrapper's class with t-attf-class). What the visitor sees is
unchanged."""
import json
import logging

_logger = logging.getLogger(__name__)

COND = "'Request Quote' in product.product_tag_ids.mapped('name')"
OLD = ("""<attribute name="t-if">'Request Quote' not in product.product_tag_ids.mapped('name')</attribute>""",
       # first form of this fix (20.0.2.5.1, staging only)
       """<attribute name="t-att-class" add="(' d-none' if 'Request Quote' in product.product_tag_ids.mapped('name') """
       """else '')" separator=" + "/>""")
NEW = """<attribute name="t-att-style">'display: none !important' if %s else None</attribute>""" % COND


def migrate(cr, version):
    cr.execute("SELECT id, arch_db FROM ir_ui_view WHERE key = 'liber_die_set_contact.product_cta'")
    fixed = []
    for view_id, arch in cr.fetchall():
        new_arch = {}
        for lang, value in (arch or {}).items():
            for old in OLD:
                value = (value or '').replace(old, NEW)
            new_arch[lang] = value
        if new_arch != arch:
            cr.execute("UPDATE ir_ui_view SET arch_db = %s::jsonb WHERE id = %s", [json.dumps(new_arch), view_id])
            fixed.append(view_id)
    if fixed:
        _logger.info("Liber 20.0.2.5.2: Request Quote products keep a hidden Add to Cart button (views %s)", fixed)
