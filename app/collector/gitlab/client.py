"""GitLab REST v4 client: pagination, retry with backoff, rate limit, timeout (docs/specs/04)."""

import logging
import random
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from email.utils import parsedate_to_datetime
from itertools import islice
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from app.models.source import ALL_BRANCHES
from app.ratelimit import RateLimiter

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}
PER_PAGE = 100


class ArchiveTooLarge(Exception):
    """The repository archive exceeds DEEP_REVIEW_MAX_ARCHIVE_MB."""


class GitLabError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _hook_body(url: str, token: str) -> dict[str, Any]:
    return {
        "url": url,
        "token": token,
        "push_events": True,
        "merge_requests_events": True,
        "pipeline_events": True,
        "enable_ssl_verification": True,
    }


class GitLabClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 5,
        max_per_second: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_retry_after: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = self._make_http(base_url, token, timeout, transport)
        self._max_retries = max_retries
        self._sleep = sleep
        self._timeout = timeout
        self._max_retry_after = max_retry_after  # the longest Retry-After honoured, seconds
        self._clock = clock
        self._deadline: float | None = None  # `clock()` value past which no call is tried
        self._mr_diffs_broken = False  # set once /diffs failed and /changes answered
        self._limiter = RateLimiter(max_per_second, sleep=sleep)

    kind = "gitlab"

    @staticmethod
    def _make_http(
        base_url: str, token: str, timeout: float, transport: httpx.BaseTransport | None
    ) -> httpx.Client:
        return httpx.Client(
            base_url=base_url.rstrip("/") + "/api/v4",
            headers={"PRIVATE-TOKEN": token},
            timeout=timeout,
            transport=transport,
        )

    def _retry_after(self, response: httpx.Response) -> str | bool | None:
        """Whether an error answer is worth another try: False for no, else its Retry-After
        header (None: none given). GitHub's rate limit answers 403 (app/collector/github)."""
        if response.status_code in RETRY_STATUS:
            value: str | None = response.headers.get("Retry-After")
            return value
        return False

    def close(self) -> None:
        self._http.close()

    @contextmanager
    def retries(self, max_retries: int) -> Iterator[None]:
        """Fewer retries for the calls inside: a per-item call whose 5xx is usually permanent
        (GitLab cannot render a huge diff) must not cost ~30 s of backoff each time."""
        saved = self._max_retries
        self._max_retries = min(saved, max_retries)
        try:
            yield
        finally:
            self._max_retries = saved

    @contextmanager
    def deadline(self, seconds: float) -> Iterator[None]:
        """Every call inside, retries and their sleeps included, ends within `seconds`: past
        it a call raises GitLabError instead of trying (or sleeping) again. For a caller someone
        waits on (the MCP server); the collector's calls have no deadline."""
        saved = self._deadline
        end = self._clock() + seconds
        self._deadline = end if saved is None else min(saved, end)
        try:
            yield
        finally:
            self._deadline = saved

    def _left(self) -> float | None:
        return None if self._deadline is None else self._deadline - self._clock()

    def __enter__(self) -> "GitLabClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- transport ---------------------------------------------------------------------------

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(self._max_retries + 1):
            self._limiter.acquire()
            left = self._left()
            if left is not None and left <= 0:
                raise GitLabError(f"{method} {url}: deadline exceeded")
            args = kwargs if left is None else {"timeout": min(self._timeout, left), **kwargs}
            try:
                response = self._http.request(method, url, **args)
            except httpx.TransportError as exc:
                delay = self._backoff(attempt, None)
                if attempt == self._max_retries or not self._may_wait(delay):
                    raise GitLabError(f"{method} {url}: {exc.__class__.__name__}") from exc
                self._sleep(delay)
                continue
            self._limiter.observe(response.headers)
            retry_after = self._retry_after(response) if response.is_error else False
            if retry_after is not False and attempt < self._max_retries:
                delay = min(
                    self._backoff(attempt, retry_after if isinstance(retry_after, str) else None),
                    self._max_retry_after,
                )
                if not self._may_wait(delay):
                    raise GitLabError(
                        f"{method} {url} -> HTTP {response.status_code} (deadline)",
                        response.status_code,
                    )
                log.warning(
                    "gitlab request retried",
                    extra={"status": response.status_code, "url": url, "delay_s": delay},
                )
                self._sleep(delay)
                continue
            if response.is_error:
                raise GitLabError(
                    f"{method} {url} -> HTTP {response.status_code}", response.status_code
                )
            return response
        raise AssertionError("unreachable")  # pragma: no cover

    def _may_wait(self, delay: float) -> bool:
        """A retry after `delay` seconds still starts before the deadline (or there is none)."""
        left = self._left()
        return left is None or delay < left

    @staticmethod
    def _backoff(attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), 120.0)
            except ValueError:
                try:
                    delta = parsedate_to_datetime(retry_after) - datetime.now().astimezone()
                    return min(max(delta.total_seconds(), 0.0), 120.0)
                except (TypeError, ValueError):
                    pass
        return min(2.0**attempt, 60.0) + random.uniform(0, 0.5)  # noqa: S311 - jitter, not crypto

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self.request("GET", path, params=params).json()

    def post(self, path: str, json: dict[str, Any]) -> Any:
        return self.request("POST", path, json=json).json()

    def paginate(self, path: str, params: dict[str, Any] | None = None) -> Iterator[Any]:
        """Yield items across pages: keyset `Link: rel="next"` first, then `X-Next-Page`."""
        query: dict[str, Any] | None = {"per_page": PER_PAGE, **(params or {})}
        url = path
        while True:
            response = self.request("GET", url, params=query)
            yield from response.json()
            next_link = response.links.get("next", {}).get("url")
            if next_link:
                url, query = next_link, None  # the link already carries every parameter
                continue
            next_page = response.headers.get("X-Next-Page")
            if not next_page:
                return
            query = {**(query or {}), "page": next_page}

    # -- endpoints (docs/specs/04) -----------------------------------------------------------

    def current_user(self) -> Any:
        return self.get("/user")

    def project(self, project_id: int) -> Any:
        return self.get(f"/projects/{project_id}")

    def project_by_path(self, path: str) -> Any:
        """A project by its full path (`group/sub/repo`)."""
        return self.get(f"/projects/{quote(path.strip('/'), safe='')}")

    def commits(self, project_id: int, since: datetime | None) -> Iterator[Any]:
        params: dict[str, Any] = {"with_stats": "true", "all": "true"}
        if since:
            params["since"] = since.isoformat()
        return self.paginate(f"/projects/{project_id}/repository/commits", params)

    def commit_diff(self, project_id: int, sha: str, limit: int | None = None) -> list[Any]:
        """The files a commit changed. `limit`: stop reading pages once that many are in, for
        a caller that shows only part of a huge commit."""
        entries = self.paginate(f"/projects/{project_id}/repository/commits/{sha}/diff")
        return list(islice(entries, limit))

    def commit(self, project_id: int, sha: str) -> Any:
        ref = quote(sha, safe="")  # a branch name may hold "/"
        return self.get(f"/projects/{project_id}/repository/commits/{ref}", {"stats": "true"})

    def merge_base(self, project_id: int, refs: list[str]) -> Any:
        """The nearest common ancestor of the refs (a commit); 404 when they share none."""
        return self.get(f"/projects/{project_id}/repository/merge_base", {"refs[]": refs})

    def branches(self, project_id: int, search: str | None = None, limit: int = 100) -> list[Any]:
        """Branches by name match (GitLab sorts by name); newest activity is not sortable here."""
        params: dict[str, Any] = {"per_page": min(limit, 100)}
        if search:
            params["search"] = search
        return list(self.get(f"/projects/{project_id}/repository/branches", params) or [])[:limit]

    def branch_exists(self, project_id: int, name: str) -> bool:
        """Exact lookup (the list endpoint's `search` is a substring match capped at a page)."""
        try:
            self.get(f"/projects/{project_id}/repository/branches/{quote(name, safe='')}")
        except GitLabError as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    def commits_on_ref(
        self,
        project_id: int,
        ref: str,
        since: datetime | None,
        until: datetime | None,
        limit: int,
    ) -> list[Any]:
        """Newest first, at most `limit`, with stats; stops paginating once it has enough.
        `ref` "*" lists every branch (GitLab `all=true`)."""
        out: list[Any] = []
        for item in self.iter_commits_on_ref(project_id, ref, since, until):
            out.append(item)
            if len(out) >= limit:
                break
        return out

    def iter_commits_on_ref(
        self,
        project_id: int,
        ref: str,
        since: datetime | None,
        until: datetime | None,
        skip: int = 0,
    ) -> Iterator[Any]:
        """The same list one commit at a time, a page fetched only when it is reached: for a
        caller that filters and cannot say beforehand how far back it has to read. `skip`
        leaves out that many of the newest, so a read cut short is taken up where it ended."""
        params: dict[str, Any] = {"with_stats": "true"}
        if skip:
            params["page"] = skip // PER_PAGE + 1
        if ref == ALL_BRANCHES:
            params["all"] = "true"
        else:
            params["ref_name"] = ref
        if since:
            params["since"] = since.isoformat()
        if until:
            params["until"] = until.isoformat()
        items = self.paginate(f"/projects/{project_id}/repository/commits", params)
        return islice(items, skip % PER_PAGE, None)

    def merge_requests(self, project_id: int, updated_after: datetime | None) -> Iterator[Any]:
        params: dict[str, Any] = {"state": "all", "order_by": "updated_at", "sort": "asc"}
        if updated_after:
            params["updated_after"] = updated_after.isoformat()
        return self.paginate(f"/projects/{project_id}/merge_requests", params)

    def open_merge_requests(self, project_id: int, limit: int = 40) -> list[Any]:
        """Open MRs, most recently updated first (for the Telegram picker)."""
        params: dict[str, Any] = {"state": "opened", "order_by": "updated_at", "sort": "desc"}
        out: list[Any] = []
        for item in self.paginate(f"/projects/{project_id}/merge_requests", params):
            out.append(item)
            if len(out) >= limit:
                break
        return out

    def mr_diffs(self, project_id: int, iid: int) -> list[Any]:
        """File entries of an MR. GitLab < 15.7 has no /diffs (404) and some instances answer
        it with HTTP 500 for every MR; /changes returns the same entries under "changes".
        Once /diffs failed that way, this client goes straight to /changes."""
        if not self._mr_diffs_broken:
            try:
                # No retries: a failing /diffs has a fallback right below.
                with self.retries(0):
                    return list(self.paginate(f"/projects/{project_id}/merge_requests/{iid}/diffs"))
            except GitLabError as exc:
                status = exc.status_code or 0
                if status != 404 and status < 500:
                    raise
        changes = self.get(f"/projects/{project_id}/merge_requests/{iid}/changes")
        if not self._mr_diffs_broken:
            self._mr_diffs_broken = True
            log.warning("gitlab /diffs unusable, using /changes", extra={"project": project_id})
        return list(changes.get("changes", []))

    def mr_commits(self, project_id: int, iid: int) -> Iterator[Any]:
        return self.paginate(f"/projects/{project_id}/merge_requests/{iid}/commits")

    def mr_notes(self, project_id: int, iid: int) -> Iterator[Any]:
        return self.paginate(
            f"/projects/{project_id}/merge_requests/{iid}/notes",
            {"sort": "asc", "order_by": "created_at"},
        )

    def mr_approvals(self, project_id: int, iid: int) -> Any:
        return self.get(f"/projects/{project_id}/merge_requests/{iid}/approvals")

    def pipelines(self, project_id: int, updated_after: datetime | None) -> Iterator[Any]:
        params: dict[str, Any] = {}
        if updated_after:
            params["updated_after"] = updated_after.isoformat()
        return self.paginate(f"/projects/{project_id}/pipelines", params)

    def pipeline(self, project_id: int, pipeline_id: int) -> Any:
        return self.get(f"/projects/{project_id}/pipelines/{pipeline_id}")

    # GitLab lists pipelines by update time: an unfinished one shows up again once it changes.
    lists_pipelines_by_creation = False

    def pipeline_run(self, project_id: int, pipeline_id: int) -> Any:
        """One pipeline in full, as the list gives it plus the detail (docs/specs/34 §2.1)."""
        return self.pipeline(project_id, pipeline_id)

    def pipeline_test_summary(self, project_id: int, pipeline_id: int) -> Any:
        """docs/specs/25 §4.2: totals of the pipeline's JUnit reports (empty when none)."""
        return self.get(f"/projects/{project_id}/pipelines/{pipeline_id}/test_report_summary")

    def protected_branches(self, project_id: int) -> Iterator[Any]:
        return self.paginate(f"/projects/{project_id}/protected_branches")

    def labels(self, project_id: int) -> Iterator[Any]:
        return self.paginate(f"/projects/{project_id}/labels", {"include_ancestor_groups": "true"})

    def protect_branch(
        self, project_id: int, branch: str, *, push_access_level: int, merge_access_level: int
    ) -> Any:
        return self.post(
            f"/projects/{project_id}/protected_branches",
            {
                "name": branch,
                "push_access_level": push_access_level,
                "merge_access_level": merge_access_level,
            },
        )

    def unprotect_branch(self, project_id: int, branch: str) -> None:
        self.request(
            "DELETE", f"/projects/{project_id}/protected_branches/{quote(branch, safe='')}"
        )

    def file_exists(self, project_id: int, path: str, ref: str) -> bool:
        try:
            self.request(
                "HEAD",
                f"/projects/{project_id}/repository/files/{quote(path, safe='')}",
                params={"ref": ref},
            )
        except GitLabError as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    def create_file(
        self, project_id: int, path: str, branch: str, content: str, message: str
    ) -> Any:
        return self.post(
            f"/projects/{project_id}/repository/files/{quote(path, safe='')}",
            {"branch": branch, "content": content, "commit_message": message},
        )

    def create_label(self, project_id: int, name: str, color: str, description: str) -> Any:
        return self.post(
            f"/projects/{project_id}/labels",
            {"name": name, "color": color, "description": description},
        )

    # -- deployments (docs/specs/20 §5.2, DORA) ----------------------------------------------

    def environments(self, project_id: int) -> Iterator[Any]:
        """Every environment of the project, with its `tier` (GitLab 13.10+)."""
        return self.paginate(f"/projects/{project_id}/environments")

    def deployments(self, project_id: int, updated_after: datetime | None) -> Iterator[Any]:
        params: dict[str, Any] = {"order_by": "updated_at", "sort": "asc"}
        if updated_after:
            params["updated_after"] = updated_after.isoformat()
        return self.paginate(f"/projects/{project_id}/deployments", params)

    def issues(
        self, project_id: int, updated_after: datetime | None, **filters: Any
    ) -> Iterator[Any]:
        """Issues of the project matching `filters` (issue_type=incident, labels=...)."""
        params: dict[str, Any] = {"scope": "all", "state": "all", **filters}
        if updated_after:
            params["updated_after"] = updated_after.isoformat()
        return self.paginate(f"/projects/{project_id}/issues", params)

    def issue_closed_by(self, project_id: int, iid: int) -> Iterator[Any]:
        """MRs that close the issue when merged (its fix)."""
        return self.paginate(f"/projects/{project_id}/issues/{iid}/closed_by")

    def deployment_merge_requests(self, project_id: int, deployment_id: int) -> Iterator[Any]:
        return self.paginate(f"/projects/{project_id}/deployments/{deployment_id}/merge_requests")

    def user(self, user_id: int) -> Any:
        return self.get(f"/users/{user_id}")

    def user_by_username(self, username: str) -> Any | None:
        users = self.get("/users", {"username": username})
        return users[0] if isinstance(users, list) and users else None

    def project_member(self, project_id: int, user_id: int) -> Any:
        """One member of the project (inherited included): works where /users/:id is closed."""
        return self.get(f"/projects/{project_id}/members/all/{user_id}")

    def project_members(self, project_id: int) -> Iterator[Any]:
        """Everyone with access to the project, inherited group members included."""
        return self.paginate(f"/projects/{project_id}/members/all", {"per_page": 100})

    def merge_request(self, project_id: int, iid: int) -> Any:
        return self.get(f"/projects/{project_id}/merge_requests/{iid}")

    def commit_merge_requests(self, project_id: int, sha: str) -> list[Any]:
        return list(
            self.paginate(f"/projects/{project_id}/repository/commits/{sha}/merge_requests")
        )

    def archive(
        self, project_id: int, sha: str, dest: Path, max_bytes: int, path: str | None = None
    ) -> int:
        """Stream `archive.tar.gz?sha=` to `dest`; stops (ArchiveTooLarge) past max_bytes.
        `path`: only that folder of the repository.

        One attempt: a multi-megabyte download is not retried blindly, the caller falls back.
        """
        self._limiter.acquire()
        total = 0
        params = {"sha": sha, **({"path": path} if path else {})}
        try:
            with self._http.stream(
                "GET", f"/projects/{project_id}/repository/archive.tar.gz", params=params
            ) as response:
                if response.is_error:
                    raise GitLabError(
                        f"GET archive -> HTTP {response.status_code}", response.status_code
                    )
                with open(dest, "wb") as out:
                    for piece in response.iter_bytes():
                        total += len(piece)
                        if total > max_bytes:
                            raise ArchiveTooLarge(f"archive larger than {max_bytes} bytes")
                        out.write(piece)
        except httpx.TransportError as exc:
            raise GitLabError(f"GET archive: {exc.__class__.__name__}") from exc
        return total

    def tree_paths(
        self, project_id: int, ref: str, limit: int = 5000, under: str = ""
    ) -> list[str]:
        """Paths of the files at `ref` (recursive), at most `limit` of them; `under`: only those
        of that folder. A failure part way raises GitLabError carrying what was read so far as
        `partial`."""
        out: list[str] = []
        params = {"ref": ref, "recursive": "true", "per_page": 100}
        if under:
            params["path"] = under
        try:
            for entry in self.paginate(f"/projects/{project_id}/repository/tree", params):
                if isinstance(entry, dict) and entry.get("type") == "blob" and entry.get("path"):
                    out.append(str(entry["path"]))
                    if len(out) >= limit:
                        break
        except GitLabError as exc:
            exc.partial = out  # type: ignore[attr-defined]
            raise
        return out

    def root_tree_id(self, project_id: int, ref: str, name: str, max_pages: int = 20) -> str | None:
        """The git tree id of the top-level folder `name` at `ref` (None: no such folder),
        paging through the root listing (100 entries a page)."""
        for page in range(1, max_pages + 1):
            entries = self.get(
                f"/projects/{project_id}/repository/tree",
                {"ref": ref, "per_page": 100, "page": page},
            )
            if not isinstance(entries, list):
                return None
            for entry in entries:
                if (
                    isinstance(entry, dict)
                    and entry.get("name") == name
                    and entry.get("type") == "tree"
                ):
                    return str(entry.get("id") or "") or None
            if len(entries) < 100:
                return None
        return None

    def create_branch(self, project_id: int, name: str, ref: str) -> Any:
        return self.post(
            f"/projects/{project_id}/repository/branches", {"branch": name, "ref": ref}
        )

    def commit_files(
        self,
        project_id: int,
        branch: str,
        message: str,
        files: dict[str, str],
        *,
        fresh: bool = False,
    ) -> str:
        """One commit on `branch` writing each file (created or replaced); returns its sha
        (docs/specs/35 §5: DocStudio's automation scripts). `fresh`: the branch was just made,
        so a folder listing per folder tells what exists instead of one request per file."""
        actions = []
        for path, content in sorted(files.items()):
            exists = (
                self._probably_exists(project_id, path, branch)
                if fresh
                else self.file_exists(project_id, path, branch)
            )
            actions.append(
                {"action": "update" if exists else "create", "file_path": path, "content": content}
            )
        out = self.post(
            f"/projects/{project_id}/repository/commits",
            {"branch": branch, "commit_message": message, "actions": actions},
        )
        return str(out.get("id") or "")

    def _probably_exists(self, project_id: int, path: str, branch: str) -> bool:
        """On a fresh branch a file exists only if the target already had it: one tree read
        of its folder tells, instead of one request per file."""
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        cache = self.__dict__.setdefault("_tree_cache", {})
        key = (project_id, branch, folder)
        if key not in cache:
            try:
                cache[key] = {
                    str(e.get("path"))
                    for e in self.paginate(
                        f"/projects/{project_id}/repository/tree",
                        {"path": folder, "ref": branch},
                    )
                }
            except GitLabError as exc:
                if exc.status_code != 404:
                    raise
                cache[key] = set()
        return path in cache[key]

    def find_merge_request(self, project_id: int, source: str, target: str) -> str:
        """The open MR from `source` to `target`, if any (its web URL, else "")."""
        found = self.get(
            f"/projects/{project_id}/merge_requests",
            {"source_branch": source, "target_branch": target, "state": "opened"},
        )
        return str(found[0].get("web_url") or "") if found else ""

    def create_merge_request(
        self, project_id: int, source: str, target: str, title: str, description: str
    ) -> str:
        """Opens an MR; returns its web URL."""
        out = self.post(
            f"/projects/{project_id}/merge_requests",
            {
                "source_branch": source,
                "target_branch": target,
                "title": title,
                "description": description,
                "remove_source_branch": True,
            },
        )
        return str(out.get("web_url") or "")

    def _raw_request(self, project_id: int, path: str, ref: str) -> tuple[str, dict[str, Any]]:
        encoded = quote(path, safe="")
        url = f"/projects/{project_id}/repository/files/{encoded}/raw"
        return url, {"params": {"ref": ref}}

    def file_capped(self, project_id: int, path: str, ref: str, max_bytes: int) -> str | None:
        """A file's text without ever holding more than `max_bytes` of it; None when it is
        larger or not text."""
        url, kwargs = self._raw_request(project_id, path, ref)
        for attempt in range(3):
            self._limiter.acquire()
            data = bytearray()
            try:
                with self._http.stream("GET", url, **kwargs) as response:
                    status = response.status_code
                    if not response.is_error:
                        for piece in response.iter_bytes():
                            data.extend(piece)
                            if len(data) > max_bytes or b"\x00" in piece:
                                return None
                        return data.decode("utf-8", errors="replace")
                error = GitLabError(f"GET file -> HTTP {status}", status)
                if status != 429 and status < 500:
                    raise error
            except httpx.TransportError as exc:
                error = GitLabError(f"GET file: {exc.__class__.__name__}")
            if attempt == 2:
                raise error
            time.sleep(2.0 * (attempt + 1))
        return None

    def file_raw(self, project_id: int, path: str, ref: str) -> str:
        encoded = quote(path, safe="")
        response = self.request(
            "GET", f"/projects/{project_id}/repository/files/{encoded}/raw", params={"ref": ref}
        )
        return response.text

    def create_mr_note(self, project_id: int, iid: int, body: str) -> Any:
        return self.post(f"/projects/{project_id}/merge_requests/{iid}/notes", {"body": body})

    def update_mr_note(self, project_id: int, iid: int, note_id: int, body: str) -> Any:
        path = f"/projects/{project_id}/merge_requests/{iid}/notes/{note_id}"
        return self.request("PUT", path, json={"body": body}).json()

    def mr_discussions(self, project_id: int, iid: int) -> Iterator[Any]:
        return self.paginate(f"/projects/{project_id}/merge_requests/{iid}/discussions")

    def create_mr_discussion(
        self, project_id: int, iid: int, body: str, position: dict[str, Any]
    ) -> Any:
        """A discussion on a diff line (docs/specs/06, task 6.2)."""
        path = f"/projects/{project_id}/merge_requests/{iid}/discussions"
        return self.post(path, {"body": body, "position": position})

    def group_projects(self, group: str) -> Iterator[Any]:
        """Active projects of a group (numeric id or full path), subgroups included."""
        params = {"include_subgroups": "true", "archived": "false", "with_shared": "false"}
        return self.paginate(f"/groups/{quote(group, safe='')}/projects", params)

    def group_members(self, group: str) -> Iterator[Any]:
        """Direct members of a group (numeric id or full path): not those inherited from its
        parent groups, nor those of its subgroups (docs/specs/31 §20.7)."""
        return self.paginate(f"/groups/{quote(group, safe='')}/members", {"per_page": 100})

    def project_hooks(self, project_id: int) -> list[Any]:
        return list(self.paginate(f"/projects/{project_id}/hooks"))

    def add_project_hook(self, project_id: int, url: str, token: str) -> Any:
        return self.post(f"/projects/{project_id}/hooks", _hook_body(url, token))

    def delete_project_hook(self, project_id: int, hook_id: int) -> None:
        """Idempotent: a hook that is already gone (e.g. a retried DELETE) counts as deleted."""
        try:
            self.request("DELETE", f"/projects/{project_id}/hooks/{hook_id}")
        except GitLabError as exc:
            if exc.status_code != 404:
                raise

    def update_project_hook(self, project_id: int, hook_id: int, url: str, token: str) -> Any:
        path = f"/projects/{project_id}/hooks/{hook_id}"
        return self.request("PUT", path, json=_hook_body(url, token)).json()
