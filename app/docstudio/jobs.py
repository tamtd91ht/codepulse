"""DocStudio's AI jobs (docs/specs/35 §4, §5): reading business documents into proposed items,
writing a BRD / SRS / test cases from the knowledge. Same lifecycle as the document drafts
(app/docs/synthesis.py): a token (`requested_at`) fences a retry, the network work holds no
transaction, the cost is audited on the shared monthly budget."""

import logging
import tempfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, undefer

from app.config import Settings
from app.docs.synthesis import IMAGE_EXT, ClientFactory, Shot, WebFetch, fetch_all
from app.docstudio import ai, assist, gate, kb, library, originals, templates, trace
from app.models import BizCaseRun, BizDoc, BizImport, BizImportImage, BusinessProject
from app.review.providers.base import LLMProvider, ReviewPrompt

log = logging.getLogger(__name__)

COST_ACTION = "docstudio.cost"
IMPORT_ACTIVE = ("queued", "fetching", "writing")
DOC_ACTIVE = ("queued", "writing")
RUNS_PER_DAY = 20  # imports and generated documents together, per person
ACTIVE_PER_USER = 3
MAX_SOURCES = 5
STALE = timedelta(minutes=30)  # longer than a job may live (JOB_TIMEOUT_S)
QUEUED_STALE = timedelta(minutes=60)
LLM_TIMEOUT_S = 600.0
LLM_RETRIES = 1
JOB_TIMEOUT_S = 1_320


