"""DocStudio (docs/specs/35): a dự án's versioned business knowledge, its imports, the documents
generated from it (BRD, SRS, test cases, automation scripts), their comments, the BRD / SRS
templates and the automation repos."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, deferred, mapped_column

from app.models.base import Base, TimestampMixin

IMPORT_STATUSES = (
    "queued",
    "fetching",
    "writing",
    "ready",  # the AI is done: the importer picks items
    "review",  # sent to an approver
    "applied",
    "returned",  # the approver sent it back
    "failed",
    "discarded",
)
DOC_KINDS = ("brd", "srs", "testcases", "automation", "acceptance")  # §12.8
DOC_STATUSES = (
    "queued",
    "writing",
    "running",
    "draft",
    "review",  # sent to the approver (§12.3)
    "returned",  # sent back with a reason
    "approved",
    "failed",
    "discarded",
)
DOC_OPEN = ("draft", "review", "returned")  # written, not approved yet
DOC_WRITTEN = (*DOC_OPEN, "approved")  # has a content to read, export, trace
FRAMEWORKS = ("selenium_testng", "playwright_ts", "appium_wdio")


SOURCE_TYPES = ("doc", "mockup", "ui", "code", "web", "image")
PLACES = ("inbox", "common", "node")
VERSION_STATES = ("queued", "ready", "failed")


class BizNode(TimestampMixin, Base):
    """A module or a function of the source tree (docs/specs/35 §10). `key` is the key of its
    item in the knowledge, whether that item exists yet or not."""

    __tablename__ = "biz_nodes"
    __table_args__ = (
        UniqueConstraint("business_project_id", "key"),
        CheckConstraint("kind IN ('module','function')", name="kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE")
    )
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("biz_nodes.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str]
    name: Mapped[str]
    key: Mapped[str]
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class BizSource(TimestampMixin, Base):
    """A business source kept under a node (§10): its content is in its versions, the newest one
    current. Its status is worked out from that version, never stored."""

    __tablename__ = "biz_sources"
    __table_args__ = (
        CheckConstraint("place IN ('inbox','common','node')", name="place"),
        CheckConstraint("type IN ('doc','mockup','ui','code','web','image')", name="type"),
        CheckConstraint("(place = 'node') = (node_id IS NOT NULL)", name="node"),
        Index("ix_biz_sources_bp_id", "business_project_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE")
    )
    place: Mapped[str]
    node_id: Mapped[int | None] = mapped_column(
        ForeignKey("biz_nodes.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str]
    name: Mapped[str]
    note: Mapped[str | None]
    # inbox: {status, place, node_id, module, function, reason} (§10.3)
    suggestion: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    watch: Mapped[bool] = mapped_column(server_default="false", default=False)
    watched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # docs/specs/38 §11: a document of the library only, never cut into items.
    keep_only: Mapped[bool] = mapped_column(server_default="false", default=False)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class BizSourceVersion(Base):
    """One content of a source. Code keeps no text: only the repo, the commit and the paths."""

    __tablename__ = "biz_source_versions"
    __table_args__ = (
        UniqueConstraint("source_id", "number"),
        CheckConstraint("state IN ('queued','ready','failed')", name="state"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("biz_sources.id", ondelete="CASCADE"))
    number: Mapped[int]
    state: Mapped[str]
    # url, env, file, mime, size, project_id, repo, ref, commit, path, files
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}", default=dict)
    text: Mapped[str | None] = deferred(mapped_column(String))
    data: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    chars: Mapped[int] = mapped_column(server_default="0", default=0)
    digest: Mapped[str | None]
    error: Mapped[str | None]
    import_id: Mapped[int | None] = mapped_column(
        ForeignKey("biz_imports.id", ondelete="SET NULL"), index=True
    )
    kb_version: Mapped[int | None]  # the knowledge's version its import became
    # 38 §11: the same, kept when the source is moved or cut afterwards (which only make it wait
    # again where it is now); emptied when what it put in the knowledge is taken out.
    approved_version: Mapped[int | None]
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BizSourceFile(Base):
    """What came with a version of a source, as it was given (docs/specs/35 §12.12): `n` 0 is the
    uploaded file itself, 1… the pictures its text names (`asset:n`)."""

    __tablename__ = "biz_source_files"
    __table_args__ = (
        UniqueConstraint("version_id", "n"),
        CheckConstraint("n >= 0", name="n"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("biz_source_versions.id", ondelete="CASCADE")
    )
    n: Mapped[int]
    name: Mapped[str]
    mime: Mapped[str]
    size: Mapped[int]
    data: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))


class BizVersion(Base):
    """One version of a dự án's knowledge: every item, whole (docs/specs/35 §3)."""

    __tablename__ = "biz_versions"
    __table_args__ = (UniqueConstraint("business_project_id", "number"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE"), index=True
    )
    number: Mapped[int]
    items: Mapped[list[dict[str, Any]]] = deferred(mapped_column(JSONB, nullable=False))
    item_count: Mapped[int] = mapped_column(server_default="0", default=0)
    note: Mapped[str | None]
    import_id: Mapped[int | None] = mapped_column(ForeignKey("biz_imports.id", ondelete="SET NULL"))
    rollback_of: Mapped[int | None]  # the version number this one copies
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BizImport(TimestampMixin, Base):
    """Business documents read by the AI into proposed items, picked, then approved (§4)."""

    __tablename__ = "biz_imports"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','fetching','writing','ready','review','applied','returned',"
            "'failed','discarded')",
            name="status",
        ),
        Index("ix_biz_imports_bp_id", "business_project_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(server_default="queued")
    # §10: what "Đưa vào kho" was pressed on; both empty for an import given its own sources.
    place: Mapped[str | None]
    node_id: Mapped[int | None] = mapped_column(ForeignKey("biz_nodes.id", ondelete="SET NULL"))
    # source_versions [ids] (§10); or urls, files [{name, text}], images, instruction
    input: Mapped[dict[str, Any]] = deferred(mapped_column(JSONB, nullable=False))
    sources: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    # §11: {step: reading | ai, done, total, names, items, at}, written by the worker.
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The proposed items with their label, reason, the matched item and the picks (§4).
    items: Mapped[list[dict[str, Any]] | None] = deferred(mapped_column(JSONB))
    summary: Mapped[str | None]
    warnings: Mapped[list[str] | None] = mapped_column(JSONB)
    base_version: Mapped[int | None]
    applied_version: Mapped[int | None]
    error: Mapped[str | None]
    model: Mapped[str | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None]


class BizDoc(TimestampMixin, Base):
    """A generated document: BRD, SRS, test cases or automation scripts (§5)."""

    __tablename__ = "biz_docs"
    __table_args__ = (
        CheckConstraint("kind IN ('brd','srs','testcases','automation','acceptance')", name="kind"),
        CheckConstraint("case_form IS NULL OR case_form IN ('text','steps')", name="case_form"),
        CheckConstraint(
            "status IN ('queued','writing','running','draft','review','returned','approved',"
            "'failed','discarded')",
            name="status",
        ),
        Index("ix_biz_docs_bp_id", "business_project_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE")
    )
    kind: Mapped[str]
    title: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="queued")
    scope: Mapped[list[str]] = mapped_column(JSONB, server_default="[]", default=list)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("biz_docs.id", ondelete="SET NULL"))
    instruction: Mapped[str | None]
    # §12: written by a model, or the template filled from the knowledge without one.
    by_ai: Mapped[bool] = mapped_column(server_default="true", default=True)
    # §12.7: a test case set as "text" (one text of steps, one of what is expected) or "steps"
    # (a row a step); empty = steps. It is the template its cases have in the Testcase module.
    case_form: Mapped[str | None]
    # docs/specs/38 §10: what a test case set written by a model was asked for.
    options: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    target_id: Mapped[int | None] = mapped_column(
        ForeignKey("biz_automation_targets.id", ondelete="SET NULL")
    )
    body: Mapped[str | None] = deferred(mapped_column(String))  # brd / srs: Markdown
    # testcases: {"cases": [...]}; automation: {"files": [{path, content}], "skipped": [...]}
    result: Mapped[dict[str, Any] | None] = deferred(mapped_column(JSONB))
    warnings: Mapped[list[str] | None] = mapped_column(JSONB)
    refs: Mapped[dict[str, str]] = mapped_column(JSONB, server_default="{}", default=dict)
    base_version: Mapped[int | None]
    error: Mapped[str | None]
    model: Mapped[str | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    command_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("command_runs.id", ondelete="SET NULL")
    )
    suite_id: Mapped[int | None] = mapped_column(ForeignKey("test_suites.id", ondelete="SET NULL"))
    case_ids: Mapped[list[int]] = mapped_column(JSONB, server_default="[]", default=list)
    mr_url: Mapped[str | None]
    mr_branch: Mapped[str | None]
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # §12.3: who sent it to the approver, and why it came back.
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    return_note: Mapped[str | None]
    # docs/specs/38 §5: the approver asked (None: whoever may), and when they were asked again.
    approver_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    override_note: Mapped[str | None]  # why it was approved with something still open
    # A change of an approved document is another one, which takes its place once approved.
    revision_of: Mapped[int | None] = mapped_column(ForeignKey("biz_docs.id", ondelete="SET NULL"))
    replaced_by: Mapped[int | None] = mapped_column(ForeignKey("biz_docs.id", ondelete="SET NULL"))
    # Everyone who changed or sent it: none of them approves it.
    writers: Mapped[list[int]] = mapped_column(JSONB, server_default="[]", default=list)
    # {case id: {verdict, digest, by, at, notes: [{id, step, text, by, at, done}]}}
    case_review: Mapped[dict[str, Any] | None] = deferred(mapped_column(JSONB))
    # docs/specs/38 §11: not written here but uploaded; `body` is the text of that version, with
    # its pictures as `asset:n`, and the file itself is with the version.
    imported: Mapped[bool] = mapped_column(server_default="false", default=False)
    source_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("biz_source_versions.id", ondelete="SET NULL"), index=True
    )


