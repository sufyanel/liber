"""Align the database with Odoo 20: create the AI embedding table when it is missing.

A database prepared without the pgvector extension has the `ai` app installed but no
`ai_embedding` table. Odoo never recreates it on its own (the registry only calls `init()`
for missing tables), so every update logs "Model ai.embedding has no table" and Odoo.sh marks
the build as failed. This script runs before the module's models are set up, so the table
exists before Odoo checks for it. It is the table Odoo's own upgrade creates (same columns,
indexes and keys); it is created empty, only when `ai` is installed, the table is missing
and the vector extension is available. Present in every Liber module so that whichever
module is updated first creates it.
"""
import logging

_logger = logging.getLogger(__name__)

DDL = """
CREATE TABLE ai_embedding (
    id serial PRIMARY KEY,
    sequence integer,
    create_uid integer REFERENCES res_users(id) ON DELETE SET NULL,
    write_uid integer REFERENCES res_users(id) ON DELETE SET NULL,
    embedding_model varchar,
    content text NOT NULL,
    has_embedding_generation_failed boolean,
    create_date timestamp without time zone,
    write_date timestamp without time zone,
    embedding_vector vector(1536),
    res_model varchar NOT NULL,
    res_id integer NOT NULL,
    embedding_error varchar
);
CREATE INDEX ai_embedding__res_id_index ON ai_embedding (res_id);
CREATE INDEX ai_embedding_embedding_vector_idx ON ai_embedding USING hnsw (embedding_vector vector_cosine_ops);
COMMENT ON TABLE ai_embedding IS 'Attachment Chunks Embedding';
"""


def migrate(cr, version):
    cr.execute("""
        SELECT to_regclass('ai_embedding') IS NOT NULL,
               EXISTS (SELECT 1 FROM ir_module_module WHERE name = 'ai' AND state IN ('installed', 'to upgrade')),
               EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')
    """)
    table_exists, ai_installed, has_vector = cr.fetchone()
    if table_exists or not ai_installed:
        return
    if not has_vector:
        _logger.warning("Liber 20.0: the AI app is installed but the database has no vector extension; "
                        "the ai_embedding table cannot be created")
        return
    cr.execute(DDL)
    _logger.info("Liber 20.0: created the missing ai_embedding table (AI app)")
