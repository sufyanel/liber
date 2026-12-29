"""20.0.1.1.0: the module no longer runs scripts on every update (one-time 17.0 set-up steps, translation and
variant-document scripts). Translations ship in i18n/es_MX.po; the variant document views moved to
liber_studio_customizations. The four "Translate to Spanish" entries, created by a script until now, become module
records: the existing ones are adopted (same ids, no duplicate entries in the Action menu)."""

ACTIONS = [
    ('action_translate_es_product', 'Translate to Spanish', 'product.template'),
    ('action_translate_es_product_all', 'Translate ALL to Spanish', 'product.template'),
    ('action_translate_es_blog', 'Translate to Spanish', 'blog.post'),
    ('action_translate_es_blog_all', 'Translate ALL to Spanish', 'blog.post'),
]


def migrate(cr, version):
    for xmlid, name, model in ACTIONS:
        cr.execute("SELECT 1 FROM ir_model_data WHERE module = 'rbc_industrial_theme' AND name = %s", [xmlid])
        if cr.fetchone():
            continue
        cr.execute("""SELECT s.id FROM ir_act_server s JOIN ir_model m ON m.id = s.model_id
                       WHERE s.name->>'en_US' = %s AND m.model = %s
                         AND NOT EXISTS (SELECT 1 FROM ir_model_data d WHERE d.model = 'ir.actions.server' AND d.res_id = s.id)
                       ORDER BY s.id""", [name, model])
        ids = [r[0] for r in cr.fetchall()]
        if not ids:
            continue
        cr.execute("""INSERT INTO ir_model_data (module, name, model, res_id, noupdate, create_date, write_date)
                      VALUES ('rbc_industrial_theme', %s, 'ir.actions.server', %s, false,
                              now() at time zone 'UTC', now() at time zone 'UTC')""", [xmlid, ids[0]])
        if ids[1:]:
            cr.execute("DELETE FROM ir_act_server WHERE id IN %s", [tuple(ids[1:])])
