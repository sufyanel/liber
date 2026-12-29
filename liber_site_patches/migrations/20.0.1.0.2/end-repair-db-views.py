"""Odoo 20 go-live: repair website views that were made on the live site.

Views created or edited in the website editor or by hand on the 17.0 database have no module behind them, so the
upgrade never rewrites them. A view still written for the 17.0 page (an xpath to an element 20.0 no longer has, or a
call to a method 20.0 removed) breaks the whole page it inherits: /shop and every product page on that website.

Runs at the end of the update (after website_sale and every theme), only on active inheriting views without an xml
id. For each of them:
  1. 17.0 calls with a direct 20.0 equivalent are renamed (every language of the arch);
  2. a view whose page does not combine loses only its own xpaths whose target 20.0 no longer has (they could not
     apply anyway); a view whose own xpaths all apply is left alone, its page fails because of a child view;
  3. whatever still breaks its page is switched off.
Every change is logged with the view id and key, so it can be redone in the 20.0 editor if wanted. Nothing here can
stop the update: a view that cannot be repaired is switched off and logged.
"""
import logging

from lxml import etree

from odoo import SUPERUSER_ID, api
from odoo.tools.template_inheritance import locate_node

_logger = logging.getLogger(__name__)

# 17.0 expression -> 20.0 equivalent (website_sale 20.0 templates use the right-hand side for the same check)
RENAMES = [
    ("product._is_add_to_cart_possible()", "product._has_ecommerce_sellable_variants()"),
    # product page: 17.0 product_details column class -> 20.0 class (a view rewriting the class keeps its additions)
    ("col-lg-#{image_cols[1]} mt-md-4", "position-relative position-lg-sticky o_wsale_sticky_object col"),
    # any other use of the 17.0 image_cols variable (not set by the 20.0 product page)
    ("image_cols[", "website._get_product_page_proportions()["),
]


def _root(view):
    root = view
    while root.inherit_id and root.mode == "extension":
        root = root.inherit_id
    if view.website_id:
        root = root.with_context(website_id=view.website_id.id)
    return root


def _combines(view):
    try:
        with view.env.cr.savepoint():
            _root(view)._get_combined_arch()
        return True, ""
    except Exception as e:  # noqa: BLE001 - any failure means the page would break
        return False, str(e).splitlines()[0][:200]


def _switch_off(view, why):
    view.env.cr.execute("UPDATE ir_ui_view SET active = false WHERE id = %s", [view.id])
    view.invalidate_recordset(["active"])
    _logger.warning("Liber 20.0 go-live: view %s (%s) switched off, %s", view.id, view.key, why)


def _repair_one(view):
    """Drop this view's own xpaths that find no target in the 20.0 page (the page without this view)."""
    view.active = False                 # an inactive view takes its children out of the page with it
    try:
        with view.env.cr.savepoint():
            page = _root(view)._get_combined_arch()
    except Exception:  # noqa: BLE001 - the page fails for another reason; the last pass decides
        page = None
    if page is None:
        view.active = True
        return
    arch = etree.fromstring(view.arch_db.encode())
    specs = list(arch) if arch.tag == "data" else [arch]
    dropped, kept = [], 0
    for spec in specs:
        if not isinstance(spec.tag, str):
            continue
        if locate_node(page, spec) is None:
            dropped.append(spec.get("expr") or spec.tag)
            if spec is not arch:
                arch.remove(spec)
        else:
            kept += 1
    if not dropped:
        view.active = True              # its own xpaths all apply: not the culprit
        return
    if kept and arch.tag == "data":
        view.arch_db = etree.tostring(arch, encoding="unicode")
        view.active = True
        _logger.warning("Liber 20.0 go-live: view %s (%s) kept; dropped xpaths with no 20.0 target: %s",
                        view.id, view.key, dropped)
    else:
        _logger.warning("Liber 20.0 go-live: view %s (%s) switched off, none of its xpaths has a 20.0 target: %s",
                        view.id, view.key, dropped)


def repair(env):
    cr = env.cr
    cr.execute("""
        SELECT v.id FROM ir_ui_view v
          LEFT JOIN ir_model_data d ON d.model = 'ir.ui.view' AND d.res_id = v.id
         WHERE v.active AND v.inherit_id IS NOT NULL AND d.id IS NULL
         ORDER BY v.id
    """)
    ids = [r[0] for r in cr.fetchall()]
    if not ids:
        return

    # 1. renames, in every language stored in arch_db (plain strings, no JSON escaping involved)
    for old, new in RENAMES:
        cr.execute("""
            UPDATE ir_ui_view SET arch_db = replace(arch_db::text, %s, %s)::jsonb
             WHERE id = ANY(%s) AND arch_db::text LIKE %s
         RETURNING id, key
        """, [old, new, ids, "%" + old.replace("_", "\\_") + "%"])
        for vid, key in cr.fetchall():
            _logger.info("Liber 20.0 go-live: view %s (%s): %s -> %s", vid, key, old, new)
    env.invalidate_all()

    View = env["ir.ui.view"].with_context(lang="en_US")
    # 2. trim what does not fit
    for view in View.browse(ids):
        if _combines(view)[0]:
            continue
        try:
            with cr.savepoint():
                _repair_one(view)
        except Exception as e:  # noqa: BLE001 - never let one live-site view stop the go-live update
            env.invalidate_all()
            _switch_off(view, "repair failed: %s" % str(e).splitlines()[0][:200])

    # 3. last pass: whatever still breaks its page is switched off
    for view in View.browse(ids):
        if not view.active:
            continue
        ok, err = _combines(view)
        if not ok:
            _switch_off(view, "it does not fit the 20.0 page: %s" % err)


def migrate(cr, version):
    # load_all_views: while the registry is loading, Odoo combines only views of loaded modules unless told otherwise,
    # which would hide exactly the live-site views this script is for
    repair(api.Environment(cr, SUPERUSER_ID, {"lang": "en_US", "load_all_views": True}))
