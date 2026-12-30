"""The PostgreSQL indexes that keep a search fast on large tables. All of them are
optional: without them the same records are found, only slower."""
import hashlib
import logging
import re
import threading
import time

import psycopg2

from odoo import sql_db
from odoo.modules import db
from odoo.tools import SQL
from odoo.tools.sql import make_index_name

from .configured_provider import NOTE_MESSAGE_TYPES, OTHER_AMOUNT_FIELDS

_logger = logging.getLogger(__name__)

SAFE_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*$")
OWN_INDEX = re.compile(r"^enterprise_search_(?:\w+_(?:trgm|amount)|mail_message_note)_idx$")
BUILD_LOCK = "prisma_global_search.indexes"
# How long a build waits for the transactions of others. The next job tries again.
MAX_WAIT = "10min"
NOTE_INDEX = "enterprise_search_mail_message_note_idx"
# Rows from which reading a whole table takes noticeable time.
LARGE_TABLE = 10000

# Fields the ORM compares when a many2one or an attachment is searched by name.
SUPPORTING_COLUMNS = (
    ("res.partner", "complete_name"), ("res.partner", "email"), ("res.partner", "ref"),
    ("res.partner", "vat"), ("res.partner", "company_registry"), ("ir.attachment", "name"),
)


def _enable_trigram_extension(env):
    """Return whether pg_trgm is usable, enabling it when the role may."""
    query = "SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm')"
    env.cr.execute(query)
    if env.cr.fetchone()[0]:
        return True
    try:
        with env.cr.savepoint():
            env.cr.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    except psycopg2.Error as exc:
        _logger.info("Global Search: pg_trgm could not be enabled (%s).", type(exc).__name__)
        return False
    env.registry.has_trigram = db.has_trigram(env.cr)
    return True


def _large_tables(cr):
    """Tables where reading every row is slow, by PostgreSQL's own estimate."""
    cr.execute(
        "SELECT relname FROM pg_class WHERE relkind = 'r' AND reltuples >= %s"
        " AND relnamespace = current_schema()::regnamespace", [LARGE_TABLE])
    return {name for name, in cr.fetchall()}


def _trigram_index_targets(env):
    """{(table, column): field} that contains-searches hit. Of the areas that were
    discovered rather than configured, only large tables are worth an index."""
    names = set(SUPPORTING_COLUMNS)
    if "global.search.field.config" in env:
        large = _large_tables(env.cr)
        for line in env["global.search.field.config"].search([
            ("active", "=", True),
            ("use_in_search", "=", True),
            ("match_mode", "in", ["exact_prefix", "exact_prefix_contains", "prefix_contains", "contains"]),
            ("field_type", "in", ["char", "text"]),
            ("provider_id.active", "=", True),
        ]):
            provider = line.provider_id
            discovered = (provider.preset_key or "").startswith("auto_")
            if discovered and (
                provider.model_name not in env or env[provider.model_name]._table not in large
            ):
                continue
            names.add((provider.model_name, line.field_name))
    targets = {}
    for model_name, field_name in names:
        field = env[model_name]._fields.get(field_name) if model_name in env else None
        if (
            not field or not field.store or field.type not in ("char", "text")
            # Odoo narrows down a translated field with an index only if the field
            # declares one. Otherwise the expression depends on the user's language.
            or (field.translate and field.index != "trigram") or field.company_dependent
        ):
            continue
        table = env[model_name]._table
        if field.inherited or not (SAFE_IDENTIFIER.match(table) and SAFE_IDENTIFIER.match(field_name)):
            continue
        targets[table, field_name] = field
    return targets


def _valid_indexes(cr):
    """{index: (table, definition)}. An index left invalid by an interrupted build
    serves no search, so it counts as missing."""
    cr.execute("""
        SELECT idx.relname, tbl.relname, replace(pg_get_indexdef(idx.oid), chr(34), '')
          FROM pg_index
          JOIN pg_class idx ON idx.oid = pg_index.indexrelid
          JOIN pg_class tbl ON tbl.oid = pg_index.indrelid
         WHERE tbl.relnamespace = current_schema()::regnamespace AND pg_index.indisvalid
    """)
    return {name: (table, definition) for name, table, definition in cr.fetchall()}