class BizSettings(TimestampMixin, Base):
    """How a dự án approves its documents (docs/specs/38 §5); no row = the defaults."""

    __tablename__ = "biz_settings"
    __table_args__ = (CheckConstraint("remind_days BETWEEN 0 AND 30", name="remind_days"),)

    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE"), primary_key=True
    )
    self_approve: Mapped[bool] = mapped_column(server_default="false", default=False)
    remind_days: Mapped[int] = mapped_column(server_default="2", default=2)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class BizCaseRun(Base):
    """AI help on a set of test cases (docs/specs/38 §5.1): what it proposes, decided one by one."""

    __tablename__ = "biz_case_runs"
    __table_args__ = (
        CheckConstraint("kind IN ('missing','review','rewrite','regen')", name="kind"),
        CheckConstraint("status IN ('queued','writing','ready','failed','closed')", name="status"),
        Index("ix_biz_case_runs_doc_id", "doc_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE")
    )
    doc_id: Mapped[int] = mapped_column(ForeignKey("biz_docs.id", ondelete="CASCADE"))
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(server_default="queued", default="queued")
    rules: Mapped[list[str]] = mapped_column(JSONB, server_default="[]", default=list)
    cases: Mapped[list[int]] = mapped_column(JSONB, server_default="[]", default=list)
    # [{id, op, case_id, base, case, reason, state}]
    proposals: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, server_default="[]", default=list
    )
    base_version: Mapped[int | None]
    error: Mapped[str | None]
    note: Mapped[str | None]  # what the model did not get to read
    model: Mapped[str | None]
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    requested_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BizQuestion(Base):
    """A `<cần bổ sung: …>` of a document given to somebody (docs/specs/38 §5.1)."""

    __tablename__ = "biz_questions"
    __table_args__ = (Index("ix_biz_questions_doc_id", "doc_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("biz_docs.id", ondelete="CASCADE"))
    case_id: Mapped[int | None]  # None: in the text of a BRD / SRS
    text: Mapped[str]
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    asked_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    task_key: Mapped[str | None]
    task_url: Mapped[str | None]
    answer: Mapped[str | None]
    answered_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BizDocComment(Base):
    __tablename__ = "biz_doc_comments"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    doc_id: Mapped[int] = mapped_column(ForeignKey("biz_docs.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    body: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BizTemplate(TimestampMixin, Base):
    """An admin's template of a kind of document: the shared one (no dự án) or one dự án's (§5).
    That of test cases is JSON (docs/specs/38 §10); the others are Markdown."""

    __tablename__ = "biz_templates"
    __table_args__ = (
        CheckConstraint("kind IN ('brd','srs','testcases','acceptance')", name="kind"),
        # One shared template per kind, one per kind and dự án.
        Index(
            "uq_biz_templates_shared",
            "kind",
            unique=True,
            postgresql_where=text("business_project_id IS NULL"),
        ),
        Index(
            "uq_biz_templates_project",
            "kind",
            "business_project_id",
            unique=True,
            postgresql_where=text("business_project_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str]
    business_project_id: Mapped[int | None] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE")
    )
    body: Mapped[str]
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class BizAutomationTarget(TimestampMixin, Base):
    """A repo automation scripts go to, with the `.claude` command that writes them (§5)."""

    __tablename__ = "biz_automation_targets"
    __table_args__ = (
        CheckConstraint(
            "framework IN ('selenium_testng','playwright_ts','appium_wdio')", name="framework"
        ),
        CheckConstraint("command_source IN ('repo','shared')", name="command_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str]
    framework: Mapped[str]
    command: Mapped[str]
    command_source: Mapped[str] = mapped_column(server_default="shared", default="shared")
    target_branch: Mapped[str]  # the MR goes to it; never written directly
    folder: Mapped[str]  # where the scripts go; only files under it are kept
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class BizImportImage(Base):
    """A screenshot as an import's source (docs/specs/35 §4): uploaded first (`import_id`
    empty), attached when the import is asked for, read by the model through its Read tool;
    removed when the import is applied or dropped. One person's images never attached are
    removed after a day."""

    __tablename__ = "biz_import_images"

    id: Mapped[int] = mapped_column(primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE"), index=True
    )
    import_id: Mapped[int | None] = mapped_column(
        ForeignKey("biz_imports.id", ondelete="CASCADE"), index=True
    )
    uploaded_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    name: Mapped[str]
    mime: Mapped[str]  # image/png, image/jpeg, image/webp, image/gif (checked from the bytes)
    size: Mapped[int]
    position: Mapped[int] = mapped_column(server_default="0", default=0)
    data: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BizChangeset(TimestampMixin, Base):
    """Changes of the knowledge by hand, gathered and approved once (docs/specs/38 §4). One
    unfinished set a person and dự án."""

    __tablename__ = "biz_changesets"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open','review','returned','applied','discarded')", name="status"
        ),
        Index(
            "uq_biz_changesets_unfinished",
            "business_project_id",
            "created_by",
            unique=True,
            postgresql_where=text("status IN ('open','review','returned')"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    business_project_id: Mapped[int] = mapped_column(
        ForeignKey("business_projects.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(server_default="open", default="open")
    steps: Mapped[list[dict[str, Any]]] = deferred(
        mapped_column(JSONB, server_default="[]", default=list, nullable=False)
    )
    added: Mapped[int] = mapped_column(server_default="0", default=0)
    changed: Mapped[int] = mapped_column(server_default="0", default=0)
    removed: Mapped[int] = mapped_column(server_default="0", default=0)
    undo: Mapped[list[dict[str, Any]] | None] = deferred(mapped_column(JSONB))  # the steps before
    rev: Mapped[int] = mapped_column(server_default="0", default=0)  # a change says which it saw
    note: Mapped[str | None]
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None]
    applied_version: Mapped[int | None]
    moved: Mapped[dict[str, str] | None] = mapped_column(JSONB)  # {old key: new key}, once applied
