"""Go-live: keep a copy of what the imported 17.0 module owned before the repository version replaces it.

On 17.0 this module ran as a module imported through Apps > Import Module: its views, pages, menus and files lived
only in the database. The update loads the repository version, which rewrites or removes those records. A copy is
kept in table liber_go_live_snapshot (one row per record: model, xml id, the record as JSON) so that any difference
between the two versions can be found and ported. Only the snapshot table is written.
"""
import logging

_logger = logging.getLogger(__name__)
MODULE = "tooling_components_theme"


def migrate(cr, version):
    if not (version or "").startswith("17."):
        return
    cr.execute("""
        CREATE TABLE IF NOT EXISTS liber_go_live_snapshot (
            id serial PRIMARY KEY,
            module varchar NOT NULL,
            model varchar NOT NULL,
            xmlid varchar NOT NULL,
            res_id integer,
            data jsonb,
            module_version varchar,
            snap_date timestamp DEFAULT (now() AT TIME ZONE 'UTC')
        )
    """)
    cr.execute("DELETE FROM liber_go_live_snapshot WHERE module = %s", [MODULE])
    cr.execute("SELECT DISTINCT model FROM ir_model_data WHERE module = %s", [MODULE])
    count = 0
    for (model,) in cr.fetchall():
        table = model.replace(".", "_")
        cr.execute("SELECT to_regclass(%s)", [table])
        if not cr.fetchone()[0]:
            continue
        cr.execute(f"""
            INSERT INTO liber_go_live_snapshot (module, model, xmlid, res_id, data, module_version)
            SELECT d.module, d.model, d.module || '.' || d.name, d.res_id, to_jsonb(t), %s
              FROM ir_model_data d JOIN "{table}" t ON t.id = d.res_id
             WHERE d.module = %s AND d.model = %s
        """, [version, MODULE, model])
        count += cr.rowcount
    _logger.warning("Liber 20.0 go-live: snapshot of %s %s before the update: %s records", MODULE, version, count)
