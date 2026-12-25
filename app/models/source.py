from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin

# Project.review_branch value meaning "every branch" (docs/specs/17 §Nhánh review).
ALL_BRANCHES = "*"


class Connection(TimestampMixin, Base):
    __tablename__ = "connections"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str]
    kind: Mapped[str] = mapped_column(server_default="gitlab")
    base_url: Mapped[str]
    token_encrypted: Mapped[str]
    webhook_secret_encrypted: Mapped[str | None]


class BusinessProject(TimestampMixin, Base):
    """A "dự án" defined by admins; it groups repos, possibly from several GitLab groups."""

    __tablename__ = "business_projects"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(unique=True)
    description: Mapped[str | None]
    # Team rules (markdown) put into every review prompt of this dự án (docs/specs/17).
    review_rules: Mapped[str | None]
    # Days an open critical / high finding of this dự án may stay open (docs/specs/36 §4);
    # None: the settings' defaults.
    due_days_critical: Mapped[int | None]
    due_days_high: Mapped[int | None]
    # The dự án's own severity rules, enforced in code after the model answers
    # (app/review/severity_rules.py): a list of {id, paths, categories, lower_to, reason}.
    severity_rules: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # docs/specs/37 §6: declared system facts, a list of {key, value, source}
    # (app/review/facts.py): one source of truth for the review and the analyses.
    review_facts: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # docs/specs/37 §5: the repo of this dự án that holds its documents and ADRs; the checks
    # that follow a review always open it beside the finding's repo.
    docs_project_id: Mapped[int | None] = mapped_column(
        ForeignKey(
            "projects.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_business_projects_docs_project_id_projects",
        )
    )
    # Optional shared .claude repo (skills, agents, rules, CLAUDE.md for every repo of the dự án;
    # outside the spec, requested by the user, see PROGRESS.md). Read by the deep review at
    # `claude_repo_ref` (NULL = its default branch). `claude_repo_include`: extra globs,
    # relative to the .claude folder, of files to load besides the review-named ones.
    claude_repo_connection_id: Mapped[int | None] = mapped_column(
        ForeignKey("connections.id", ondelete="SET NULL")
    )
    claude_repo_external_id: Mapped[int | None] = mapped_column(BigInteger)
    claude_repo_path: Mapped[str | None]
    claude_repo_ref: Mapped[str | None] = mapped_column(String(255))
    claude_repo_include: Mapped[str | None]


class ProjectGrant(TimestampMixin, Base):
    """A person's access to a dự án (outside the spec, requested by the user 2026-10-28; see
    docs/specs/09 "Phân quyền"): "view" shows it, "manage" also lets them request and re-run
    reviews and edit its review premises. ADMIN_EMAILS admins need no grant."""

    __tablename__ = "project_grants"
    __table_args__ = (
        CheckConstraint("role IN ('view','manage')", name="role"),
        CheckConstraint(
            "admin_role IS NULL OR (admin_role IN ('lead','manager') AND role = 'manage')",
            name="admin_role",
        ),
    )

    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str]
    # docs/specs/21 §10: the dự án's Lead or Manager (a "manage" grant only). Either one sets the
    # dự án up (repos, .claude repo, rule files, review rules); the Manager also decides who
    # sees it and names its Leads.
    admin_role: Mapped[str | None]
    granted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class Project(TimestampMixin, Base):
    """A GitLab project, i.e. one git repo ("repo" in the dashboard)."""

    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("connection_id", "external_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    connection_id: Mapped[int | None] = mapped_column(ForeignKey("connections.id"))
    external_id: Mapped[int] = mapped_column(BigInteger)
    path_with_namespace: Mapped[str]
    default_branch: Mapped[str | None]
    # docs/specs/17 §Nhánh review: branch for "recent commits" and push reviews; NULL = the
    # default branch, "*" = every branch.
    review_branch: Mapped[str | None] = mapped_column(String(255))
    review_enabled: Mapped[bool | None] = mapped_column(server_default="true")
    post_mr_comment: Mapped[bool | None] = mapped_column(server_default="false")
    # docs/specs/06 (task 6.2): inline discussions for critical/high findings on the MR.
    post_mr_inline: Mapped[bool] = mapped_column(server_default="false", default=False)
    allow_external_llm: Mapped[bool | None] = mapped_column(server_default="true")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    business_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("business_projects.id", ondelete="SET NULL")
    )
    # Untracked repos keep their history but are no longer synced, reviewed or fed by webhooks.
    tracked: Mapped[bool] = mapped_column(server_default="true")
    untracked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Repo-specific rules, and files inside the repo (comma list, read on the default branch).
    review_rules: Mapped[str | None]
    review_rules_paths: Mapped[str | None]
    # docs/specs/18: second pass with the repo open, and the cached project profile.
    deep_review: Mapped[bool] = mapped_column(server_default="true")
    # docs/specs/07: Gitleaks / Semgrep on the changed lines, as hints for the review.
    static_analysis: Mapped[bool] = mapped_column(server_default="true", default=True)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    profile_sha: Mapped[str | None]
    profile_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # docs/specs/19 §3.4: a push to the default branch touching `.claude/` queues a rebuild of
    # the review knowledge (default off: the premises only get flagged as stale).
    knowledge_auto_refresh: Mapped[bool] = mapped_column(server_default="false")
    # docs/specs/20 D2: the environment DORA counts as production; NULL = GitLab's production
    # tier, else an environment named "production" or "prod".
    production_environment: Mapped[str | None] = mapped_column(String(255))


class RawGitlab(TimestampMixin, Base):
    __tablename__ = "raw_gitlab"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), index=True)
    endpoint: Mapped[str]
    params: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    payload: Mapped[Any] = mapped_column(JSONB)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
