"""Park this module's inheriting views before the new archs load (normally already done by
liber_holdings_theme, which is updated first; repeated here in case this module is updated alone)."""


def migrate(cr, version):
    # 17.0 installed this module through Apps > Import Module (data only, never updated by -u, Python not
    # loaded). From Odoo 20 it ships as code in the repository: make it a regular module.
    cr.execute("UPDATE ir_module_module SET imported = false WHERE name = %s AND imported", ['tooling_components_theme'])
    if not (version and version.startswith('17.')):
        return
    cr.execute("""CREATE TABLE IF NOT EXISTS liber_v20_parked_view (view_id integer PRIMARY KEY, module varchar NOT NULL)""")
    cr.execute("""
        INSERT INTO liber_v20_parked_view (view_id, module)
             SELECT v.id, d.module FROM ir_ui_view v
               JOIN ir_model_data d ON d.res_id = v.id AND d.model = 'ir.ui.view'
              WHERE d.module = 'tooling_components_theme' AND v.inherit_id IS NOT NULL AND v.active
        ON CONFLICT (view_id) DO NOTHING
    """)
    cr.execute("UPDATE ir_ui_view SET active = false WHERE id IN (SELECT view_id FROM liber_v20_parked_view WHERE module = 'tooling_components_theme')")
