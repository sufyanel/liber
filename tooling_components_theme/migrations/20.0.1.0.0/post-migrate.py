"""Turn this module's parked views back on (see pre-migrate). Odoo validates each view as it is
re-activated, so a view that still does not fit Odoo 20 fails here instead of breaking a web page."""
from odoo import api, SUPERUSER_ID

MODULE = 'tooling_components_theme'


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


def migrate(cr, version):
    if version and version.startswith('17.'):
        unpark(cr, MODULE)
