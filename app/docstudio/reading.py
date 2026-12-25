"""Reading a source of the library in the background (docs/specs/35 §10.3): web pages, Figma,
code at a commit; where the model would put a source nobody has placed; and the daily check of
the public pages being watched. The network and the model work hold no transaction."""

import hashlib
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, undefer

from app.collector.gitlab.client import GitLabClient, GitLabError
from app.docs.synthesis import (
    IMAGE_EXT,
    ClientFactory,
    LinkError,
    Shot,
    WebFetch,
    gitlab_target,
    read_gitlab,
)
from app.docstudio import ai, figma, jobs, kb, library, originals
from app.models import (
    AuditLog,
    BizNode,
    BizSource,
    BizSourceVersion,
    BusinessProject,
    Connection,
    Project,
)
from app.notifications.inbox import notify
from app.review.checkout import is_sensitive
from app.review.providers.base import LLMProvider

log = logging.getLogger(__name__)

TEXT_MAX = 400_000  # of one source (importers.MAX_TEXT_CHARS)
CODE_FILES = 40
CODE_FILE_BYTES = 200_000  # one file; a longer one is left out
CODE_CHARS = 300_000  # one code source
TREE_FILES = 20_000
# fmt: off
CODE_KINDS = frozenset({
    ".py", ".java", ".kt", ".kts", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue",
    ".svelte", ".go", ".rs", ".rb", ".php", ".cs", ".c", ".h", ".cc", ".cpp", ".hpp", ".m",
    ".swift", ".scala", ".groovy", ".dart", ".sql", ".graphql", ".proto", ".html", ".htm",
    ".css", ".scss", ".less", ".xml", ".yml", ".yaml", ".toml", ".ini", ".properties", ".md",
    ".txt", ".feature", ".robot", ".sh", ".ps1", ".tf", ".json",
})
# fmt: on
WEB_KINDS = frozenset({".html", ".htm", ".md", ".txt", ".xml"})  # read as pages
DOC_FILES = (".md", ".markdown", ".txt", ".adoc", ".rst")
SUGGEST_CHARS = 8_000  # of a source, enough to tell what it is about
SUGGEST_PER_DAY = 100  # a person
SUGGEST_ACTION = "docstudio.suggest"
SUGGEST_TIMEOUT_S = 120.0
JOB_TIMEOUT_S = 600
WATCH_EVERY = timedelta(hours=23)
WATCH_PER_TICK = 40
WATCH_GAP_S = 1.0  # between two pages: no burst on one site


def digest(text: str | bytes) -> str:
    """The content, spacing aside: a page that only moved its blanks has not changed."""
    raw = " ".join(text.split()).encode() if isinstance(text, str) else text
    return hashlib.sha256(raw).hexdigest()[:32]


# -- code -----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Repo:
    """A repo of the dự án as plain values, read before the transaction is closed."""

    connection: Connection
    external_id: int
    path: str
    default_branch: str


def repo_of(session: Session, bp_id: int, project_id: int | None) -> Repo:
    """AGENTS.md: a repo that keeps its code from outside LLMs is no source."""
    row = session.get(Project, project_id) if project_id is not None else None
    if row is None or row.business_project_id != bp_id or not row.tracked:
        raise LinkError("repo không thuộc dự án này")
    if row.allow_external_llm is False or row.review_enabled is False:
        raise LinkError(f"repo {row.path_with_namespace} không cho gửi code tới LLM")
    connection = session.get(Connection, row.connection_id)
    if connection is None:
        raise LinkError("repo không còn kết nối")
    return Repo(connection, row.external_id, row.path_with_namespace, row.default_branch or "HEAD")


def clean_path(raw: str) -> str:
    path = raw.replace("\\", "/").strip().strip("/")
    if any(p in ("", ".", "..") for p in path.split("/")) and path:
        raise LinkError("đường dẫn không hợp lệ")
    return path


def clean_ref(raw: str) -> str:
    """A branch, tag or commit as typed; git's own rules refuse the rest."""
    ref = raw.strip()
    if (
        ".." in ref
        or re.search(r"[\s~^:?*\[\\#%]|[\x00-\x1f\x7f]", ref)
        or ref.startswith(("/", "-"))
    ):
        raise LinkError("tên nhánh không hợp lệ")
    return ref