def timeout_of(row: BizImport | BizDoc | BizCaseRun) -> int:
    """A push of many sources makes several model calls (§10), some at once: its job may live
    as long, and one round more (a retry keeps the count of when it was asked)."""
    calls = (row.input or {}).get("batches") if isinstance(row, BizImport) else None
    return JOB_TIMEOUT_S * (1 + -(-int(calls) // library.PARALLEL) if calls else 1)


def job_id(prefix: str, row_id: int, requested_at: datetime) -> str:
    """The RQ job of one run ("biz-import", "biz-doc"): a retry has another."""
    return f"{prefix}-{row_id}-{int(requested_at.timestamp() * 1000)}"


def running(status: str, requested_at: datetime, started_at: datetime | None) -> bool:
    """Still being worked on, not left behind by a worker that died."""
    now = datetime.now(UTC)
    if status == "queued":
        return now - requested_at < QUEUED_STALE
    if status in ("fetching", "writing"):
        return started_at is not None and now - started_at < STALE
    return False


def move(
    session: Session,
    table: type[BizImport] | type[BizDoc] | type[BizCaseRun],
    row_id: int,
    token: datetime,
    status: str,
    active: tuple[str, ...],
    **values: Any,
) -> bool:
    done = session.execute(
        update(table)
        .where(table.id == row_id, table.requested_at == token, table.status.in_(active))
        .values(status=status, **values)
    )
    session.commit()
    return bool(done.rowcount)  # type: ignore[attr-defined]


def ask(model: LLMProvider, prompt: ReviewPrompt, shots: list[Shot]) -> Any:
    """One call; with screenshots, the CLI's Read tool on a folder holding only them."""
    if not shots:
        return model.review(prompt)
    agent = getattr(model, "review_in_repo", None)
    if agent is None:
        raise RuntimeError("the LLM provider cannot read images")
    with tempfile.TemporaryDirectory(prefix="cp-docstudio-") as workdir:
        for shot in shots:
            (Path(workdir) / shot.file).write_bytes(shot.data)
        return agent(
            prompt, workdir, tools=("Read",), max_turns=len(shots) + 3, timeout_s=LLM_TIMEOUT_S
        )


def _shots(session: Session, import_id: int) -> list[Shot]:
    """The import's screenshots, in the order they were given."""
    rows = session.scalars(
        select(BizImportImage)
        .options(undefer(BizImportImage.data))
        .where(BizImportImage.import_id == import_id)
        .order_by(BizImportImage.position, BizImportImage.id)
    )
    return [
        Shot(
            file=f"img-{n}{IMAGE_EXT.get(r.mime, '.png')}",
            name=r.name,
            mime=r.mime,
            size=r.size,
            data=r.data,
        )
        for n, r in enumerate(rows, start=1)
    ]


def run_import(
    session: Session,
    import_id: int,
    token: datetime,
    *,
    web: WebFetch,
    gitlab: ClientFactory,
    provider: Callable[[], LLMProvider],
    over_budget: Callable[[], bool],
    audit_cost: Callable[[float, str], None],
) -> str:
    row = session.get(BizImport, import_id)
    if row is None or row.requested_at != token or row.status not in IMPORT_ACTIVE:
        return "superseded"
    if (row.input or {}).get("source_versions"):  # the source library (§10)
        from app.docstudio import push

        return push.run(
            session,
            row,
            token,
            gitlab=gitlab,
            provider=provider,
            over_budget=over_budget,
            audit_cost=audit_cost,
        )
    bp_id = row.business_project_id
    given = dict(row.input or {})
    shots = _shots(session, row.id)
    bp = session.get(BusinessProject, bp_id)
    project = bp.name if bp else ""

    def fail(error: str, **values: Any) -> str:
        move(
            session,
            BizImport,
            import_id,
            token,
            "failed",
            IMPORT_ACTIVE,
            error=error[:500],
            finished_at=datetime.now(UTC),
            **values,
        )
        return "failed"

    if not move(
        session,
        BizImport,
        import_id,
        token,
        "fetching",
        IMPORT_ACTIVE,
        started_at=datetime.now(UTC),
    ):
        return "superseded"
    fetched = fetch_all(
        session,
        bp_id,
        list(given.get("urls") or []),
        web=web,
        gitlab=gitlab,
        files=list(given.get("files") or []),
    )
    facts = [f.facts() for f in fetched] + [s.facts() for s in shots]
    if not [f for f in fetched if not f.error] and not shots:
        reasons = "; ".join(f"{f.label[:80]}: {f.error}" for f in fetched)
        return fail(f"Không đọc được nguồn nào. {reasons}", sources=facts)
    head = kb.current(session, bp_id)
    current = list(head.items or []) if head else []
    base = head.number if head else 0
    if not move(
        session,
        BizImport,
        import_id,
        token,
        "writing",
        IMPORT_ACTIVE,
        sources=facts,
        base_version=base,
        started_at=datetime.now(UTC),  # the stale window counts from the LLM call
    ):
        return "superseded"
    if over_budget():
        return fail("Đã dùng hết ngân sách LLM của tháng.")
    session.rollback()  # no transaction held while the model works
    prompt = ai.import_prompt(
        project=project,
        sources=fetched,
        current=current,
        instruction=given.get("instruction"),
        shots=shots,
    )
    try:
        answer = ask(provider(), prompt, shots)
    except Exception as exc:
        log.warning("docstudio import LLM call failed", extra={"error": exc.__class__.__name__})
        return fail("AI không trả lời được (lỗi LLM); thử lại sau.")
    cost = float(answer.cost_usd or 0.0)
    if cost:
        audit_cost(cost, answer.model)
        session.commit()
    try:
        read = ai.read_import(answer.output, known=kb.by_key(current))
    except (ValueError, TypeError) as exc:
        return fail(
            f"AI trả về kết quả không dùng được ({exc}); thử lại.",
            model=answer.model,
            cost_usd=cost,
        )
    kb.settle_labels(read.items, current)
    failed = [f for f in fetched if f.error]
    if failed:
        read.warnings.append(f"{len(failed)} nguồn không đọc được; kết quả dựa trên phần còn lại.")
    move(
        session,
        BizImport,
        import_id,
        token,
        "ready",
        IMPORT_ACTIVE,
        items=read.items,
        summary=read.summary or None,
        warnings=read.warnings,
        model=answer.model,
        cost_usd=cost,
        finished_at=datetime.now(UTC),
    )
    return "ready"


def run_doc(
    session: Session,
    doc_id: int,
    token: datetime,
    *,
    provider: Callable[[], LLMProvider],
    over_budget: Callable[[], bool],
    audit_cost: Callable[[float, str], None],
) -> str:
    """A BRD, an SRS or a test case set from the knowledge as it is now."""
    doc = session.get(BizDoc, doc_id)
    if doc is None or doc.requested_at != token or doc.status not in DOC_ACTIVE:
        return "superseded"
    bp_id, kind = doc.business_project_id, doc.kind
    bp = session.get(BusinessProject, bp_id)
    project = bp.name if bp else ""

    def fail(error: str, **values: Any) -> str:
        move(
            session,
            BizDoc,
            doc_id,
            token,
            "failed",
            DOC_ACTIVE,
            error=error[:500],
            finished_at=datetime.now(UTC),
            **values,
        )
        return "failed"

    head = kb.current(session, bp_id)
    items = list(head.items or []) if head else []
    if not items:
        return fail("Kho nghiệp vụ trống: import và duyệt nghiệp vụ trước.")
    scope = list(doc.scope or [])
    scoped = kb.descendants(items, scope) if scope else kb.ordered(items)
    shared = kb.inherited(items, scope)  # §10.1: the rules it inherits
    if not scoped:
        return fail("Phạm vi đã chọn không còn trong kho.")
    # §12.12: a source put in whole is read whole, as far as a prompt goes.
    scoped, cut = originals.expand(session, scoped, ai.SCOPE_CHARS)
    left = max(ai.SCOPE_CHARS - originals.weight(scoped), 20_000)
    shared, more = originals.expand(session, shared, left)
    parent_body = None
    if doc.parent_id is not None:
        parent = session.get(BizDoc, doc.parent_id)
        parent_body = originals.unmark(parent.body or "") if parent is not None else None
    instruction, options = doc.instruction, dict(doc.options or {})
    if not move(
        session,
        BizDoc,
        doc_id,
        token,
        "writing",
        DOC_ACTIVE,
        started_at=datetime.now(UTC),
        base_version=head.number if head else None,
    ):
        return "superseded"
    if over_budget():
        return fail("Đã dùng hết ngân sách LLM của tháng.")
    template = ""
    if kind in templates.TEMPLATE_KINDS:
        template, _where = templates.template_for(session, kind, bp_id)
        prompt = ai.doc_prompt(
            kind=kind,
            project=project,
            template=template,
            items=scoped,
            shared=shared,
            parent=parent_body,
            instruction=instruction,
        )
    else:
        prompt = ai.cases_prompt(
            project=project,
            items=scoped,
            shared=shared,
            parent=parent_body,
            instruction=instruction,
            options=options,
            rules=templates.cases_for(session, bp_id),
        )
    session.rollback()
    try:
        answer = provider().review(prompt)
    except Exception as exc:
        log.warning("docstudio LLM call failed", extra={"error": exc.__class__.__name__})
        return fail("AI không trả lời được (lỗi LLM); thử lại sau.")
    cost = float(answer.cost_usd or 0.0)
    if cost:
        audit_cost(cost, answer.model)
        session.commit()
    scope_refs = trace.refs_of(scoped + shared)
    values: dict[str, Any] = {"model": answer.model, "cost_usd": cost}
    try:
        if kind in templates.TEMPLATE_KINDS:
            written = ai.read_doc(answer.output)
            warnings = [
                f"Thiếu mục của mẫu: {h}"
                for h in templates.missing_sections(template, written.body)
            ] + written.warnings
            values.update(title=written.title, body=written.body, refs=scope_refs)
        else:
            cases, warnings = ai.read_cases(answer.output, set(scope_refs))
            asked = [i for i in scoped if i["kind"] == "rule"]
            short = ai.few(cases, asked, int(options.get("per_rule") or 1))
            warnings = [*warnings, *([short] if short else [])]
            values.update(
                result={"cases": cases, "origin": gate.origin(cases)},
                refs=trace.case_refs(cases, scope_refs),
            )
    except (ValueError, TypeError) as exc:
        return fail(f"AI trả về kết quả không dùng được ({exc}); thử lại.", **values)
    # Items may have changed place while the model wrote (38 §4); none does until this commits.
    from app.docstudio import moves

    session.execute(
        select(BusinessProject.id)
        .where(BusinessProject.id == bp_id)
        .with_for_update(key_share=True)
    )
    moved = moves.since(session, bp_id, head.number if head else 0, list(scope_refs))
    if moved:
        values["refs"], result = moves.renamed(moved, values["refs"], values.get("result"))
        if result is not None:
            values["result"] = result
    move(
        session,
        BizDoc,
        doc_id,
        token,
        "draft",
        DOC_ACTIVE,
        warnings=cut + more + warnings,
        finished_at=datetime.now(UTC),
        **values,
    )
    return "draft"


def run_assist(
    session: Session,
    run_id: int,
    token: datetime,
    *,
    provider: Callable[[], LLMProvider],
    over_budget: Callable[[], bool],
    audit_cost: Callable[[float, str], None],
) -> str:
    """Proposals on a set of test cases (38 §5.1); the set itself is not touched."""
    row = session.get(BizCaseRun, run_id)
    if row is None or row.requested_at != token or row.status not in DOC_ACTIVE:
        return "superseded"

    def end(status: str, **values: Any) -> str:
        done = move(
            session,
            BizCaseRun,
            run_id,
            token,
            status,
            DOC_ACTIVE,
            finished_at=datetime.now(UTC),
            **values,
        )
        return status if done else "superseded"

    doc = session.get(BizDoc, row.doc_id)
    bp = session.get(BusinessProject, row.business_project_id)
    head = kb.current(session, row.business_project_id)
    items = list(head.items or []) if head else []
    result = dict(doc.result or {}) if doc is not None else {}
    cases = list(result.get("cases") or [])
    if doc is None or not items or not cases:
        return end("failed", error="Bộ test case hoặc kho nghiệp vụ trống.")
    kind, asked, chosen = row.kind, list(row.rules or []), set(row.cases or [])
    project = bp.name if bp else ""
    number = head.number if head else None
    about = [c for c in cases if c["id"] in chosen] if chosen else cases
    by_hand: list[dict[str, Any]] = []
    if kind == "regen":
        about, by_hand = assist.affected(cases, set(asked), result.get("origin"))
        if not about:
            kept = assist.to_look_at(by_hand, 0, assist.BY_HAND)
            return end("ready", proposals=kept, base_version=number)
    # The rules asked about; else those the cases rest on. With the changed ones first.
    linked = [r for c in about for r in c.get("refs") or []]
    wanted = asked if kind == "missing" else [*asked, *linked]
    known = kb.by_key(items)
    rules = [known[k] for k in dict.fromkeys(wanted) if k in known]
    rules, notes = originals.expand(session, rules, ai.SCOPE_CHARS)
    sent_rules = assist.fitting(rules, ai.SCOPE_CHARS)
    unread_rules = {i["key"] for i in rules} - {i["key"] for i in sent_rules}
    # Whole cases only, and none whose rule the model does not see.
    seen = [c for c in about if kind == "missing" or not unread_rules & set(c.get("refs") or [])]
    seen = assist.fitting(seen, ai.SCOPE_CHARS)
    unread = [c for c in about if c not in seen]
    if unread_rules:
        notes.append(f"{len(unread_rules)} quy tắc chưa được AI đọc vì quá dài.")
    if unread:
        notes.append(
            f"{len(unread)} test case chưa được AI đọc vì bộ quá dài; chọn ít hơn để nhờ tiếp."
        )
    if not seen and kind != "missing":
        return end("failed", error="Nội dung quá dài để gửi cho AI; chọn một test case cụ thể.")
    prompt = assist.prompt(
        kind,
        project=project,
        items=sent_rules,
        cases=seen,
        changed=asked if kind == "regen" else None,
    )
    if not move(
        session,
        BizCaseRun,
        run_id,
        token,
        "writing",
        DOC_ACTIVE,
        started_at=datetime.now(UTC),
        base_version=number,
    ):
        return "superseded"
    if over_budget():
        return end("failed", error="Đã dùng hết ngân sách LLM của tháng.")
    session.rollback()
    try:
        answer = provider().review(prompt)
    except Exception as exc:
        log.warning("docstudio LLM call failed", extra={"error": exc.__class__.__name__})
        return end("failed", error="AI không trả lời được (lỗi LLM); thử lại sau.")
    cost = float(answer.cost_usd or 0.0)
    if cost:
        audit_cost(cost, answer.model)
        session.commit()
    said: dict[str, Any] = {"model": answer.model, "cost_usd": cost}
    try:
        found = assist.read(answer.output, kind, seen, {i["key"] for i in sent_rules})
    except (ValueError, TypeError) as exc:
        return end("failed", error=f"AI trả về kết quả không dùng được ({exc}).", **said)
    if kind == "regen":  # nothing affected goes without a person looking at it
        told = {p["case_id"] for p in found}
        left = [c for c in seen if c["id"] not in told]
        for group, why in (
            (left, assist.LEFT),
            (unread, assist.UNREAD),
            (by_hand, assist.BY_HAND),
        ):
            found += assist.to_look_at(group, len(found), why)
    return end("ready", proposals=found, note=" ".join(notes)[:1000] or None, **said)


def assist_job(run_id: int, requested_at: str) -> str:
    from app.config import get_settings
    from app.review.providers import build_provider

    tuned, session = worker()
    token = datetime.fromisoformat(requested_at)
    with session:
        session.commit()
        user_id = session.scalar(select(BizCaseRun.requested_by).where(BizCaseRun.id == run_id))
        try:
            return run_assist(
                session,
                run_id,
                token,
                provider=lambda: build_provider(
                    tuned, timeout_s=LLM_TIMEOUT_S, max_retries=LLM_RETRIES
                ),
                over_budget=over(session, get_settings()),
                audit_cost=paid(session, user_id, f"biz_case_run:{run_id}"),
            )
        except Exception:
            log.exception("docstudio proposals failed", extra={"run_id": run_id})
            session.rollback()
            move(
                session,
                BizCaseRun,
                run_id,
                token,
                "failed",
                DOC_ACTIVE,
                error="Lỗi khi nhờ AI; thử lại sau.",
                finished_at=datetime.now(UTC),
            )
            raise


def worker() -> tuple[Settings, Any]:
    from app.admin_settings import with_overrides
    from app.config import get_settings
    from app.db import get_sessionmaker

    settings = get_settings()
    session = get_sessionmaker()()
    return with_overrides(session, settings), session


def paid(session: Session, user_id: int | None, ref: str) -> Callable[[float, str], None]:
    from app.api.audit import audit

    def record(cost: float, model: str) -> None:
        audit(session, user_id, COST_ACTION, ref, cost_usd=cost, model=model)

    return record


def over(session: Session, settings: Settings) -> Callable[[], bool]:
    from app.admin_settings import monthly_budget_usd
    from app.workers.knowledge_jobs import month_spend_usd

    def spent_all() -> bool:
        budget = monthly_budget_usd(session, settings)
        spent = budget > 0 and month_spend_usd(session) >= budget
        session.commit()
        return spent

    return spent_all


def import_job(import_id: int, requested_at: str) -> str:
    """Worker entry point (the asked-for queue: someone is waiting on the screen)."""
    from app.assistant import importers
    from app.collector.sync import client_factory
    from app.config import get_settings
    from app.crypto import secret_box
    from app.review.providers import build_provider

    tuned, session = worker()
    token = datetime.fromisoformat(requested_at)
    hosts = importers.hosts_of(get_settings().assistant_url_hosts)
    with session:
        session.commit()
        user_id = session.scalar(select(BizImport.requested_by).where(BizImport.id == import_id))
        try:
            return run_import(
                session,
                import_id,
                token,
                web=lambda url: importers.from_url(url, hosts),
                gitlab=client_factory(secret_box()),
                provider=lambda: build_provider(
                    tuned, timeout_s=LLM_TIMEOUT_S, max_retries=LLM_RETRIES
                ),
                over_budget=over(session, get_settings()),
                audit_cost=paid(session, user_id, f"biz_import:{import_id}"),
            )
        except Exception:
            log.exception("docstudio import failed", extra={"import_id": import_id})
            session.rollback()
            move(
                session,
                BizImport,
                import_id,
                token,
                "failed",
                IMPORT_ACTIVE,
                error="Lỗi khi đọc tài liệu; thử lại sau.",
                finished_at=datetime.now(UTC),
            )
            raise


def doc_job(doc_id: int, requested_at: str) -> str:
    from app.config import get_settings
    from app.review.providers import build_provider

    tuned, session = worker()
    token = datetime.fromisoformat(requested_at)
    with session:
        session.commit()
        user_id = session.scalar(select(BizDoc.requested_by).where(BizDoc.id == doc_id))
        try:
            return run_doc(
                session,
                doc_id,
                token,
                provider=lambda: build_provider(
                    tuned, timeout_s=LLM_TIMEOUT_S, max_retries=LLM_RETRIES
                ),
                over_budget=over(session, get_settings()),
                audit_cost=paid(session, user_id, f"biz_doc:{doc_id}"),
            )
        except Exception:
            log.exception("docstudio generation failed", extra={"doc_id": doc_id})
            session.rollback()
            move(
                session,
                BizDoc,
                doc_id,
                token,
                "failed",
                DOC_ACTIVE,
                error="Lỗi khi sinh tài liệu; thử lại sau.",
                finished_at=datetime.now(UTC),
            )
            raise


FAILED_IMAGES_KEEP = timedelta(days=7)


def drop_images(session: Session, now: datetime | None = None) -> int:
    """Daily (app.retention): screenshots never sent with an import after a day, whoever
    uploaded them, and those of an import that failed a week ago and was not retried."""
    now = now or datetime.now(UTC)
    from app.docs.synthesis import STAGED_KEEP

    failed = select(BizImport.id).where(
        BizImport.status == "failed", BizImport.finished_at < now - FAILED_IMAGES_KEEP
    )
    gone = session.execute(
        delete(BizImportImage).where(
            (BizImportImage.import_id.is_(None) & (BizImportImage.created_at < now - STAGED_KEEP))
            | BizImportImage.import_id.in_(failed)
        )
    )
    return int(getattr(gone, "rowcount", 0) or 0)
