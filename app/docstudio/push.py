"""'Đưa vào kho' (docs/specs/35 §10.3): the waiting sources of a module, a function or the shared
part become one import. Long texts go in pieces over several model calls, some at once;
what comes back is held to the place each source was put in, and waits for the approver."""

import logging
from collections import Counter, deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, undefer

from app.collector.gitlab.client import GitLabError
from app.docs.synthesis import IMAGE_EXT, ClientFactory, LinkError, Shot
from app.docstudio import ai, jobs, kb, library, originals, outline, plain, reading
from app.models import BizImport, BizNode, BizSource, BizSourceVersion, BusinessProject
from app.review.prepare import redact
from app.review.providers.base import LLMProvider, ReviewResult

log = logging.getLogger(__name__)


@dataclass
class Item:
    """One source of the import: what it is, where it was put, and its content."""

    version_id: int
    type: str
    name: str
    note: str | None
    meta: dict[str, Any]
    place: ai.Place
    text: str = ""
    digest: str | None = None
    shot: Shot | None = None
    error: str | None = None
    partly: str | None = None  # read, but not all of it
    source_id: int = 0
    complete: bool = True  # all of it was read: what it does not say, it dropped

    def facts(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": reading.shown_url(str(self.meta.get("url") or "")) or None,
            "title": self.place.label,
            "via": self.type,
            "chars": len(self.text),
            "truncated": None,
            "error": self.error,
        }


def place_of(node: BizNode | None, parent: BizNode | None) -> ai.Place:
    if node is None:
        return ai.Place(kb.COMMON_KEY, kb.COMMON_TITLE)
    if parent is None:
        return ai.Place(node.key, node.name)
    return ai.Place(parent.key, parent.name, node.key, node.name)


def load(session: Session, wanted: list[int]) -> list[Item]:
    rows = session.execute(
        select(BizSourceVersion, BizSource)
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .where(BizSourceVersion.id.in_(wanted))
        .options(undefer(BizSourceVersion.text), undefer(BizSourceVersion.data))
        .order_by(BizSource.id)
    )
    out: list[Item] = []
    for version, source in rows:
        node = session.get(BizNode, source.node_id) if source.node_id is not None else None
        parent = session.get(BizNode, node.parent_id) if node and node.parent_id else None
        item = Item(
            version_id=version.id,
            type=source.type,
            name=source.name,
            note=source.note,
            meta=dict(version.meta or {}),
            place=place_of(node, parent),
            text=version.text or "",
            digest=version.digest,
            source_id=source.id,
            complete=not (version.meta or {}).get("cut"),
        )
        if version.data:
            mime = str(item.meta.get("mime") or "image/png")
            item.shot = Shot(
                file=f"img-{len(out) + 1}{IMAGE_EXT.get(mime, '.png')}",
                name=source.name,
                mime=mime,
                size=len(version.data),
                data=version.data,
            )
        out.append(item)
    return out


@dataclass
class Part:
    """A piece of a source's text, or its picture, as one model call sees it."""

    item: Item
    text: str = ""
    piece: str = ""  # "2/3" of a long text


def batches(items: list[Item]) -> list[list[Part]]:
    """The model calls: texts packed up to BATCH_CHARS, pictures up to BATCH_IMAGES, both in
    the same calls as far as they go."""
    texts: list[list[Part]] = []
    size = 0
    shots: list[list[Part]] = []
    for item in items:
        if item.error:
            continue
        if item.shot is not None:
            if not shots or len(shots[-1]) >= library.BATCH_IMAGES:
                shots.append([])
            shots[-1].append(Part(item))
            continue
        cut = library.split(item.text)
        for n, text in enumerate(cut, start=1):
            if not texts or size + len(text) > library.BATCH_CHARS:
                texts.append([])
                size = 0
            texts[-1].append(Part(item, text, f"{n}/{len(cut)}" if len(cut) > 1 else ""))
            size += len(text)
    count = max(len(texts), len(shots))
    return [
        (texts[i] if i < len(texts) else []) + (shots[i] if i < len(shots) else [])
        for i in range(count)
    ]


def read_code(session: Session, bp_id: int, items: list[Item], gitlab: ClientFactory) -> None:
    """The code sources, read again at their commit (they are never stored)."""
    for item in [i for i in items if i.type == "code"]:
        try:
            repo = reading.repo_of(session, bp_id, item.meta.get("project_id"))
            git = gitlab(repo.connection)  # before the rollback, which expires it
            session.rollback()
            with git as client:
                # Secrets are blanked as in a review: this text goes to the model.
                item.text = redact(reading.read_code(client, repo, item.meta))
            if item.meta.get("skipped"):
                item.complete = False
                item.partly = f"bỏ {len(item.meta['skipped'])} file quá dài hoặc không phải chữ"
        except (LinkError, GitLabError) as exc:
            item.error = str(exc)[:300]


