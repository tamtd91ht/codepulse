"""DocStudio's source library (docs/specs/35 §10): the tree of modules and functions, sources
with versions; the tree starts from each dự án's current knowledge.

Revision ID: 52b106e3ad5c
Revises: 373172e2a8d8
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "52b106e3ad5c"
down_revision: str | None = "373172e2a8d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The nodes of one level, from the newest version of each dự án. The shared parts (the module
# "Chung toàn dự án", a module's function "Chung") are not nodes.
NODES = """
    INSERT INTO biz_nodes (business_project_id, parent_id, kind, name, key)
    SELECT DISTINCT ON (v.business_project_id, i.item ->> 'key')
        v.business_project_id, {parent}, '{kind}', i.item ->> 'title', i.item ->> 'key'
    FROM biz_versions v
    CROSS JOIN LATERAL jsonb_array_elements(v.items) AS i(item)
    {join}
    WHERE v.number = (
            SELECT max(w.number) FROM biz_versions w
            WHERE w.business_project_id = v.business_project_id
        )
        AND i.item ->> 'kind' = '{kind}'
        AND split_part(i.item ->> 'key', '/', 1) <> 'chung-toan-du-an'
        AND split_part(i.item ->> 'key', '/', 2) <> 'chung'
"""

STATEMENTS = (
    """
    CREATE TABLE biz_nodes (
        id SERIAL NOT NULL,
        business_project_id INTEGER NOT NULL,
        parent_id INTEGER,
        kind VARCHAR NOT NULL,
        name VARCHAR NOT NULL,
        key VARCHAR NOT NULL,
        created_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_nodes PRIMARY KEY (id),
        CONSTRAINT uq_biz_nodes_business_project_id_key UNIQUE (business_project_id, key),
        CONSTRAINT ck_biz_nodes_kind CHECK (kind IN ('module','function')),
        CONSTRAINT fk_biz_nodes_business_project_id_business_projects
            FOREIGN KEY(business_project_id) REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_nodes_parent_id_biz_nodes
            FOREIGN KEY(parent_id) REFERENCES biz_nodes (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_nodes_created_by_users
            FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_biz_nodes_parent_id ON biz_nodes (parent_id)",
    """
    CREATE TABLE biz_sources (
        id SERIAL NOT NULL,
        business_project_id INTEGER NOT NULL,
        place VARCHAR NOT NULL,
        node_id INTEGER,
        type VARCHAR NOT NULL,
        name VARCHAR NOT NULL,
        note VARCHAR,
        suggestion JSONB,
        watch BOOLEAN DEFAULT false NOT NULL,
        watched_at TIMESTAMP WITH TIME ZONE,
        changed_at TIMESTAMP WITH TIME ZONE,
        deleted_at TIMESTAMP WITH TIME ZONE,
        created_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_sources PRIMARY KEY (id),
        CONSTRAINT ck_biz_sources_place CHECK (place IN ('inbox','common','node')),
        CONSTRAINT ck_biz_sources_type
            CHECK (type IN ('doc','mockup','ui','code','web','image')),
        CONSTRAINT ck_biz_sources_node CHECK ((place = 'node') = (node_id IS NOT NULL)),
        CONSTRAINT fk_biz_sources_business_project_id_business_projects
            FOREIGN KEY(business_project_id) REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_sources_node_id_biz_nodes
            FOREIGN KEY(node_id) REFERENCES biz_nodes (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_sources_created_by_users
            FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_biz_sources_bp_id ON biz_sources (business_project_id, id)",
    "CREATE INDEX ix_biz_sources_node_id ON biz_sources (node_id)",
    """
    CREATE TABLE biz_source_versions (
        id SERIAL NOT NULL,
        source_id INTEGER NOT NULL,
        number INTEGER NOT NULL,
        state VARCHAR NOT NULL,
        meta JSONB DEFAULT '{}' NOT NULL,
        text VARCHAR,
        data BYTEA,
        chars INTEGER DEFAULT '0' NOT NULL,
        digest VARCHAR,
        error VARCHAR,
        import_id BIGINT,
        kb_version INTEGER,
        created_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_source_versions PRIMARY KEY (id),
        CONSTRAINT uq_biz_source_versions_source_id_number UNIQUE (source_id, number),
        CONSTRAINT ck_biz_source_versions_state CHECK (state IN ('queued','ready','failed')),
        CONSTRAINT fk_biz_source_versions_source_id_biz_sources
            FOREIGN KEY(source_id) REFERENCES biz_sources (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_source_versions_import_id_biz_imports
            FOREIGN KEY(import_id) REFERENCES biz_imports (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_source_versions_created_by_users
            FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_biz_source_versions_import_id ON biz_source_versions (import_id)",
    "ALTER TABLE biz_imports ADD COLUMN place VARCHAR",
    "ALTER TABLE biz_imports ADD COLUMN node_id INTEGER",
    "ALTER TABLE biz_imports ADD CONSTRAINT fk_biz_imports_node_id_biz_nodes "
    "FOREIGN KEY(node_id) REFERENCES biz_nodes (id) ON DELETE SET NULL",
    NODES.format(kind="module", parent="NULL::int", join=""),
    NODES.format(
        kind="function",
        parent="p.id",
        join="JOIN biz_nodes p ON p.business_project_id = v.business_project_id "
        "AND p.key = split_part(i.item ->> 'key', '/', 1)",
    ),
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    op.execute("ALTER TABLE biz_imports DROP COLUMN node_id, DROP COLUMN place")
    op.drop_table("biz_source_versions")
    op.drop_table("biz_sources")
    op.drop_table("biz_nodes")
