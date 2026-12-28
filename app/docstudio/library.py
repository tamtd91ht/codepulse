"""DocStudio's source library (docs/specs/35 §10): the tree of modules and functions, the
sources kept under it with their versions, the status each one is in, and which of them go into
the knowledge together. Nothing here talks to the network or to the model."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.docstudio import kb
from app.docstudio.originals import Kept
from app.models import BizDoc, BizImport, BizNode, BizSource, BizSourceFile, BizSourceVersion

MAX_NODES = 500  # of a dự án
MAX_SOURCES = 1_000  # shown, of a dự án
VERSIONS_MAX = 100  # of one source
ADDS_PER_DAY = 300  # versions a person adds, uploads included
STORED_MAX = 1024 * 1024 * 1024  # bytes of pictures and texts of a dự án, hidden ones too
PUSH_SOURCES = 20  # sent together (§10.1)
# A call lasts as long as the model writes, about as much as it reads (§10.5): small calls, some
# at once, end long before the 10 minutes one may take.
PIECE_CHARS = 20_000  # a longer text goes in pieces
BATCH_CHARS = 24_000  # texts of one model call
BATCH_IMAGES = 5
MAX_BATCHES = 36  # model calls of one push
PARALLEL = 2  # of them at once
READ_STALE = timedelta(minutes=30)  # a source still "queued" after this lost its worker

IMPORT_ACTIVE = ("queued", "fetching", "writing")  # as app.docstudio.jobs (which imports this)

# The status of a source (§10.2), worked out, never stored.
NEW, WORKING, REVIEW, IN_KB, UNREADABLE = "new", "working", "review", "in_kb", "unreadable"
KEPT = "kept"  # docs/specs/38 §11: a document of the library only, never pushed
SPLIT = "split"  # §12.6: cut into parts that go in for it; kept to be looked up, never pushed
FAILED_READ = "Không đọc được (việc đọc bị dừng); bấm Đọc lại."


class Refused(ValueError):
    """A change the library does not allow now; the message is shown to the user."""


# -- the tree ----------------------------------------------------------------------------------


def nodes(session: Session, bp_id: int) -> list[BizNode]:
    """Modules by name, each followed by its functions."""
    rows = list(session.scalars(select(BizNode).where(BizNode.business_project_id == bp_id)))
    names = {n.id: n.name.casefold() for n in rows}

    def place(n: BizNode) -> tuple[str, int, int, str]:
        root = n.parent_id or n.id
        return (names.get(root, ""), root, 0 if n.parent_id is None else 1, n.name.casefold())

    return sorted(rows, key=place)


def node_of(session: Session, bp_id: int, node_id: int | None) -> BizNode:
    row = session.get(BizNode, node_id) if node_id is not None else None
    if row is None or row.business_project_id != bp_id:
        raise Refused("module / chức năng không còn trong cây")
    return row


def _key(name: str, parent: BizNode | None) -> str:
    if parent is None:
        key = kb.item_key(name)
        if key == kb.COMMON_KEY:
            raise Refused("tên này dành cho mục Chung toàn dự án")
        return key
    last = kb.slug(name)
    if last == kb.SHARED:
        raise Refused("“Chung” dành cho quy tắc chung: gắn nguồn thẳng vào module")
    return f"{parent.key}/{last}"


def has_node(session: Session, bp_id: int, module: str, function: str | None) -> bool:
    """The module (and function) named is in the tree already."""
    key = kb.item_key(module, function or None)
    found = session.scalar(
        select(BizNode.id).where(BizNode.business_project_id == bp_id, BizNode.key == key)
    )
    return found is not None


def add_node(
    session: Session, bp_id: int, name: str, parent_id: int | None, user_id: int | None
) -> BizNode:
    """A new module or function; the one already holding that key when there is one."""
    name = kb.clean_text(name, kb.TITLE_MAX)
    if not name:
        raise Refused("nhập tên")
    parent = node_of(session, bp_id, parent_id) if parent_id is not None else None
    if parent is not None and parent.kind != "module":
        raise Refused("chức năng nằm trong module, không nằm trong chức năng khác")
    key = _key(name, parent)
    known = session.scalar(
        select(BizNode).where(BizNode.business_project_id == bp_id, BizNode.key == key)
    )
    if known is not None:
        return known
    count = session.scalar(
        select(func.count()).select_from(BizNode).where(BizNode.business_project_id == bp_id)
    )
    if int(count or 0) >= MAX_NODES:
        raise Refused(f"tối đa {MAX_NODES} module và chức năng mỗi dự án")
    row = BizNode(
        business_project_id=bp_id,
        parent_id=parent.id if parent else None,
        kind="function" if parent else "module",
        name=name,
        key=key,
        created_by=user_id,
    )
    session.add(row)
    session.flush()
    return row


def under(session: Session, node: BizNode) -> list[BizNode]:
    return list(session.scalars(select(BizNode).where(BizNode.parent_id == node.id)))


def _not_in_kb(session: Session, node: BizNode) -> None:
    keys = {i["key"] for i in kb.current_items(session, node.business_project_id)}
    if node.key in keys:
        raise Refused(
            "mục này đã có trong kho nghiệp vụ: sửa hoặc xoá nó ở tab Kho nghiệp vụ trước"
        )


def rename_node(session: Session, node: BizNode, name: str) -> None:
    name = kb.clean_text(name, kb.TITLE_MAX)
    if not name:
        raise Refused("nhập tên")
    _not_in_kb(session, node)
    children = under(session, node)
    _idle(session, [node.id, *(c.id for c in children)])
    parent = session.get(BizNode, node.parent_id) if node.parent_id is not None else None
    key = _key(name, parent)
    if key != node.key:
        taken = session.scalar(
            select(BizNode.id).where(
                BizNode.business_project_id == node.business_project_id, BizNode.key == key
            )
        )
        if taken is not None:
            raise Refused("đã có mục cùng tên")
        moved = {node.key: key}
        for child in children:
            moved[child.key] = f"{key}/{child.key.rsplit('/', 1)[-1]}"
            child.key = moved[child.key]
        node.key = key
        # The uploaded documents placed there follow (38 §11).
        for doc in session.scalars(
            select(BizDoc).where(
                BizDoc.business_project_id == node.business_project_id, BizDoc.imported.is_(True)
            )
        ):
            if moved.keys() & set(doc.scope or []):
                doc.scope = [moved.get(k, k) for k in doc.scope]
    node.name = name


def delete_node(session: Session, node: BizNode) -> list[BizNode]:
    """Only an empty one the knowledge does not hold; a module with its functions."""
    ids = [node.id, *(c.id for c in under(session, node))]
    return delete_nodes(session, node.business_project_id, ids, sources=0)[0]


def delete_nodes(
    session: Session, bp_id: int, ids: list[int], *, sources: int
) -> tuple[list[BizNode], list[tuple[BizSource, str]]]:
    """These modules / functions and the `sources` inside them: exactly what the user was shown,
    all of it or nothing. One the knowledge holds stays (it is deleted there first). Deleted
    sources are hidden and keep their history (§10.1). Returns what went, each source with the
    key of the node it was under."""
    tree_nodes = {n.id: n for n in nodes(session, bp_id)}
    wanted = set(ids)
    if not wanted <= tree_nodes.keys():
        raise Refused("có mục không còn trong cây: tải lại rồi chọn lại")
    if any(n.parent_id in wanted and n.id not in wanted for n in tree_nodes.values()):
        raise Refused("module đã chọn còn chức năng chưa chọn: tải lại rồi chọn lại")
    gone = [n for n in tree_nodes.values() if n.id in wanted]
    keys = {i["key"] for i in kb.current_items(session, bp_id)}
    kept = [n.name for n in gone if n.key in keys]
    if kept:
        raise Refused(f"{_names(kept)} đã có trong kho nghiệp vụ: xoá ở tab Kho nghiệp vụ trước")
    inside = entries_of(session, BizSource.node_id.in_(wanted))
    if inside and not sources:
        raise Refused(f"còn {len(inside)} nguồn bên trong: chuyển hoặc xoá nguồn trước")
    if len(inside) != sources:
        raise Refused(f"bên trong hiện có {len(inside)} nguồn, không phải {sources}: xem lại")
    for item in inside:
        busy(item)
    taken = [(item.source, tree_nodes[item.source.node_id or 0].key) for item in inside]
    now = datetime.now(UTC)
    for source, _ in taken:
        source.deleted_at, source.watch = now, False
    session.flush()
    session.execute(  # every source left there is hidden: it outlives the node
        update(BizSource).where(BizSource.node_id.in_(wanted)).values(place="inbox", node_id=None)
    )
    session.execute(delete(BizNode).where(BizNode.id.in_(wanted)))
    return gone, taken


def _names(names: list[str], shown: int = 3) -> str:
    more = len(names) - shown
    return ", ".join(f"“{n}”" for n in names[:shown]) + (f" và {more} mục khác" if more > 0 else "")


def _idle(session: Session, node_ids: list[int]) -> None:
    for entry in entries_of(session, BizSource.node_id.in_(node_ids)):
        busy(entry)


# -- sources and their status --------------------------------------------------------------------


@dataclass
class Entry:
    """A source with its newest version and the import that version is in."""

    source: BizSource
    version: BizSourceVersion
    imported: BizImport | None

    @property
    def status(self) -> str:
        found = status_of(self.version, self.imported.status if self.imported else None)
        return KEPT if found == NEW and self.source.keep_only else found


def status_of(
    version: BizSourceVersion, import_status: str | None, now: datetime | None = None
) -> str:
    if version.state == "queued":
        lost = version.created_at < (now or datetime.now(UTC)) - READ_STALE
        return UNREADABLE if lost else WORKING
    if version.state == "failed":
        return UNREADABLE
    if (version.meta or {}).get("split"):
        return SPLIT  # this content; a new version of the source waits again
    if version.kb_version is not None:
        return IN_KB
    if import_status in IMPORT_ACTIVE:
        return WORKING
    if import_status in ("ready", "review"):
        return REVIEW
    return NEW


def entries_of(session: Session, *where: Any) -> list[Entry]:
    """Sources not deleted, newest first, each with its newest version (texts not loaded)."""
    newest = (
        select(BizSourceVersion.source_id, func.max(BizSourceVersion.number).label("number"))
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .where(BizSource.deleted_at.is_(None), *where)
        .group_by(BizSourceVersion.source_id)
        .subquery()
    )
    rows = session.execute(
        select(BizSource, BizSourceVersion, BizImport)
        .join(newest, newest.c.source_id == BizSource.id)
        .join(
            BizSourceVersion,
            (BizSourceVersion.source_id == newest.c.source_id)
            & (BizSourceVersion.number == newest.c.number),
        )
        .outerjoin(BizImport, BizImport.id == BizSourceVersion.import_id)
        .order_by(BizSource.id.desc())
        .limit(MAX_SOURCES)
    )
    return [Entry(s, v, i) for s, v, i in rows]


def entry(session: Session, source: BizSource) -> Entry:
    return entries_of(session, BizSource.id == source.id)[0]


def busy(item: Entry) -> None:
    """A source being read or waiting for approval is not moved, replaced or deleted."""
    if item.status == WORKING:
        raise Refused(f"“{item.source.name}” đang được xử lý: đợi xong rồi thử lại")
    if item.status == REVIEW:
        raise Refused(
            f"“{item.source.name}” đang chờ duyệt (import #{item.version.import_id}): "
            "duyệt hoặc bỏ import trước"
        )


def room_for(session: Session, bp_id: int, user_id: int, source_id: int | None) -> str | None:
    """Why no more content may be kept now; None when it may."""
    if source_id is not None:
        count = session.scalar(
            select(func.count())
            .select_from(BizSourceVersion)
            .where(BizSourceVersion.source_id == source_id)
        )
        if int(count or 0) >= VERSIONS_MAX:
            return f"nguồn này đã có {VERSIONS_MAX} bản: thêm thành nguồn mới"
    today = session.scalar(
        select(func.count())
        .select_from(BizSourceVersion)
        .where(
            BizSourceVersion.created_by == user_id,
            BizSourceVersion.created_at >= datetime.now(UTC) - timedelta(days=1),
        )
    )
    if int(today or 0) >= ADDS_PER_DAY:
        return f"tối đa {ADDS_PER_DAY} nguồn hoặc bản mới mỗi người mỗi ngày"
    size = func.coalesce(func.octet_length(BizSourceVersion.data), 0) + func.coalesce(
        func.octet_length(BizSourceVersion.text), 0
    )
    stored = session.scalar(
        select(func.sum(size))
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .where(BizSource.business_project_id == bp_id)
    )
    files = session.scalar(
        select(func.sum(BizSourceFile.size))
        .join(BizSourceVersion, BizSourceVersion.id == BizSourceFile.version_id)
        .join(BizSource, BizSource.id == BizSourceVersion.source_id)
        .where(BizSource.business_project_id == bp_id)
    )
    if int(stored or 0) + int(files or 0) >= STORED_MAX:
        return "dự án đã dùng hết 1 GB lưu nguồn"
    return None


def add_version(
    session: Session,
    source: BizSource,
    user_id: int | None,
    *,
    meta: dict[str, Any],
    text: str | None = None,
    data: bytes | None = None,
    digest: str | None = None,
    state: str = "ready",
    files: list[Kept] | None = None,
) -> BizSourceVersion:
    last = session.scalar(
        select(func.max(BizSourceVersion.number)).where(BizSourceVersion.source_id == source.id)
    )
    row = BizSourceVersion(
        source_id=source.id,
        number=int(last or 0) + 1,
        state=state,
        meta=meta,
        text=text,
        data=data,
        chars=len(text or ""),
        digest=digest,
        created_by=user_id,
        created_at=datetime.now(UTC),
    )
    session.add(row)
    session.flush()
    session.add_all(
        BizSourceFile(
            version_id=row.id, n=f.n, name=f.name, mime=f.mime, size=len(f.data), data=f.data
        )
        for f in files or []
    )
    session.flush()
    return row


@dataclass
class Count:
    total: int = 0
    pending: int = 0  # not in the knowledge yet: new or unreadable
    ready: int = 0  # of those, what a push would send
    working: int = 0
    review: int = 0

    def add(self, status: str) -> None:
        self.total += 1
        self.pending += status in (NEW, UNREADABLE)
        self.ready += status == NEW
        self.working += status == WORKING
        self.review += status == REVIEW


@dataclass
class Tree:
    nodes: list[BizNode] = field(default_factory=list)
    inbox: Count = field(default_factory=Count)
    common: Count = field(default_factory=Count)
    counts: dict[int, Count] = field(default_factory=dict)  # a module's include its functions


def tree(session: Session, bp_id: int) -> Tree:
    out = Tree(nodes=nodes(session, bp_id))
    parents = {n.id: n.parent_id for n in out.nodes}
    out.counts = {n.id: Count() for n in out.nodes}
    for e in entries_of(session, BizSource.business_project_id == bp_id):
        status, node_id = e.status, e.source.node_id
        if e.source.place == "inbox":
            out.inbox.add(status)
        elif e.source.place == "common":
            out.common.add(status)
        elif node_id in out.counts:
            out.counts[node_id].add(status)
            parent = parents.get(node_id)
            if parent in out.counts:
                out.counts[parent].add(status)
    return out


# -- into the knowledge ----------------------------------------------------------------------------


def split(text: str, limit: int = PIECE_CHARS) -> list[str]:
    """A long text in pieces of at most `limit`, cut between paragraphs (or lines) when there
    is one near the end."""
    out = []
    while len(text) > limit:
        floor = limit * 5 // 6
        cut = max(text.rfind("\n\n", floor, limit), text.rfind("\n#", floor, limit))
        if cut < 0:
            cut = text.rfind("\n", floor, limit)
        if cut < 0:
            cut = limit
        out.append(text[:cut])
        text = text[cut:]
    out.append(text)
    return [t for t in out if t.strip()]


def pieces(chars: int) -> int:
    """At most how many pieces `split` makes of a text that long."""
    return max(1, -(-chars // (PIECE_CHARS * 5 // 6)))


@dataclass(frozen=True)
class Load:
    """How much of a push is taken, packed as `push.batches` packs it: texts one after another
    into calls of BATCH_CHARS, pictures by BATCH_IMAGES, both in the same calls."""

    calls: int = 0
    size: int = 0  # of the last call
    images: int = 0

    def text(self, chars: int) -> "Load":
        sizes = [chars] if chars <= PIECE_CHARS else [PIECE_CHARS] * pieces(chars)
        calls, size = self.calls, self.size
        for n in sizes:
            if not calls or size + n > BATCH_CHARS:
                calls, size = calls + 1, 0
            size += n
        return Load(calls, size, self.images)

    @property
    def batches(self) -> int:
        return max(1, self.calls, -(-self.images // BATCH_IMAGES))


def choose(waiting: list[Entry]) -> tuple[list[Entry], int]:
    """What one push takes of the sources waiting, oldest first: at most PUSH_SOURCES of them
    and what MAX_BATCHES model calls can read. The rest stays for the next push."""
    load = Load()
    taken: list[Entry] = []
    for e in sorted(waiting, key=lambda e: e.source.id):
        if len(taken) >= PUSH_SOURCES:
            break
        if e.version.meta.get("mime"):
            more = Load(load.calls, load.size, load.images + 1)
        else:
            more = load.text(e.version.chars)
        if taken and more.batches > MAX_BATCHES:
            continue
        load = more
        taken.append(e)
    return taken, load.batches


def plain_ok(entry: Entry) -> bool:
    """§12: whether a push without the model can put this source in: a text or a picture, as it
    is. Code is read at push time only for the model, never kept."""
    meta = entry.version.meta or {}
    return entry.source.type != "code" and (bool(meta.get("mime")) or entry.version.chars > 0)


def waiting(session: Session, bp_id: int, place: str, node: BizNode | None) -> list[Entry]:
    """The sources a push on this place would send: read, not in the knowledge."""
    where: list[Any] = [BizSource.business_project_id == bp_id, BizSource.place == place]
    if node is not None:
        ids = [node.id, *(c.id for c in under(session, node))]
        where.append(BizSource.node_id.in_(ids))
    return [e for e in entries_of(session, *where) if e.status == NEW]


def retryable(session: Session, row: BizImport) -> None:
    """A failed push runs again only on sources that are still as it took them."""
    wanted = list((row.input or {}).get("source_versions") or [])
    if not wanted:
        return
    source_ids = select(BizSourceVersion.source_id).where(BizSourceVersion.id.in_(wanted))
    kept = select(BizSource.id).where(BizSource.id.in_(source_ids), BizSource.keep_only.is_(True))
    if session.scalar(kept.limit(1)) is not None:
        raise Refused("có nguồn đã chuyển sang chỉ lưu trữ: bấm Đưa vào kho lại cho các nguồn khác")
    now = {
        e.version.id
        for e in entries_of(session, BizSource.id.in_(source_ids))
        if e.version.import_id == row.id
    }
    if set(wanted) - now:
        raise Refused("nguồn đã đổi, bị xoá hoặc đã vào import khác: bấm Đưa vào kho lại")


def applied(session: Session, row: BizImport, number: int) -> None:
    session.execute(
        update(BizSourceVersion)
        .where(BizSourceVersion.import_id == row.id)
        .values(kb_version=number, approved_version=number)
    )


def released(session: Session, row: BizImport, *, forget: bool = False) -> None:
    """The import was dropped: its sources wait again. `forget`: also those it had put in the
    knowledge, when what they put there was taken out with it."""
    values: dict[str, Any] = {"import_id": None}
    if forget:
        values["kb_version"] = values["approved_version"] = None
    session.execute(
        update(BizSourceVersion).where(BizSourceVersion.import_id == row.id).values(**values)
    )
    taken = list((row.input or {}).get("source_versions") or [])
    if forget and taken and row.applied_version is not None:
        # A source moved since is no longer tied to the import; what it was approved for went too.
        session.execute(
            update(BizSourceVersion)
            .where(
                BizSourceVersion.id.in_(taken),
                BizSourceVersion.approved_version == row.applied_version,
            )
            .values(approved_version=None)
        )


def items_from(session: Session, items: list[dict[str, Any]], rows: list[BizSource]) -> list[str]:
    """The keys of what these sources put in the knowledge: an item is a source's when it names
    the source and sits where the source is (§12.9)."""
    keys: list[str] = []
    for row in rows:
        root: str | None = None
        if row.place == "common":
            root = kb.COMMON_KEY
        elif row.node_id is not None:
            node = session.get(BizNode, row.node_id)
            root = node.key if node else None
        keys += kb.from_source(items, row.name, root)
    return keys