def _is_unaccent_indexable(env):
    """An index is used only if it is built on the exact expression the ORM
    searches, which includes unaccent() when Odoo runs with --unaccent."""
    return bool(env.registry.has_unaccent) and db.has_unaccent(env.cr) == db.FunctionStatus.INDEXABLE


def _searches_unaccented(env, field):
    """Whether Odoo compares this field without accents. Phone numbers opt out."""
    return _is_unaccent_indexable(env) and getattr(field, "unaccent", True)


def _searched_expression(env, field):
    """The expression Odoo compares in a contains-search. PostgreSQL uses an index
    only if it is built on exactly this one."""
    expression = SQL.identifier(field.name)
    if field.translate:
        expression = SQL("(jsonb_path_query_array(%s, '$.*')::text)", expression)
    return SQL("unaccent(%s)", expression) if _searches_unaccented(env, field) else expression


def _plain(expression):
    """An expression without the casts, brackets and quotes PostgreSQL adds to it."""
    return re.sub(r'::\w+|[()\s"]', "", expression)


def _is_covered(env, table, field, existing):
    """Whether an index that is not ours serves searches on this field."""
    wanted = _plain(_searched_expression(env, field)._sql_tuple[0])
    for name, (other_table, definition) in existing.items():
        if other_table != table or OWN_INDEX.match(name):
            continue
        # The whole definition, so an index on part of the table does not count.
        found = re.search(r" USING gin \((.*) gin_trgm_ops\)$", definition)
        if found and _plain(found.group(1)) == wanted:
            return True
    return False


def _declared_text_indexes(env, existing):
    """{index: SQL} of Odoo's own text indexes that are missing. Odoo creates them
    only when pg_trgm is there while an app is installed, and never makes up for it."""
    names = set(env["global.search.provider.config"].search([]).mapped("model_name"))
    names.update(model_name for model_name, _field_name in SUPPORTING_COLUMNS)
    missing = {}
    for model_name in names:
        if model_name not in env or not env[model_name]._auto:
            continue
        table = env[model_name]._table
        for field in env[model_name]._fields.values():
            if field.index != "trigram" or not field.store or not field.column_type or field.inherited:
                continue
            name = make_index_name(table, field.name)
            if name not in existing:
                missing[name] = SQL(
                    "%s USING gin ((%s) gin_trgm_ops)", SQL.identifier(table), _searched_expression(env, field))
    return missing


def _text_indexes(env, existing):
    """{index: SQL} for the searched texts that no index of Odoo or of a database
    administrator covers.

    An index of Odoo that was built before unaccent() was enabled has the right name
    but serves no search. Odoo never rebuilds it, so it gets one of ours beside it."""
    expected = {}
    for (table, column), field in sorted(_trigram_index_targets(env).items(), key=lambda item: item[0]):
        if field.index == "trigram" and make_index_name(table, column) not in existing:
            continue  # see _declared_text_indexes
        if _is_covered(env, table, field, existing):
            continue
        identity = "%s.%s%s" % (table, column, ".unaccent" if _searches_unaccented(env, field) else "")
        name = "enterprise_search_%s_trgm_idx" % hashlib.sha1(identity.encode()).hexdigest()[:10]
        expected[name] = SQL(
            "%s USING gin ((%s) gin_trgm_ops)", SQL.identifier(table), _searched_expression(env, field))
    return expected


def _amount_index_targets(env):
    """(table, column) of the amounts that a plain number is compared with."""
    targets = set()
    for provider in env["global.search.provider.config"].search([
        ("active", "=", True), ("preset_key", "not like", "auto_%"),
    ]):
        model_name = provider.model_name
        main = provider.field_ids.filtered(
            lambda line: line.active and line.display_role == "amount")[:1].field_name
        if not main or model_name not in env:
            continue
        table = env[model_name]._table
        for name in (main, *OTHER_AMOUNT_FIELDS):
            field = env[model_name]._fields.get(name)
            if (
                field and field.store and field.column_type and not field.index
                and not field.inherited and not field.company_dependent
                and SAFE_IDENTIFIER.match(table) and SAFE_IDENTIFIER.match(name)
            ):
                targets.add((table, name))
    return targets


def _amount_indexes(env):
    """{index: SQL}. Without them "azure 31750" reads every order."""
    return {
        "enterprise_search_%s_amount_idx" % hashlib.sha1(
            ("%s.%s" % (table, column)).encode()).hexdigest()[:10]:
        SQL("%s (%s)", SQL.identifier(table), SQL.identifier(column))
        for table, column in _amount_index_targets(env)
    }


