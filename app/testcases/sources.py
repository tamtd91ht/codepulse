"""Where a test case written by the AI came from (docs/specs/30 §16): DocStudio documents and
business items, project documents. What a run read is noted in its `sources`; adding a proposal
keeps one row per source of the case, with a digest of the text it was written from, so a case
whose source has changed since is flagged for a second look (never changed by itself).
"""

import hashlib
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docs import sections as md
from app.docs.synthesis import Fetched
from app.docstudio import kb, originals
from app.models import BizDoc, ProjectDocument, TestAiRun, TestCase, TestCaseSource

STUDIO_KINDS = ("brd", "srs")
STUDIO_STATUSES = ("draft", "review", "returned", "approved")
SECTIONS_MAX = 40
SCOPE_MAX = 40
REFS_MAX = 20
GONE = "gone"  # the digest once a person has looked at a case whose source went away
SCOPE_MARK = "s:"  # a digest of an item and everything under it, not of the item alone


def digest(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()[:32]


def outline(body: str) -> list[dict[str, Any]]:
    """The sections a person picks from: the document's top two heading levels below its title."""
    found = md.outline(body)
    if not found:
        return []
    top = min(s.level for s in found)
    if sum(1 for s in found if s.level == top) == 1:  # the title alone: its sections instead
        below = [s.level for s in found if s.level > top]
        top = min(below) if below else top
    return [{"path": s.path, "title": s.title, "chars": s.chars} for s in found if s.level == top]


def pick(body: str, paths: list[str] | None) -> tuple[str, list[str]]:
    """The sections named (the whole text when none is), in the document's order, each once;
    and the names the document no longer has."""
    if not paths:
        return body.strip(), []
    wanted = set(paths)
    found = [s for s in md.outline(body) if s.path in wanted]
    parts: list[str] = []
    end = -1
    for s in found:
        if s.start < end:  # inside a section already taken
            continue
        parts.append(md.text_of(body, s))
        end = s.end
    have = {s.path for s in found}
    return "\n\n".join(parts).strip(), [p for p in paths if p not in have]


def scope_digest(items: list[dict[str, Any]], key: str) -> str | None:
    """An item with everything under it; None when the knowledge no longer holds it."""
    under = [i for i in items if i["key"] == key or i["key"].startswith(key + "/")]
    if not any(i["key"] == key for i in under):
        return None
    text = "\n".join(f"{i['key']}={i['hash']}" for i in sorted(under, key=lambda i: str(i["key"])))
    return SCOPE_MARK + digest(text)


# -- reading (the worker) ----------------------------------------------------------------------


def studio_docs(
    session: Session, bp_id: int, picks: list[dict[str, Any]], limit: int
) -> list[Fetched]:
    """The BRD / SRS chosen (or their chosen sections), as they are now."""
    out = []
    for p in picks:
        doc_id = int(p.get("id") or 0)
        doc = session.get(BizDoc, doc_id)
        item = Fetched(url="", via="docstudio", name=f"DocStudio #{doc_id}")
        out.append(item)
        if (
            doc is None
            or doc.business_project_id != bp_id
            or doc.kind not in STUDIO_KINDS
            or doc.status not in STUDIO_STATUSES
        ):
            item.error = "tài liệu DocStudio không còn"
            continue
        item.name = item.title = doc.title
        text, missing = pick(doc.body or "", list(p.get("sections") or []))
        if missing:
            item.error = "tài liệu không còn mục: " + "; ".join(m[:80] for m in missing[:3])
            continue
        if not text:
            item.error = "tài liệu trống"
            continue
        said = originals.unmark(text)  # the pictures of an uploaded document are named, not shown
        item.text, item.truncated = said[:limit], len(said) > limit
        item.origin = {
            "kind": "biz_doc",
            "id": doc.id,
            "sections": list(p.get("sections") or []),
            "digest": digest(text),
            "version": doc.base_version,
        }
    return out


def studio_scope(
    session: Session, bp_id: int, scope: list[str], limit: int
) -> tuple[Fetched | None, set[str]]:
    """The part of the approved knowledge chosen, one source; and the keys a case may cite."""
    if not scope:
        return None, set()
    item = Fetched(url="", via="docstudio_kb", name="Kho nghiệp vụ", title="Kho nghiệp vụ")
    head = kb.current(session, bp_id)
    everything = list(head.items or []) if head else []
    items = kb.descendants(everything, scope)
    shared = kb.inherited(everything, scope)  # docs/specs/35 §10.1
    if head is None or not items:
        item.error = "phạm vi đã chọn không còn trong kho nghiệp vụ"
        return item, set()
    names = kb.by_key(items + shared)
    item.title = "Kho nghiệp vụ: " + ", ".join(names[k]["title"] for k in scope if k in names)[:200]
    # §12.12: whole originals, as far as they leave the rules it inherits in.
    items, short = originals.expand(
        session, items, max(limit - originals.weight(shared) - 40, limit // 2)
    )
    shared, more = originals.expand(session, shared, limit - originals.weight(items) - 40)
    text = kb.as_markdown(items)
    if shared:
        text += "\n\n# Quy tắc chung kế thừa\n\n" + kb.as_markdown(shared)
    item.text, item.truncated = text[:limit], len(text) > limit or bool(short or more)
    item.origin = {
        "kind": "kb",
        "version": head.number,
        "scope": [k for k in scope if k in names],
    }
    # Only what the model was shown can be cited.
    return item, {k for k in names if f"`{k}`" in item.text}


def numbered(fetched: list[Fetched]) -> list[dict[str, Any]]:
    """What was read, each usable source with the number the prompt gives it."""
    facts, n = [], 0
    for f in fetched:
        row = f.facts()
        if not f.error and f.text:
            n += 1
            row["n"] = n
        facts.append(row)
    return facts


def cut_warning(fetched: list[Fetched]) -> str | None:
    cut = [f.title or f.label for f in fetched if f.truncated and not f.error]
    if not cut:
        return None
    return (
        "Nguồn quá dài, AI chỉ đọc phần đầu: "
        + "; ".join(c[:80] for c in cut)
        + ". Chọn từng mục hoặc phạm vi hẹp hơn rồi sinh lại để không sót yêu cầu."
    )


# -- keeping (adding a proposal) ---------------------------------------------------------------


def read_scope(session: Session, run: TestAiRun) -> list[dict[str, Any]]:
    """The knowledge a run was given, as it was then (read once for all its proposals)."""
    for fact in run.sources or []:
        origin = fact.get("origin") or {}
        if origin.get("kind") == "kb":
            head = kb.version(session, run.business_project_id, int(origin["version"]))
            return list(head.items or []) if head else []
    return []


def rows_for(
    run: TestAiRun, proposal: dict[str, Any], items: list[dict[str, Any]]
) -> list[TestCaseSource]:
    """The sources of one proposal of a `generate` run. The model names them by number; when it
    named none that exists, the case may rest on any of them: all are kept, `certain` off.
    `items`: `read_scope` of the run."""
    facts = {f["n"]: f for f in run.sources or [] if f.get("n")}
    cited = [n for n in proposal.get("sources") or [] if n in facts]
    certain = bool(cited) or len(facts) == 1
    out: list[TestCaseSource] = []
    for n in cited or list(facts):
        fact = facts[n]
        origin = fact.get("origin")
        if not origin:
            continue  # a link, a pasted text: nothing of ours to open
        if origin["kind"] == "kb":
            out += _kb_rows(run, items, origin, list(proposal.get("refs") or []), certain)
            continue
        out.append(
            TestCaseSource(
                kind=origin["kind"],
                business_project_id=run.business_project_id,
                run_id=run.id,
                biz_doc_id=origin["id"] if origin["kind"] == "biz_doc" else None,
                document_id=origin["id"] if origin["kind"] == "document" else None,
                sections=list(origin.get("sections") or []),
                title=str(fact.get("title") or fact.get("name") or "")[:300],
                digest=origin.get("digest"),
                version=origin.get("version"),
                certain=certain,
            )
        )
    return out


def _kb_rows(
    run: TestAiRun,
    items: list[dict[str, Any]],
    origin: dict[str, Any],
    refs: list[str],
    certain: bool,
) -> list[TestCaseSource]:
    names = kb.by_key(items)
    named = [k for k in refs if k in names][:REFS_MAX]
    return [
        TestCaseSource(
            kind="kb",
            business_project_id=run.business_project_id,
            run_id=run.id,
            item_key=key,
            sections=[],
            title=str(names[key]["title"])[:300],
            digest=names[key]["hash"] if named else scope_digest(items, key),
            version=int(origin["version"]),
            certain=certain and bool(named),
        )
        for key in named or [k for k in origin.get("scope") or [] if k in names]
    ]


def pushed_rows(
    doc: BizDoc, case: dict[str, Any], names: dict[str, dict[str, Any]]
) -> list[TestCaseSource]:
    """The sources of a case DocStudio wrote and pushed (docs/specs/35 §5): the test case
    document, and the business items the case tests."""
    refs = dict(doc.refs or {})
    rows = [
        TestCaseSource(
            kind="biz_doc",
            business_project_id=doc.business_project_id,
            biz_doc_id=doc.id,
            sections=[],
            title=doc.title[:300],
            version=doc.base_version,
            certain=True,
        )
    ]
    for key in list(dict.fromkeys(case.get("refs") or []))[:REFS_MAX]:
        if key in refs:
            rows.append(
                TestCaseSource(
                    kind="kb",
                    business_project_id=doc.business_project_id,
                    item_key=key,
                    sections=[],
                    title=str((names.get(key) or {}).get("title") or key)[:300],
                    digest=refs[key],
                    version=doc.base_version,
                    certain=True,
                )
            )
    return rows


def repoint(
    session: Session,
    doc: BizDoc,
    case: dict[str, Any],
    names: dict[str, dict[str, Any]],
    case_id: int,
    now: "Now",
) -> None:
    """The set went over the case again: its sources are what the set is written from now, so a
    rule already taken in no longer asks for a look. A source a person checked since and that
    has not moved keeps that mark; what an AI run gave the case is not touched."""
    old = {
        (r.kind, r.item_key or r.biz_doc_id): r
        for r in now.rows
        if r.case_id == case_id and r.run_id is None and r.kind in ("biz_doc", "kb")
    }
    for fresh in pushed_rows(doc, case, names):
        have = old.pop((fresh.kind, fresh.item_key or fresh.biz_doc_id), None)
        if have is None:
            fresh.case_id = case_id
            session.add(fresh)
        elif fresh.kind == "kb" and now.open(have):
            have.digest, have.version, have.title = fresh.digest, fresh.version, fresh.title
        elif fresh.kind == "biz_doc" and have.digest is not None:
            # Checked while the set was in the trash: it is back, and is the source again.
            have.digest, have.version = None, fresh.version
    for gone in old.values():
        session.delete(gone)


# -- is the source still what the case was written from ----------------------------------------


class Now:
    """What the sources of some rows are today, each document and knowledge read once."""

    def __init__(self, session: Session, rows: Iterable[TestCaseSource]) -> None:
        rows = self.rows = list(rows)
        doc_ids = {r.biz_doc_id for r in rows if r.biz_doc_id}
        # The text only where a digest is compared: a pushed test case set has none.
        read = {r.biz_doc_id for r in rows if r.biz_doc_id and r.digest}
        self.docs: dict[int, str] = {}
        if doc_ids:
            self.docs = {
                i: status
                for i, status in session.execute(
                    select(BizDoc.id, BizDoc.status).where(BizDoc.id.in_(doc_ids))
                )
            }
        self.bodies: dict[int, str] = {}
        if read:
            self.bodies = {
                i: body or ""
                for i, body in session.execute(
                    select(BizDoc.id, BizDoc.body).where(BizDoc.id.in_(read))
                )
            }
        document_ids = {r.document_id for r in rows if r.document_id}
        self.documents: dict[int, int | None] = {}
        if document_ids:
            self.documents = {
                i: version
                for i, version in session.execute(
                    select(ProjectDocument.id, ProjectDocument.current_version_id).where(
                        ProjectDocument.id.in_(document_ids)
                    )
                )
            }
        self.items = {
            bp: kb.current_hashes(session, bp)
            for bp in {r.business_project_id for r in rows if r.kind == "kb"}
        }
        self.names = {bp: kb.by_key(items) for bp, items in self.items.items()}
        self._digests: dict[tuple[int, tuple[str, ...]], str | None] = {}

    def mark(self, row: TestCaseSource) -> tuple[str | None, int | None] | None:
        """(digest, version) of the source today; None when it is gone."""
        if row.kind == "biz_doc":
            status = self.docs.get(row.biz_doc_id or 0)
            if status is None or status == "discarded":
                return None
            if row.digest is None:
                return None, row.version
            key = (row.biz_doc_id or 0, tuple(row.sections or []))
            if key not in self._digests:
                text, missing = pick(self.bodies.get(key[0], ""), list(key[1]))
                self._digests[key] = None if missing else digest(text)
            now = self._digests[key]
            return (now, row.version) if now else None
        if row.kind == "document":
            if row.document_id not in self.documents:
                return None
            return None, self.documents[row.document_id]
        items = self.items.get(row.business_project_id) or []
        if (row.digest or "").startswith(SCOPE_MARK):
            now = scope_digest(items, row.item_key or "")
        else:
            now = (self.names[row.business_project_id].get(row.item_key or "") or {}).get("hash")
        return (now, row.version) if now else None

    def state(self, row: TestCaseSource) -> str:
        """same | changed | removed."""
        now = self.mark(row)
        if now is None:
            return "removed"
        return "same" if now == (row.digest, row.version) else "changed"

    def open(self, row: TestCaseSource) -> bool:
        """Needs a person to look at the case again: changed since it was written (or last
        checked), or gone and nobody has looked since it went."""
        state = self.state(row)
        return state == "changed" or (state == "removed" and row.digest != GONE)

    def seen(self, row: TestCaseSource) -> str:
        """The source as it is now, in one word: what a person who presses "Đã rà soát" saw."""
        now = self.mark(row)
        return GONE if now is None else f"{now[0] or ''}:{now[1] or ''}"


def of_cases(session: Session, case_ids: Iterable[int]) -> list[TestCaseSource]:
    ids = list(case_ids)
    if not ids:
        return []
    return list(
        session.scalars(
            select(TestCaseSource)
            .where(TestCaseSource.case_id.in_(ids))
            .order_by(TestCaseSource.id)
        )
    )


def to_check(session: Session, case_ids: Iterable[int]) -> set[int]:
    """The cases with a source that changed or went away."""
    rows = of_cases(session, case_ids)
    if not rows:
        return set()
    now = Now(session, rows)
    return {r.case_id for r in rows if now.open(r)}


class Moved(ValueError):
    """A source changed again after the person opened the case."""


def checked(session: Session, case: TestCase, seen: dict[int, str], user_id: int | None) -> int:
    """A person looked at the case against its sources, `seen` as the screen showed them
    ({source id: Now.seen}); refused when one has moved on since."""
    rows = of_cases(session, [case.id])
    now = Now(session, rows)
    done = 0
    for row in rows:
        if not now.open(row):
            continue
        if seen.get(row.id) != now.seen(row):
            raise Moved
        mark = now.mark(row)
        row.digest, row.version = mark if mark is not None else (GONE, row.version)
        row.checked_at, row.checked_by = datetime.now(UTC), user_id
        done += 1
    return done
