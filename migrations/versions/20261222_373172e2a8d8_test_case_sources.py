"""What an AI test case was written from (docs/specs/30 §16); the cases DocStudio pushed before
get theirs from the document that wrote them.

Revision ID: 373172e2a8d8
Revises: ffebf49b0943
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "373172e2a8d8"
down_revision: str | None = "ffebf49b0943"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STATEMENTS = (
    """
    CREATE TABLE test_case_sources (
        id BIGSERIAL NOT NULL,
        case_id INTEGER NOT NULL,
        kind VARCHAR NOT NULL,
        business_project_id INTEGER NOT NULL,
        run_id INTEGER,
        biz_doc_id BIGINT,
        document_id INTEGER,
        item_key VARCHAR,
        sections JSONB DEFAULT '[]' NOT NULL,
        title VARCHAR NOT NULL,
        digest VARCHAR,
        version INTEGER,
        certain BOOLEAN DEFAULT true NOT NULL,
        checked_at TIMESTAMP WITH TIME ZONE,
        checked_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_test_case_sources PRIMARY KEY (id),
        CONSTRAINT ck_test_case_sources_kind CHECK (kind IN ('biz_doc', 'kb', 'document')),
        CONSTRAINT fk_test_case_sources_case_id_test_cases
            FOREIGN KEY(case_id) REFERENCES test_cases (id) ON DELETE CASCADE,
        CONSTRAINT fk_test_case_sources_business_project_id_business_projects
            FOREIGN KEY(business_project_id) REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_test_case_sources_run_id_test_ai_runs
            FOREIGN KEY(run_id) REFERENCES test_ai_runs (id) ON DELETE SET NULL,
        CONSTRAINT fk_test_case_sources_biz_doc_id_biz_docs
            FOREIGN KEY(biz_doc_id) REFERENCES biz_docs (id) ON DELETE SET NULL,
        CONSTRAINT fk_test_case_sources_document_id_project_documents
            FOREIGN KEY(document_id) REFERENCES project_documents (id) ON DELETE SET NULL,
        CONSTRAINT fk_test_case_sources_checked_by_users
            FOREIGN KEY(checked_by) REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    "CREATE INDEX ix_test_case_sources_case_id ON test_case_sources (case_id)",
    "CREATE INDEX ix_test_case_sources_business_project_id "
    "ON test_case_sources (business_project_id)",
    "CREATE INDEX ix_test_case_sources_run_id ON test_case_sources (run_id)",
    "CREATE INDEX ix_test_case_sources_biz_doc_id ON test_case_sources (biz_doc_id)",
    "CREATE INDEX ix_test_case_sources_document_id ON test_case_sources (document_id)",
    # The document each pushed case came from.
    """
    INSERT INTO test_case_sources (case_id, kind, business_project_id, biz_doc_id, title, version)
    SELECT c.id, 'biz_doc', d.business_project_id, d.id, left(d.title, 300), d.base_version
    FROM biz_docs d
    CROSS JOIN LATERAL jsonb_array_elements_text(d.case_ids) AS pushed(case_id)
    JOIN test_cases c ON c.id = pushed.case_id::int
    WHERE d.kind = 'testcases'
    """,
    # And the business items it tests. The n-th case pushed was the document's n-th case; the
    # code it was pushed with must still agree, for the document may have been edited since
    # (then only the document is kept). Titles come from the version the document was made from.
    """
    INSERT INTO test_case_sources
        (case_id, kind, business_project_id, item_key, title, digest, version)
    SELECT DISTINCT c.id, 'kb', d.business_project_id, r.key,
        left(COALESCE((
            SELECT i.item ->> 'title'
            FROM biz_versions v, jsonb_array_elements(v.items) AS i(item)
            WHERE v.business_project_id = d.business_project_id
                AND v.number = d.base_version AND i.item ->> 'key' = r.key
            LIMIT 1
        ), r.key), 300),
        d.refs ->> r.key, d.base_version
    FROM biz_docs d
    CROSS JOIN LATERAL jsonb_array_elements_text(d.case_ids) WITH ORDINALITY AS pushed(case_id, n)
    JOIN test_cases c ON c.id = pushed.case_id::int
    CROSS JOIN LATERAL jsonb_array_elements_text(
        COALESCE(d.result -> 'cases' -> (pushed.n - 1)::int -> 'refs', '[]'::jsonb)
    ) AS r(key)
    WHERE d.kind = 'testcases'
        AND jsonb_array_length(d.case_ids) = jsonb_array_length(d.result -> 'cases')
        AND c.code = 'TC-' || (d.result -> 'cases' -> (pushed.n - 1)::int ->> 'id')
        AND d.refs ? r.key
    """,
)


def upgrade() -> None:
    for statement in STATEMENTS:
        # exec_driver_sql: the statements hold ":" and "?" that are SQL, not parameters.
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    op.drop_table("test_case_sources")
