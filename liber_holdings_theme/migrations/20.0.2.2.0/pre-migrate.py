"""17.0 database views that break on Odoo 20.

* liber_seo.shared_product_cross_domain_canonical was made directly in the 17 database. It called
  website._get_canonical_url(canonical_params=...), an argument Odoo 20 removed, so every website page
  failed with a server error. The view now ships with this module (shared_product_cross_domain_canonical);
  the database copy is removed when nothing owns it.
* Any other view that still passes canonical_params gets the Odoo 20 call.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        DELETE FROM ir_ui_view v
         WHERE v.key = 'liber_seo.shared_product_cross_domain_canonical'
           AND NOT EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = 'ir.ui.view' AND d.res_id = v.id)
     RETURNING v.id
    """)
    removed = [r[0] for r in cr.fetchall()]
    cr.execute("""
        UPDATE ir_ui_view
           SET arch_db = replace(arch_db::text, '_get_canonical_url(canonical_params=canonical_params)',
                                 '_get_canonical_url()')::jsonb
         WHERE arch_db::text LIKE '%_get_canonical_url(canonical_params=canonical_params)%'
     RETURNING id
    """)
    fixed = [r[0] for r in cr.fetchall()]
    if removed or fixed:
        _logger.info("Liber 20.0: canonical views - database copy removed %s, Odoo 20 call fixed in %s", removed, fixed)