def merge(into: dict[str, dict[str, Any]], items: list[dict[str, Any]]) -> list[str]:
    """Items of one more call. The same key twice: both texts kept, and said."""
    notes = []
    for item in items:
        first = into.get(item["key"])
        if first is None:
            into[item["key"]] = item
            continue
        note = ai.absorb(first, item)
        if note:
            notes.append(note)
    return notes


def theirs_of(
    session: Session, bp_id: int, items: list[Item], current: list[dict[str, Any]]
) -> dict[int, set[str]]:
    """{source id: the keys of the rules it put in the knowledge}, of these sources. An item says
    which version it is from; one that does not, or whose source was deleted, goes by the name,
    when only one source is called that."""
    said = {i["source"]["version"] for i in current if (i.get("source") or {}).get("version")}
    owner = {
        version_id: source_id
        for version_id, source_id in session.execute(
            select(BizSourceVersion.id, BizSourceVersion.source_id)
            .join(BizSource, BizSource.id == BizSourceVersion.source_id)
            .where(BizSourceVersion.id.in_(said), BizSource.deleted_at.is_(None))
        )
    }
    names = Counter(
        session.scalars(
            select(BizSource.name).where(
                BizSource.business_project_id == bp_id, BizSource.deleted_at.is_(None)
            )
        )
    )
    out: dict[int, set[str]] = {i.source_id: set() for i in items}
    for rule in current:
        origin = rule.get("source") or {}
        mine = owner.get(origin.get("version") or 0)
        if rule["kind"] != "rule":
            continue
        if mine is not None:
            if mine in out:
                out[mine].add(rule["key"])
            continue
        for item in items:
            name = kb.clean_text(item.name, kb.SOURCE_MAX)
            inside = rule["key"].startswith(item.place.root + "/")
            if inside and origin.get("name") == name and names[item.name] == 1:
                out[item.source_id].add(rule["key"])
    return out


def fitting(
    result: list[dict[str, Any]], items: list[Item]
) -> tuple[list[dict[str, Any]], set[int]]:
    """(what one import holds, versions of the sources that wait for the next): a source goes in
    with all it says or not at all, but for the first."""
    if len(result) <= ai.MAX_ITEMS:
        return result, set()
    counts = Counter(i["source"].get("version") for i in result)
    room, left = ai.MAX_ITEMS - counts[None], set()
    for n, item in enumerate(i for i in items if counts[i.version_id]):
        if n and counts[item.version_id] > room:
            left.add(item.version_id)
        else:
            room -= counts[item.version_id]
    kept = [i for i in result if i["source"].get("version") not in left]
    return kept[: ai.MAX_ITEMS], left


def strays(items: list[Item], places: list[tuple[str, str]]) -> list[str]:
    """The sources that say nothing about where they were put (docs/specs/38 §6), by their words
    alone. `places`: (key, name) of the source tree."""
    out = []
    for item in items:
        if item.error or item.type == "code" or item.place.module_key == kb.COMMON_KEY:
            continue
        mine = [n for n in (item.place.function, item.place.module) if n]
        found = outline.misplaced(item.name, item.text, mine, [name for _, name in places])
        if found is None:
            continue
        topic, better = found
        hint = (
            f"gợi ý chuyển sang “{better}”" if better else "gợi ý tạo module mới cho nội dung này"
        )
        out.append(
            f"{item.name}: nội dung nói về “{topic}”, không thấy nhắc tới “{mine[0]}”; {hint}."
        )
    return out