def _note_indexes(env):
    """{index: SQL} for the text of log notes and messages, the only part of a large
    table that is searched."""
    if "mail.message" not in env:
        return {}
    return {NOTE_INDEX: SQL(
        "mail_message USING gin ((%s) gin_trgm_ops) WHERE message_type IN %s",
        SQL("unaccent(body)" if _is_unaccent_indexable(env) else "body"), NOTE_MESSAGE_TYPES)}


def index_changes(env):
    """({index: SQL} to create, [index] to drop). One catalog query and no lock."""
    has_trigram = _enable_trigram_extension(env)
    existing = _valid_indexes(env.cr)
    wanted = _amount_indexes(env)
    missing = {}
    if has_trigram:
        wanted.update(_text_indexes(env, existing))
        wanted.update(_note_indexes(env))
        missing = _declared_text_indexes(env, existing)
    missing.update({name: definition for name, definition in wanted.items() if name not in existing})
    # Unused indexes still slow down writes. Without pg_trgm there are none on texts.
    unused = [name for name in existing if OWN_INDEX.match(name) and name not in wanted]
    return missing, unused if has_trigram else []


# What the scheduled job of this thread leaves to be built once it has ended.
_queue = threading.local()


def queue_changes(changes):
    _queue.changes = changes


def take_changes():
    changes, _queue.changes = getattr(_queue, "changes", None), None
    return changes


def build_indexes(dbname, missing, unused=()):
    """Build indexes while people keep working. CONCURRENTLY needs a connection
    without a transaction, and waits for every transaction that is older: never call
    this while the caller still has one open on this database."""
    with sql_db.db_connect(dbname).cursor() as cr:
        cr.commit()
        cr.connection.autocommit = True
        try:
            cr.execute("SELECT pg_try_advisory_lock(hashtext(%s))", [BUILD_LOCK])
            if not cr.fetchone()[0]:
                # Another worker, or PostgreSQL still busy for one that was stopped.
                return
            try:
                cr.execute("SELECT set_config('lock_timeout', %s, false)", [MAX_WAIT])
                for name in unused:
                    cr.execute(SQL("DROP INDEX CONCURRENTLY IF EXISTS %s", SQL.identifier(name)))
                for name, definition in missing.items():
                    _build_index(cr, name, definition)
            finally:
                cr.execute("RESET lock_timeout")
                cr.execute("SELECT pg_advisory_unlock(hashtext(%s))", [BUILD_LOCK])
        finally:
            # The connection goes back to the pool.
            cr.connection.autocommit = False


def _build_index(cr, name, definition):
    cr.execute(
        "SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(quote_ident(%s))", [name])
    found = cr.fetchone()
    if found and found[0]:
        return
    drop = SQL("DROP INDEX CONCURRENTLY IF EXISTS %s", SQL.identifier(name))
    started = time.monotonic()
    try:
        if found:
            cr.execute(drop)
        cr.execute(SQL("CREATE INDEX CONCURRENTLY %s ON %s", SQL.identifier(name), definition))
        _logger.info("Global Search: index %s built in %.1f s.", name, time.monotonic() - started)
    except psycopg2.errors.LockNotAvailable:
        cr.execute(drop)
        raise
    except psycopg2.Error as exc:
        # Searches work without it, only slower.
        _logger.warning("Global Search: index %s skipped (%s).", name, type(exc).__name__)
        cr.execute(drop)


def check_text_search_support(env):
    """Say at installation why searches on large tables may stay slow."""
    if not _enable_trigram_extension(env):
        _logger.warning(
            "Global Search: pg_trgm is unavailable. Search works, but contains "
            "matches scan whole tables. Ask a database administrator to run "
            "CREATE EXTENSION pg_trgm.",
        )
    elif env.registry.has_unaccent and not _is_unaccent_indexable(env):
        _logger.warning(
            "Global Search: unaccent() is not IMMUTABLE, so indexes cannot be used for searches.")


def drop_indexes(env):
    """Remove every index this module made, also one whose build was interrupted."""
    env.cr.execute(
        "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() AND indexname LIKE %s",
        [r"enterprise\_search\_%"])
    for (name,) in env.cr.fetchall():
        if OWN_INDEX.match(name):
            env.cr.execute(SQL("DROP INDEX IF EXISTS %s", SQL.identifier(name)))