def is_code_link(url: str) -> bool:
    """A link to a source file, whatever serves it: code is added by its repo, never stored."""
    path = PurePosixPath(urlsplit(url).path.lower())
    return path.suffix in CODE_KINDS - WEB_KINDS


def _git_error(exc: GitLabError) -> LinkError:
    if exc.status_code == 404:
        return LinkError("không thấy nhánh hoặc đường dẫn này trong repo")
    return LinkError(f"máy chủ git báo lỗi ({str(exc)[:120]})")


def code_files(paths: list[str], under: str, sensitive: list[str]) -> list[str]:
    """The readable files at or under a path, secrets left out."""
    out = []
    for p in paths:
        if under and p != under and not p.startswith(under + "/"):
            continue
        rel = PurePosixPath(p)
        if rel.suffix.lower() in CODE_KINDS and not is_sensitive(rel, sensitive):
            out.append(p)
    return sorted(out)


def read_code(client: GitLabClient, repo: Repo, meta: dict[str, Any]) -> str:
    """The files of a code source at its commit, one text. Never stored (AGENTS.md). Those too
    long or not text are left out and named in `meta["skipped"]`."""
    parts, size = [], 0
    skipped: list[str] = []
    for path in meta.get("files") or []:
        try:
            body = client.file_capped(repo.external_id, path, str(meta["commit"]), CODE_FILE_BYTES)
        except GitLabError as exc:
            raise _git_error(exc) from None
        if body is None:
            skipped.append(path)
            continue
        part = f"### File `{path}`\n\n{body}"
        size += len(part)
        if size > CODE_CHARS:
            raise LinkError("quá nhiều code cho một nguồn: chọn thư mục hoặc file hẹp hơn")
        parts.append(part)
    if skipped:
        meta["skipped"] = skipped
    if not parts:
        raise LinkError("không có file nào đọc được ở đường dẫn này")
    return "\n\n".join(parts)


def pin_code(
    client: GitLabClient, repo: Repo, meta: dict[str, Any], sensitive: list[str]
) -> dict[str, Any]:
    """The branch as the commit it is at now, the path as the files under it."""
    ref = str(meta.get("ref") or repo.default_branch)
    under = str(meta.get("path") or "")
    try:
        commit = client.commit(repo.external_id, ref)
        sha = str(commit.get("id") or "")
        if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            raise LinkError("không thấy nhánh này trong repo")
        if PurePosixPath(under).suffix.lower() in CODE_KINDS:
            files = code_files([under], under, sensitive)  # one file, no listing
        else:
            paths = client.tree_paths(repo.external_id, sha, TREE_FILES, under=under)
            if len(paths) >= TREE_FILES:
                raise LinkError("thư mục có quá nhiều file: chọn thư mục hẹp hơn")
            files = code_files(paths, under, sensitive)
    except GitLabError as exc:
        raise _git_error(exc) from None
    if not files:
        raise LinkError("không có file code nào ở đường dẫn này")
    if len(files) > CODE_FILES:
        raise LinkError(f"{len(files)} file: mỗi nguồn tối đa {CODE_FILES}, chọn thư mục hẹp hơn")
    return {**meta, "ref": ref, "commit": sha, "files": files}


# -- one source -----------------------------------------------------------------------------------


def clipped(meta: dict[str, Any], text: str) -> dict[str, Any]:
    """The facts of a text, saying so when it was too long to keep whole (§12.12). The readers
    cut at the same length, then drop the blanks at its end."""
    kept = {k: v for k, v in meta.items() if k != "cut"}
    return kept | ({"cut": TEXT_MAX} if len(text) >= TEXT_MAX - 100 else {})


@dataclass
class Read:
    text: str = ""
    title: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    keep: bool = True  # False: only its size and digest are stored (code)


