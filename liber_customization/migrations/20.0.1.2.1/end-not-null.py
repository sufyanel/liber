"""Align the database with Odoo 20: add the NOT NULL constraints Odoo expects on required fields.

Odoo's upgrade left a few required columns without their NOT NULL constraint (Odoo then logs
"Missing not-null constraint on ..." at every start and every update, which Odoo.sh reports as a
build warning). Odoo only adds such a constraint when the field's own module is updated. This
end script does the same for every required stored field: empty values are filled with the
field's default (only when the field has one) and the constraint is added. A column that still
has empty values and no default is left as it is and listed in the log.
"""
import logging

from odoo import SUPERUSER_ID, api
from odoo.tools import sql

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("""
        SELECT c.relname, a.attname FROM pg_attribute a JOIN pg_class c ON a.attrelid = c.oid
         WHERE c.relnamespace = current_schema::regnamespace AND a.attnotnull AND a.attnum > 0
    """)
    not_null = set(cr.fetchall())
    fixed, skipped = [], []
    for model_name, Model in env.registry.items():
        if not Model._auto or Model._abstract:
            continue
        table = Model._table
        for name, field in Model._fields.items():
            if name == 'id' or not (field.required and field.store and field.column_type):
                continue
            if (table, name) in not_null or not sql.column_exists(cr, table, name):
                continue
            cr.execute(f'SELECT count(*) FROM "{table}" WHERE "{name}" IS NULL')
            if cr.fetchone()[0]:
                try:
                    default = env[model_name].default_get([name]).get(name)
                except Exception:  # noqa: BLE001 - a default that cannot be computed here is simply not used
                    default = None
                if default is None or (default is False and field.type != 'boolean'):
                    skipped.append(f"{model_name}.{name}")
                    continue
                value = field.convert_to_column(default, env[model_name])
                cr.execute(f'UPDATE "{table}" SET "{name}" = %s WHERE "{name}" IS NULL', [value])
            try:
                with cr.savepoint():
                    cr.execute(f'ALTER TABLE "{table}" ALTER COLUMN "{name}" SET NOT NULL')
                fixed.append(f"{model_name}.{name}")
            except Exception:  # noqa: BLE001
                skipped.append(f"{model_name}.{name}")
    if fixed:
        _logger.info("Liber 20.0: NOT NULL constraint added on %s", ", ".join(sorted(fixed)))
    if skipped:
        _logger.info("Liber 20.0: required fields left without NOT NULL (empty values, no default): %s",
                     ", ".join(sorted(skipped)))