def run(
    session: Session,
    row: BizImport,
    token: datetime,
    *,
    gitlab: ClientFactory,
    provider: Callable[[], LLMProvider],
    over_budget: Callable[[], bool],
    audit_cost: Callable[[float, str], None],
) -> str:
    import_id, bp_id = row.id, row.business_project_id
    given = dict(row.input or {})
    bp = session.get(BusinessProject, bp_id)
    project = bp.name if bp else ""

    def move(status: str, **values: Any) -> bool:
        return jobs.move(session, BizImport, import_id, token, status, jobs.IMPORT_ACTIVE, **values)

    def fail(error: str, **values: Any) -> str:
        move("failed", error=error[:500], finished_at=datetime.now(UTC), **values)
        return "failed"

    def at_step(step: str, done: int, total: int, names: list[str]) -> dict[str, Any]:
        """§11: what the screen shows while it waits."""
        return {
            "step": step,
            "done": done,
            "total": total,
            "names": list(dict.fromkeys(n[:80] for n in names))[:3],
            "items": 0,
            "at": datetime.now(UTC).isoformat(),
        }

    found: dict[str, dict[str, Any]] = {}
    wanted = [int(i) for i in given.get("source_versions") or []]
    first = at_step("reading", 0, len(wanted), [])
    if not move("fetching", started_at=datetime.now(UTC), progress=first):
        return "superseded"
    items = load(session, wanted)
    # §12: the model reads only when the person asked for it (rows from before said nothing).
    use_ai = given.get("ai") is not False
    if use_ai:
        read_code(session, bp_id, items, gitlab)
        for source in items:
            if inside := originals.pictures_in(source.text):
                source.partly = f"AI chỉ đọc phần chữ, không xem {len(inside)} ảnh trong tài liệu"
                source.text = originals.unmark(source.text)
    else:
        for source in items:
            source.error = source.error or plain.needs_ai(source)
    facts = [i.facts() for i in items]
    calls = batches(items) if use_ai else []
    if use_ai and not calls:
        reasons = "; ".join(f"{i.name[:80]}: {i.error or 'trống'}" for i in items)
        return fail(f"Không đọc được nguồn nào. {reasons}", sources=facts)
    head = kb.current(session, bp_id)
    current = list(head.items or []) if head else []
    near, far = ai.split_knowledge(current, sorted({i.place.root for i in items}))
    warnings = [f"{i.name}: {i.error or i.partly}" for i in items if i.error or i.partly]
    warnings += strays(items, [(n.key, n.name) for n in library.nodes(session, bp_id)])
    unread = {i.version_id for i in items if i.error}
    base, known = head.number if head else 0, kb.by_key(current)
    cost, model = 0.0, None
    reads: dict[int, ai.ReadImport] = {}
    empty = 0
    if not use_ai:
        whole, said, left = plain.items_of(items)
        warnings, unread = warnings + said, unread | left
        if not whole:
            reasons = "; ".join(dict.fromkeys(warnings))
            return fail(f"Không nguồn nào vào kho được khi không dùng AI. {reasons}", sources=facts)
        # A place the knowledge has already keeps what it says there.
        found = {i["key"]: i for i in whole if i["kind"] == "rule" or i["key"] not in known}

    def ask(call: list[Part]) -> Callable[[], ReviewResult]:
        """One model call, ready for a thread of its own: nothing in it touches our session."""
        shots = [p.item.shot for p in call if p.item.shot is not None]
        prompt = ai.push_prompt(
            project=project,
            parts=[
                ai.Given(
                    place=p.item.place,
                    type=p.item.type,
                    name=p.item.name,
                    note=p.item.note,
                    meta={
                        **p.item.meta,
                        "url": reading.shown_url(str(p.item.meta.get("url") or "")),
                    },
                    text=p.text,
                    piece=p.piece,
                    file=p.item.shot.file if p.item.shot else None,
                )
                for p in call
            ],
            near=near,
            far=far,
            instruction=given.get("instruction"),
        )
        context = copy_context()  # the job's id in the log lines
        return lambda: context.run(lambda: jobs.ask(provider(), prompt, shots))

    todo = deque(enumerate(calls))
    running: dict[Future[ReviewResult], tuple[int, datetime]] = {}
    ended: str | None = None  # how the import ended before its last call

    def going(*starting: int) -> bool:
        """Say what runs now; False once the import is no longer ours."""
        now = datetime.now(UTC)
        numbers = sorted([n for n, _ in running.values()] + list(starting))
        progress = at_step(
            "ai", len(reads) + empty, len(calls), [p.item.name for n in numbers for p in calls[n]]
        )
        progress["items"] = sum(len(r.items) for r in reads.values())
        progress["at"] = min([at for _, at in running.values()], default=now).isoformat()
        # The stale window counts from here.
        return move("writing", sources=facts, base_version=base, started_at=now, progress=progress)

    pool = ThreadPoolExecutor(max_workers=library.PARALLEL, thread_name_prefix="docstudio-ai")
    try:
        while running or (todo and ended is None):
            while todo and ended is None and len(running) < library.PARALLEL:
                n, call = todo.popleft()
                if not going(n):
                    ended = "superseded"
                elif over_budget():
                    ended = fail("Đã dùng hết ngân sách LLM của tháng.", cost_usd=cost, model=model)
                else:
                    running[pool.submit(ask(call))] = (n, datetime.now(UTC))
            session.rollback()  # no transaction held while the model works
            # Also after the end: what still runs is paid for, so it is written down.
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in finished:
                n, _at = running.pop(future)
                try:
                    answer = future.result()
                except Exception as exc:
                    log.warning(
                        "docstudio push LLM call failed", extra={"error": exc.__class__.__name__}
                    )
                    ended = ended or fail(
                        "AI không trả lời được (lỗi LLM); thử lại sau.", cost_usd=cost, model=model
                    )
                    continue
                model = answer.model
                if answer.cost_usd:
                    cost += float(answer.cost_usd)
                    audit_cost(float(answer.cost_usd), answer.model)
                    session.commit()
                places = [(p.item.place, p.item.name) for p in calls[n]]
                try:
                    reads[n] = ai.read_import(answer.output, places, known)
                except (ValueError, TypeError) as exc:
                    empty += 1
                    unread |= {p.item.version_id for p in calls[n]}
                    log.warning("docstudio push answer unusable", extra={"error": str(exc)[:200]})
            if ended is None and running and not todo and not going():
                ended = "superseded"
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if ended is not None:
        if ended == "failed" and cost:  # with what was still running when it failed
            session.execute(
                update(BizImport)
                .where(
                    BizImport.id == import_id,
                    BizImport.requested_at == token,
                    BizImport.status == "failed",
                )
                .values(cost_usd=cost)
            )
            session.commit()
        return ended
    # In the order of the sources, whichever call came back first.
    summaries = [reads[n].summary for n in sorted(reads) if reads[n].summary]
    for n in sorted(reads):
        warnings += reads[n].warnings + merge(found, reads[n].items)
    if not found:
        return fail("AI không tách được mục nghiệp vụ nào; thử lại.", cost_usd=cost, model=model)
    if empty:
        names = ", ".join(i.name[:60] for i in items if i.version_id in unread and not i.error)
        warnings.append(f"{empty}/{len(calls)} phần chưa tách được mục ({names}): đưa vào kho lại.")
    result = list(found.values())
    if use_ai:  # a model names the source; which version of it is known here
        called = Counter(i.name for i in items)
        versions = {i.name: i.version_id for i in items if called[i.name] == 1}
        for item in result:
            if version := versions.get(item["source"]["name"]):
                item["source"]["version"] = version
    theirs = theirs_of(session, bp_id, items, current)
    kb.carried(result, current, set().union(*theirs.values()))
    kb.settle_labels(result, current)
    everything = result
    result, over = fitting(result, items)
    if len(result) < len(everything):
        names = ", ".join(i.name[:60] for i in items if i.version_id in over)
        warnings.append(
            f"Một lần import giữ tối đa {ai.MAX_ITEMS} mục, lần này có {len(everything)}"
            + (f"; còn chờ lần sau: {names}." if names else ".")
        )
    unread |= over
    read = [i for i in items if i.complete and i.version_id not in unread]
    lost = kb.gone(everything, current, [k for i in read for k in sorted(theirs[i.source_id])])
    room = ai.MAX_ITEMS - len(result)
    if lost:
        warnings.append(
            f"{len(lost)} mục có ở bản trước nhưng không còn ở bản mới: xem nhãn Bị bỏ, "
            "chọn mục nào muốn gỡ khỏi kho."
            + (f" Chỉ hiện {room} mục." if len(lost) > room else "")
        )
    result += lost[:room]
    for n, item in enumerate(result, start=1):
        if not use_ai and item["label"] in ("changed", "duplicate") and not item.get("at"):
            # A picture under the key of something the knowledge holds: a person chooses,
            # and the rule keeps its code whatever the source is called.
            old = known.get(item.get("matches") or "") or {}
            item["code"] = item["code"] or old.get("code")
            if item["label"] == "changed":
                item["decision"] = "skip"
                warnings.append(
                    f"{item['title']}: kho đã có mục cùng tên ở đây với nội dung khác; "
                    "mục này chưa được chọn, xem rồi quyết."
                )
        # Everything is picked; a conflict still has to be settled before the approval passes.
        item["id"], item["decision"] = n, item["decision"] or "approve"
    if unread:
        # What was not read did not enter the knowledge: it waits again. Only while this run is
        # still the import's own, in the same transaction as the move below.
        # The import is locked before its sources, as a discard does: never one against the other.
        ours = session.scalar(
            select(BizImport.id)
            .where(
                BizImport.id == import_id,
                BizImport.requested_at == token,
                BizImport.status.in_(jobs.IMPORT_ACTIVE),
            )
            .with_for_update()
        )
        if ours is None:
            session.rollback()
            return "superseded"
        session.execute(
            update(BizSourceVersion)
            .where(BizSourceVersion.id.in_(unread), BizSourceVersion.import_id == ours)
            .values(import_id=None)
        )
    # §6: a person looks at what was read before anybody is asked to approve it.
    done = move(
        "ready",
        sources=facts,
        base_version=base,
        items=result,
        summary=" ".join(summaries)[:500] or None,
        warnings=list(dict.fromkeys(warnings))[:40],
        model=model,
        cost_usd=cost,
        finished_at=datetime.now(UTC),
    )
    return "ready" if done else "superseded"