def read_source(
    session: Session,
    bp_id: int,
    source_type: str,
    meta: dict[str, Any],
    *,
    web: WebFetch,
    gitlab: ClientFactory,
    figma_read: WebFetch,
    sensitive: list[str],
) -> Read:
    """Its content now; LinkError with a message for the user when it cannot be read. The
    session's transaction is closed before anything is fetched."""
    if source_type == "code":
        repo = repo_of(session, bp_id, meta.get("project_id"))
        git = gitlab(repo.connection)  # before the rollback, which expires the connection
        session.rollback()
        with git as client:
            pinned = pin_code(client, repo, meta, sensitive)
            text = read_code(client, repo, pinned)
        return Read(text=text, meta=pinned, keep=False)
    url = str(meta.get("url") or "")
    if source_type == "mockup":
        session.rollback()
        try:
            title, text = figma_read(url)
        except figma.FigmaError as exc:
            raise LinkError(str(exc)) from None
        return Read(text=text[:TEXT_MAX], title=title, meta=clipped(meta, text))
    target = gitlab_target(session, bp_id, url)
    reader = gitlab(target.connection) if target is not None else None
    session.rollback()
    if target is not None and reader is not None:
        if target.kind == "file" and not target.path.lower().endswith(DOC_FILES):
            raise LinkError("đây là file code: thêm bằng loại Code để không lưu nội dung")
        with reader as client:
            title, text = read_gitlab(target, client)
    else:
        try:
            title, text = web(url)
        except ValueError as exc:  # importers.ImportError_
            raise LinkError(str(exc)[:300]) from None
    text = text.replace("\x00", "")
    if not text.strip():
        raise LinkError("trang không có nội dung chữ")
    return Read(text=text[:TEXT_MAX], title=title, meta=clipped(meta, text))


def run_source(
    session: Session,
    version_id: int,
    *,
    read: Callable[[int, str, dict[str, Any]], Read],
    suggest: Callable[[BizSource, BizSourceVersion, str], None] | None = None,
) -> str:
    """Read a queued version, then ask where an unplaced source belongs."""
    version = session.get(BizSourceVersion, version_id)
    source = session.get(BizSource, version.source_id) if version is not None else None
    if version is None or source is None or source.deleted_at is not None:
        return "gone"
    text = ""
    if version.state == "queued":
        source_id, name, bp_id = source.id, source.name, source.business_project_id
        try:
            got = read(bp_id, source.type, dict(version.meta or {}))
        except LinkError as exc:
            settle(session, version_id, state="failed", error=str(exc)[:500])
            no_suggestion(session, source_id)
            return "failed"
        text = got.text
        done = settle(
            session,
            version_id,
            state="ready",
            error=None,
            meta=got.meta,
            text=got.text if got.keep else None,
            chars=len(got.text),
            digest=digest(got.text),
        )
        if not done:
            return "gone"
        if got.title and name == shown_url(str(got.meta.get("url") or "")):
            session.execute(
                update(BizSource)
                .where(BizSource.id == source_id, BizSource.name == name)
                .values(name=kb.clean_text(got.title, kb.TITLE_MAX) or name)
            )
            session.commit()
    version = session.get(BizSourceVersion, version_id, options=[undefer(BizSourceVersion.text)])
    source = session.get(BizSource, version.source_id) if version is not None else None
    if version is None or source is None or version.state != "ready":
        return "gone"
    asked = (source.suggestion or {}).get("status") == "queued"  # §12: only when asked for
    if suggest is not None and asked and source.place == "inbox" and source.deleted_at is None:
        suggest(source, version, text or version.text or "")
    return "ready"


def shown_url(url: str) -> str:
    """A link as named to people and to the model: a token may sit in its query string."""
    from app.assistant.importers import safe_source

    return safe_source(url)[: kb.TITLE_MAX] if url else ""


def no_suggestion(session: Session, source_id: int) -> None:
    """Nothing will be suggested for it any more: the person chooses the place."""
    session.execute(
        update(BizSource)
        .where(
            BizSource.id == source_id,
            BizSource.suggestion["status"].astext == "queued",
        )
        .values(suggestion={"status": "skipped"})
    )
    session.commit()


def settle(session: Session, version_id: int, **values: Any) -> bool:
    done = session.execute(
        update(BizSourceVersion)
        .where(BizSourceVersion.id == version_id, BizSourceVersion.state == "queued")
        .values(**values)
    )
    session.commit()
    return bool(done.rowcount)  # type: ignore[attr-defined]


# -- where it belongs (§10.3) ---------------------------------------------------------------------


def asker(source: BizSource, version: BizSourceVersion) -> int | None:
    """Who the suggestion is counted and paid for: whoever pressed "Nhờ AI đề xuất", else the
    one who added the source with the box ticked."""
    by = (source.suggestion or {}).get("by")
    return int(by) if isinstance(by, int) else version.created_by


