"""DocStudio (docs/specs/35): versioned business knowledge, imports, generated documents (BRD,
SRS, test cases, automation scripts), their comments, BRD / SRS templates, automation repos.

Revision ID: e7b9d1f3a5c8
Revises: d6a8c0e2f4b5
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7b9d1f3a5c8"
down_revision: str | None = "d6a8c0e2f4b5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The DDL of the models as written on this day (app/models/docstudio.py), frozen here.
STATEMENTS = (
    """
    CREATE TABLE biz_imports (
        id BIGSERIAL NOT NULL,
        business_project_id INTEGER NOT NULL,
        status VARCHAR DEFAULT 'queued' NOT NULL,
        input JSONB NOT NULL,
        sources JSONB,
        items JSONB,
        summary VARCHAR,
        warnings JSONB,
        base_version INTEGER,
        applied_version INTEGER,
        error VARCHAR,
        model VARCHAR,
        cost_usd NUMERIC(10, 4),
        requested_by INTEGER,
        requested_at TIMESTAMP WITH TIME ZONE NOT NULL,
        started_at TIMESTAMP WITH TIME ZONE,
        finished_at TIMESTAMP WITH TIME ZONE,
        submitted_by INTEGER,
        submitted_at TIMESTAMP WITH TIME ZONE,
        decided_by INTEGER,
        decided_at TIMESTAMP WITH TIME ZONE,
        decision_note VARCHAR,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_imports PRIMARY KEY (id),
        CONSTRAINT ck_biz_imports_status
            CHECK (status IN ('queued','fetching','writing','ready','review','applied'
                ,'returned','failed','discarded')),
        CONSTRAINT fk_biz_imports_business_project_id_business_projects
            FOREIGN KEY(business_project_id)
                REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_imports_requested_by_users FOREIGN KEY(requested_by)
            REFERENCES users (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_imports_submitted_by_users FOREIGN KEY(submitted_by)
            REFERENCES users (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_imports_decided_by_users FOREIGN KEY(decided_by)
            REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    """
    CREATE INDEX ix_biz_imports_bp_id ON biz_imports (business_project_id, id)
    """,
    """
    CREATE TABLE biz_versions (
        id BIGSERIAL NOT NULL,
        business_project_id INTEGER NOT NULL,
        number INTEGER NOT NULL,
        items JSONB NOT NULL,
        item_count INTEGER DEFAULT '0' NOT NULL,
        note VARCHAR,
        import_id BIGINT,
        rollback_of INTEGER,
        created_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_versions PRIMARY KEY (id),
        CONSTRAINT uq_biz_versions_business_project_id_number UNIQUE (business_project_id,
            number),
        CONSTRAINT fk_biz_versions_business_project_id_business_projects
            FOREIGN KEY(business_project_id)
                REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_versions_import_id_biz_imports FOREIGN KEY(import_id)
            REFERENCES biz_imports (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_versions_created_by_users FOREIGN KEY(created_by)
            REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    """
    CREATE INDEX ix_biz_versions_business_project_id ON biz_versions (business_project_id)
    """,
    """
    CREATE TABLE biz_automation_targets (
        id SERIAL NOT NULL,
        business_project_id INTEGER NOT NULL,
        project_id INTEGER NOT NULL,
        name VARCHAR NOT NULL,
        framework VARCHAR NOT NULL,
        command VARCHAR NOT NULL,
        command_source VARCHAR DEFAULT 'shared' NOT NULL,
        target_branch VARCHAR NOT NULL,
        folder VARCHAR NOT NULL,
        created_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_automation_targets PRIMARY KEY (id),
        CONSTRAINT ck_biz_automation_targets_framework
            CHECK (framework IN ('selenium_testng','playwright_ts','appium_wdio')),
        CONSTRAINT ck_biz_automation_targets_command_source
            CHECK (command_source IN ('repo','shared')),
        CONSTRAINT fk_biz_automation_targets_business_project_id_business_projects
            FOREIGN KEY(business_project_id)
                REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_automation_targets_project_id_projects
            FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_automation_targets_created_by_users
            FOREIGN KEY(created_by) REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    """
    CREATE INDEX ix_biz_automation_targets_business_project_id
        ON biz_automation_targets (business_project_id)
    """,
    """
    CREATE TABLE biz_docs (
        id BIGSERIAL NOT NULL,
        business_project_id INTEGER NOT NULL,
        kind VARCHAR NOT NULL,
        title VARCHAR NOT NULL,
        status VARCHAR DEFAULT 'queued' NOT NULL,
        scope JSONB DEFAULT '[]' NOT NULL,
        parent_id BIGINT,
        instruction VARCHAR,
        target_id INTEGER,
        body VARCHAR,
        result JSONB,
        warnings JSONB,
        refs JSONB DEFAULT '{}' NOT NULL,
        base_version INTEGER,
        error VARCHAR,
        model VARCHAR,
        cost_usd NUMERIC(10, 4),
        command_run_id INTEGER,
        suite_id INTEGER,
        case_ids JSONB DEFAULT '[]' NOT NULL,
        mr_url VARCHAR,
        mr_branch VARCHAR,
        requested_by INTEGER,
        requested_at TIMESTAMP WITH TIME ZONE NOT NULL,
        started_at TIMESTAMP WITH TIME ZONE,
        finished_at TIMESTAMP WITH TIME ZONE,
        edited_by INTEGER,
        approved_by INTEGER,
        approved_at TIMESTAMP WITH TIME ZONE,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_docs PRIMARY KEY (id),
        CONSTRAINT ck_biz_docs_kind CHECK (kind IN ('brd','srs','testcases','automation')),
        CONSTRAINT ck_biz_docs_status
            CHECK (status IN ('queued','writing','running','draft','approved','failed'
                ,'discarded')),
        CONSTRAINT fk_biz_docs_business_project_id_business_projects
            FOREIGN KEY(business_project_id)
                REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_docs_parent_id_biz_docs FOREIGN KEY(parent_id)
            REFERENCES biz_docs (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_docs_target_id_biz_automation_targets
            FOREIGN KEY(target_id) REFERENCES biz_automation_targets (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_docs_command_run_id_command_runs
            FOREIGN KEY(command_run_id) REFERENCES command_runs (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_docs_suite_id_test_suites FOREIGN KEY(suite_id)
            REFERENCES test_suites (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_docs_requested_by_users FOREIGN KEY(requested_by)
            REFERENCES users (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_docs_edited_by_users FOREIGN KEY(edited_by)
            REFERENCES users (id) ON DELETE SET NULL,
        CONSTRAINT fk_biz_docs_approved_by_users FOREIGN KEY(approved_by)
            REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    """
    CREATE INDEX ix_biz_docs_bp_id ON biz_docs (business_project_id, id)
    """,
    """
    CREATE TABLE biz_doc_comments (
        id BIGSERIAL NOT NULL,
        doc_id BIGINT NOT NULL,
        user_id INTEGER,
        body VARCHAR NOT NULL,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_doc_comments PRIMARY KEY (id),
        CONSTRAINT fk_biz_doc_comments_doc_id_biz_docs FOREIGN KEY(doc_id)
            REFERENCES biz_docs (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_doc_comments_user_id_users FOREIGN KEY(user_id)
            REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    """
    CREATE INDEX ix_biz_doc_comments_doc_id ON biz_doc_comments (doc_id)
    """,
    """
    CREATE TABLE biz_templates (
        id SERIAL NOT NULL,
        kind VARCHAR NOT NULL,
        business_project_id INTEGER,
        body VARCHAR NOT NULL,
        updated_by INTEGER,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
        CONSTRAINT pk_biz_templates PRIMARY KEY (id),
        CONSTRAINT ck_biz_templates_kind CHECK (kind IN ('brd','srs')),
        CONSTRAINT fk_biz_templates_business_project_id_business_projects
            FOREIGN KEY(business_project_id)
                REFERENCES business_projects (id) ON DELETE CASCADE,
        CONSTRAINT fk_biz_templates_updated_by_users FOREIGN KEY(updated_by)
            REFERENCES users (id) ON DELETE SET NULL
    )
    """,
    """
    CREATE UNIQUE INDEX uq_biz_templates_project ON biz_templates (kind,
        business_project_id) WHERE business_project_id IS NOT NULL
    """,
    """
    CREATE UNIQUE INDEX uq_biz_templates_shared ON biz_templates (kind)
        WHERE business_project_id IS NULL
    """,
)
TABLES = (
    "biz_templates",
    "biz_doc_comments",
    "biz_docs",
    "biz_automation_targets",
    "biz_versions",
    "biz_imports",
)


# The built-in sets as this revision leaves them (a literal copy, tests/permissions/test_catalog).
BUILTIN: dict[str, dict[str, str]] = {
    "member": {
        "overview.view": "flag",
        "evaluation.view": "own",
        "report.member": "own",
        "report.mcp": "own",
        "report.export": "flag",
        "metrics.person": "own",
        "review.view": "own",
        "review.request": "own",
        "metrics.team": "own",
        "finding.close_request": "own",
        "dispute.raise": "own",
        "evidence.view": "own",
        "evidence.edit_self": "own",
        "dpi.view": "own",
        "dpi.self": "own",
        "dpi.dispute": "own",
        "knowledge.view": "flag",
        "telegram.self": "flag",
        "docs.view": "flag",
        "tests.view": "flag",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "own",
        "tasks.assign": "own",
        "tasks.transition": "own",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "own",
        "tasks.link": "own",
        "feedback.submit": "flag",
        "presence.view": "own",
        "jira.view": "flag",
        "mcp.self": "flag",
        "tasks.export": "all",
        "tests.export": "all",
    },
    "lead": {
        "insights.view": "flag",
        "members.view": "flag",
        "evaluation.view": "team",
        "report.member": "team",
        "report.mcp": "team",
        "report.export": "flag",
        "metrics.person": "team",
        "metrics.team": "team",
        "review.view": "team",
        "finding.close_decide": "team",
        "dispute.decide": "team",
        "dispute.ai_check": "team",
        "evidence.view": "team",
        "evidence.lead": "team",
        "dpi.view": "team",
        "dpi.assess": "team",
        "dpi.defects": "team",
        "tasks.edit": "team",
        "tasks.assign": "team",
        "tasks.transition": "team",
        "tasks.worklog": "team",
        "tasks.link": "team",
        "tasks.moderate": "team",
        "tests.run": "team",
        "presence.view": "team",
    },
    "manager": {
        "insights.view": "flag",
        "members.view": "flag",
        "metrics.team": "team",
        "finding.close_decide": "team",
        "finding.lower_far": "team",
        "assistant.use": "flag",
        "dpi.distribution": "team",
        "presence.view": "team",
    },
    "project_manager": {
        "insights.view": "flag",
        "members.view": "flag",
        "evaluation.view": "project",
        "report.member": "project",
        "report.mcp": "project",
        "report.export": "flag",
        "review.view": "project",
        "review.request": "project",
        "review.rerun": "project",
        "review.author": "project",
        "knowledge.edit": "project",
        "criteria.assign": "project",
        "dpi.view": "project",
        "dpi.defects": "project",
        "jira.sync": "project",
        "docs.archive": "project",
        "docs.view": "flag",
        "docs.edit": "project",
        "docstudio.use": "project",
        "docstudio.approve": "project",
        "tests.view": "flag",
        "tests.edit": "project",
        "tests.delete": "project",
        "tests.approve": "project",
        "tests.run": "project",
        "tests.manage": "project",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "project",
        "tasks.assign": "project",
        "tasks.transition": "project",
        "tasks.delete": "project",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "project",
        "tasks.link": "project",
        "tasks.moderate": "project",
        "tasks.sprint": "project",
        "tasks.manage": "project",
    },
    "manage_all": {
        "insights.view": "flag",
        "members.view": "flag",
        "evaluation.view": "all",
        "report.member": "all",
        "report.mcp": "all",
        "report.export": "flag",
        "review.view": "all",
        "review.request": "all",
        "review.rerun": "all",
        "review.author": "all",
        "knowledge.edit": "all",
        "criteria.assign": "all",
        "dpi.view": "all",
        "dpi.distribution": "all",
        "dpi.calibrate": "all",
        "dpi.defects": "all",
        "jira.sync": "all",
        "docs.archive": "all",
        "docs.view": "flag",
        "docs.edit": "all",
        "docstudio.use": "all",
        "docstudio.approve": "all",
        "tests.view": "flag",
        "tests.edit": "all",
        "tests.delete": "all",
        "tests.approve": "all",
        "tests.run": "all",
        "tests.manage": "all",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "all",
        "tasks.assign": "all",
        "tasks.transition": "all",
        "tasks.delete": "all",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "all",
        "tasks.link": "all",
        "tasks.moderate": "all",
        "tasks.sprint": "all",
        "tasks.manage": "all",
    },
    "project_admin": {
        "project.setup": "project",
        "project.criteria": "project",
        "project.permissions": "project",
        "project.members": "project",
    },
    "tester": {
        "overview.view": "flag",
        "tests.view": "flag",
        "tests.edit": "all",
        "tests.run": "all",
        "tasks.view": "flag",
        "tasks.create": "flag",
        "tasks.edit": "own",
        "tasks.assign": "own",
        "tasks.transition": "own",
        "tasks.comment": "flag",
        "tasks.attach": "flag",
        "tasks.worklog": "own",
        "tasks.link": "own",
        "docs.view": "flag",
        "docstudio.use": "all",
    },
}

# docs/specs/35 §2: what the built-in sets get (role, permission, scope).
GIVEN: tuple[tuple[str, str, str], ...] = (
    ("tester", "docstudio.use", "all"),
    ("project_manager", "docstudio.use", "project"),
    ("project_manager", "docstudio.approve", "project"),
    ("manage_all", "docstudio.use", "all"),
    ("manage_all", "docstudio.approve", "all"),
)
NEW_KEYS = ("docstudio.use", "docstudio.approve", "docstudio.config")


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)
    give = sa.text(
        "INSERT INTO permission_set_items (set_id, permission, scope) "
        "SELECT id, :permission, :scope FROM permission_sets "
        "WHERE auto_role = :role ON CONFLICT DO NOTHING"
    )
    for role, permission, scope in GIVEN:
        op.get_bind().execute(give, {"role": role, "permission": permission, "scope": scope})


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM permission_set_items WHERE permission = ANY(:keys)"),
        {"keys": list(NEW_KEYS)},
    )
    for table in TABLES:
        op.drop_table(table)