def suggestions_today(session: Session, user_id: int | None) -> int:
    asked = session.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(
            AuditLog.action == SUGGEST_ACTION,
            AuditLog.actor_user_id == user_id,
            AuditLog.at >= datetime.now(UTC) - timedelta(days=1),
        )
    )
    return int(asked or 0)


def suggest_place(
    session: Session,
    source: BizSource,
    version: BizSourceVersion,
    text: str,
    *,
    provider: Callable[[], LLMProvider],
    allowed: Callable[[int], bool],
    over_budget: Callable[[], bool],
    audit_cost: Callable[[float, str], None],
) -> str:
    """Asks the model for one place, kept on the source until somebody takes it or chooses
    another. Costs nothing more than a small call; out of its limits, the person just chooses."""
    source_id, bp_id = source.id, source.business_project_id
    user_id = asker(source, version)

    def keep(value: dict[str, Any]) -> str:
        session.execute(
            update(BizSource)
            .where(BizSource.id == source_id, BizSource.place == "inbox")
            .values(suggestion=value)
        )
        session.commit()
        return str(value["status"])

    if (
        suggestions_today(session, user_id) >= SUGGEST_PER_DAY
        or not allowed(bp_id)
        or over_budget()
    ):
        return keep({"status": "skipped"})
    meta = dict(version.meta or {})
    shots: list[Shot] = []
    if meta.get("mime"):
        data = session.scalar(
            select(BizSourceVersion.data).where(BizSourceVersion.id == version.id)
        )
        shots = [
            Shot(
                file=f"img-1{IMAGE_EXT.get(str(meta['mime']), '.png')}",
                name=source.name,
                mime=str(meta["mime"]),
                size=len(data or b""),
                data=data or b"",
            )
        ]
    bp = session.get(BusinessProject, bp_id)
    nodes = library.nodes(session, bp_id)
    keys = {n.key for n in nodes}
    if meta.get("url"):
        meta["url"] = shown_url(str(meta["url"]))
    prompt = ai.place_prompt(
        project=bp.name if bp else "",
        nodes=[(n.key, n.name, n.kind) for n in nodes],
        source_type=source.type,
        name=source.name,
        note=source.note,
        meta=meta,
        text=originals.unmark(text)[:SUGGEST_CHARS],
        shots=shots,
    )
    session.rollback()
    try:
        answer = jobs.ask(provider(), prompt, shots)
    except Exception as exc:
        log.warning("docstudio place LLM call failed", extra={"error": exc.__class__.__name__})
        return keep({"status": "failed"})
    from app.api.audit import audit

    audit(session, user_id, SUGGEST_ACTION, f"biz_source:{source_id}", business_project_id=bp_id)
    if answer.cost_usd:
        audit_cost(float(answer.cost_usd), answer.model)
    session.commit()  # paid for, whatever becomes of the answer
    place = ai.read_place(answer.output, keys)
    if place is None:
        return keep({"status": "failed"})
    node_id = session.scalar(
        select(BizNode.id).where(
            BizNode.business_project_id == bp_id, BizNode.key == place.pop("key", None)
        )
    )
    return keep({"status": "ready", **place, "node_id": node_id})


# -- watched pages (§10.1) ------------------------------------------------------------------------


def due_pages(session: Session, now: datetime, limit: int = WATCH_PER_TICK) -> list[int]:
    return list(
        session.scalars(
            select(BizSource.id)
            .where(
                BizSource.watch.is_(True),
                BizSource.type == "web",
                BizSource.deleted_at.is_(None),
                BizSource.changed_at.is_(None),  # already told; until its new version is read
                or_(BizSource.watched_at.is_(None), BizSource.watched_at < now - WATCH_EVERY),
            )
            .order_by(BizSource.watched_at.asc().nulls_first(), BizSource.id)
            .limit(limit)
        )
    )


def check_page(session: Session, source_id: int, fetch: WebFetch, now: datetime) -> str:
    """One watched page against the version kept: its owner is told once when it changed."""
    source = session.get(BizSource, source_id)
    if source is None or source.deleted_at is not None or not source.watch:
        return "gone"
    source.watched_at = now  # before the fetch: a page that kills the job is not tried forever
    entry = library.entry(session, source)
    version_id, state, kept = entry.version.id, entry.version.state, entry.version.digest
    url, bp_id = str((entry.version.meta or {}).get("url") or ""), source.business_project_id
    session.commit()
    if not kept or not url or state != "ready":
        return "skipped"
    try:
        _title, text = fetch(url)
    except ValueError:
        return "unreadable"  # a page down for a day has not changed
    if not text.strip() or digest(text[:TEXT_MAX]) == kept:
        return "same"
    from app.docstudio import service as ds

    ds.lock(session, bp_id)  # a new version may have been read meanwhile
    session.refresh(source)
    settled = source.changed_at is not None or not source.watch or source.deleted_at is not None
    if settled or library.entry(session, source).version.id != version_id:
        session.commit()
        return "same"
    source.changed_at = now
    bp = session.get(BusinessProject, source.business_project_id)
    notify(
        session,
        [source.created_by],
        kind="docstudio.page_changed",
        title=f"Trang nguồn đã đổi: {source.name}"[:200],
        body=f"DocStudio {bp.name if bp else ''}: đọc lại trang rồi đưa vào kho nếu cần.",
        link=f"/docstudio?project={source.business_project_id}&tab=imports&source={source.id}",
        ref=f"biz_source:{source.id}",
    )
    session.commit()
    return "changed"


# -- jobs -----------------------------------------------------------------------------------------


def _web() -> WebFetch:
    from app.assistant import importers
    from app.config import get_settings

    hosts = importers.hosts_of(get_settings().assistant_url_hosts)

    def fetch(url: str) -> tuple[str, str]:
        try:
            return importers.from_url(url, hosts)
        except importers.ImportError_ as exc:
            if "không tải được" not in str(exc):
                raise
            time.sleep(2.0)  # a connection that failed is tried once more
            return importers.from_url(url, hosts)

    return fetch


def job_id(version_id: int) -> str:
    return f"biz-source-{version_id}"


def source_job(version_id: int) -> str:
    """Worker entry point (the asked-for queue)."""
    from app.collector.sync import client_factory
    from app.config import get_settings
    from app.crypto import secret_box
    from app.docstudio import service as ds
    from app.review.providers import build_provider

    tuned, session = jobs.worker()
    settings = get_settings()
    with session:
        session.commit()

        def read(bp_id: int, source_type: str, meta: dict[str, Any]) -> Read:
            return read_source(
                session,
                bp_id,
                source_type,
                meta,
                web=_web(),
                gitlab=client_factory(secret_box()),
                figma_read=lambda url: figma.fetch(url, settings.figma_token.get_secret_value()),
                sensitive=list(settings.sensitive_paths),
            )

        def suggest(source: BizSource, version: BizSourceVersion, text: str) -> None:
            by = asker(source, version)
            suggest_place(
                session,
                source,
                version,
                text,
                provider=lambda: build_provider(tuned, timeout_s=SUGGEST_TIMEOUT_S, max_retries=1),
                allowed=lambda bp_id: ds.llm_open(session, bp_id),
                over_budget=jobs.over(session, settings),
                audit_cost=jobs.paid(session, by, f"biz_source_version:{version_id}"),
            )

        try:
            return run_source(session, version_id, read=read, suggest=suggest)
        except Exception:
            log.exception("docstudio source failed", extra={"version_id": version_id})
            session.rollback()
            settle(session, version_id, state="failed", error="Lỗi khi đọc nguồn; thử lại sau.")
            source_id = session.scalar(
                select(BizSourceVersion.source_id).where(BizSourceVersion.id == version_id)
            )
            if source_id is not None:
                no_suggestion(session, source_id)
            raise


def watch_job() -> int:
    """The watched pages due for their daily look; one failing does not stop the others."""
    from app.db import get_sessionmaker

    changed, fetch = 0, _web()
    with get_sessionmaker()() as session:
        due = due_pages(session, datetime.now(UTC))
        for n, source_id in enumerate(due):
            if n:
                time.sleep(WATCH_GAP_S)
            try:
                changed += check_page(session, source_id, fetch, datetime.now(UTC)) == "changed"
            except Exception:
                log.exception("watched page failed", extra={"source_id": source_id})
                session.rollback()
    return changed
