"""GitHub REST client that answers like the GitLab one (docs/specs/34 §2).

`GitHubClient` subclasses `GitLabClient` and keeps its method names: each method calls GitHub
and returns what the GitLab method would (an MR for a pull request, notes from the PR timeline,
pipelines from GitHub Actions runs, GitLab diff entries). The collector, the review, the MR
comment and the inline discussions run unchanged on it. Repositories are addressed by id
(`/repositories/{id}/...`), which survives renames and transfers.

Ids of notes, pipelines, deployments and issues are mapped into a range of their own
(`encode_id`, docs/specs/34 §2.2): those tables key on the source's id, shared with GitLab.
"""

import base64
import gzip
import hashlib
import logging
import os
import tarfile
import tempfile
import time
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from app.collector.gitlab.client import ArchiveTooLarge, GitLabClient, GitLabError
from app.models.source import ALL_BRANCHES

log = logging.getLogger(__name__)

API_VERSION = "2022-11-28"
GITHUB_COM = "github.com"
# docs/specs/34 §2.2: below JIRA_ID_OFFSET (10**15), apart from any GitLab id.
GITHUB_ID_BASE = 5 * 10**14
DEPLOY_LOOKBACK = timedelta(days=7)
ID_KIND_SPAN = 10**13
KIND_ITEM = 0  # issue, workflow run, deployment; a force-push event of a PR timeline
KIND_ISSUE_COMMENT = 1
KIND_REVIEW = 2
KIND_REVIEW_COMMENT = 3
KIND_COMMIT = 4  # a commit of a PR timeline (no id of its own: from its sha)
MAX_PR_FILES = 3000  # GitHub lists at most this many files of a pull request
HOOK_EVENTS = ["push", "pull_request", "workflow_run"]
RUN_CONCLUSION = {
    "success": "success",
    "failure": "failed",
    "timed_out": "failed",
    "startup_failure": "failed",
    "cancelled": "canceled",
    "skipped": "skipped",
    "neutral": "success",
    "action_required": "manual",
    "stale": "canceled",
}
RUN_STATUS = {
    "queued": "pending",
    "waiting": "pending",
    "requested": "pending",
    "pending": "pending",
}
RUN_EVENT = {
    "pull_request": "merge_request_event",
    "pull_request_target": "merge_request_event",
    "workflow_dispatch": "web",
    "repository_dispatch": "api",
}
DEPLOY_STATE = {
    "success": "success",
    "inactive": "success",  # a later deployment replaced it: it did succeed
    "failure": "failed",
    "error": "failed",
    "in_progress": "running",
    "queued": "created",
    "pending": "created",
}
DEPLOY_FINISHED = frozenset({"success", "inactive", "failure", "error"})


class NotSupported(GitLabError):
    """A GitLab feature GitHub has no counterpart for (docs/specs/34 §1)."""

    def __init__(self, what: str) -> None:
        super().__init__(f"{what}: chưa hỗ trợ trên GitHub", 501)


def encode_id(kind: int, github_id: int) -> int:
    return GITHUB_ID_BASE + kind * ID_KIND_SPAN + int(github_id)


def decode_id(value: int) -> tuple[int, int]:
    """(kind, GitHub id) of an id from `encode_id`; a plain GitHub id is (KIND_ITEM, id)."""
    value = int(value)
    if value < GITHUB_ID_BASE:
        return KIND_ITEM, value
    kind, github_id = divmod(value - GITHUB_ID_BASE, ID_KIND_SPAN)
    return kind, github_id


def api_url(base_url: str) -> str:
    """The REST root of a connection whose base URL is the web address (docs/specs/34 §2)."""
    base = base_url.rstrip("/")
    parts = urlsplit(base)
    host = (parts.hostname or "").lower()
    if host in (GITHUB_COM, "www.github.com", "api.github.com"):
        return "https://api.github.com"
    if base.endswith("/api/v3"):
        return base
    return base + "/api/v3"


def web_url(base_url: str) -> str:
    base = base_url.rstrip("/")
    if (urlsplit(base).hostname or "").lower() == "api.github.com":
        return "https://github.com"
    return base.removesuffix("/api/v3")


def _ts(value: Any) -> Any:
    """GitHub's `Z` timestamps as GitLab gives them (ISO 8601 with an offset)."""
    if isinstance(value, str) and value.endswith("Z"):
        return value[:-1] + "+00:00"
    return value


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(_ts(value))
    except (TypeError, ValueError):
        return None


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def user_of(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict) or raw.get("id") is None:
        return None
    login = str(raw.get("login") or raw.get("id"))
    return {
        "id": int(raw["id"]),
        "username": login,
        "name": raw.get("name") or login,
        "public_email": raw.get("email"),
        "avatar_url": raw.get("avatar_url"),
        "web_url": raw.get("html_url"),
        "bot": raw.get("type") == "Bot",
    }


GHOST = {"id": 0, "username": "ghost", "name": "ghost"}


def project_of(raw: dict[str, Any]) -> dict[str, Any]:
    owner = raw.get("owner") or {}
    return {
        "id": int(raw["id"]),
        "name": raw.get("name"),
        "path": raw.get("name"),
        "path_with_namespace": raw.get("full_name"),
        "default_branch": raw.get("default_branch"),
        "web_url": raw.get("html_url"),
        "archived": bool(raw.get("archived")),
        "visibility": "private" if raw.get("private") else "public",
        "namespace": {"full_path": owner.get("login"), "kind": owner.get("type")},
        "description": raw.get("description"),
    }


def commit_of(raw: dict[str, Any]) -> dict[str, Any]:
    """A GitHub commit (list item or detail) as a GitLab commit."""
    info = raw.get("commit") or {}
    author = info.get("author") or {}
    committer = info.get("committer") or {}
    message = info.get("message") or ""
    out: dict[str, Any] = {
        "id": raw.get("sha"),
        "short_id": str(raw.get("sha") or "")[:8],
        "title": message.splitlines()[0] if message else "",
        "message": message,
        "author_name": author.get("name"),
        "author_email": author.get("email"),
        "authored_date": _ts(author.get("date")),
        "committer_name": committer.get("name"),
        "committer_email": committer.get("email"),
        "committed_date": _ts(committer.get("date")),
        "created_at": _ts(committer.get("date") or author.get("date")),
        "parent_ids": [p.get("sha") for p in raw.get("parents") or [] if p.get("sha")],
        "web_url": raw.get("html_url"),
    }
    stats = raw.get("stats")
    if isinstance(stats, dict):
        out["stats"] = {
            "additions": int(stats.get("additions") or 0),
            "deletions": int(stats.get("deletions") or 0),
            "total": int(stats.get("total") or 0),
        }
    return out


def diff_entry(raw: dict[str, Any]) -> dict[str, Any]:
    """A file of a GitHub commit or PR as a GitLab diff entry."""
    status = raw.get("status")
    path = str(raw.get("filename") or "")
    patch = raw.get("patch")
    changed = int(raw.get("changes") or 0)
    return {
        "old_path": raw.get("previous_filename") or path,
        "new_path": path,
        "diff": patch or "",
        "new_file": status == "added",
        "deleted_file": status == "removed",
        "renamed_file": status == "renamed",
        # No patch for a change that has lines: GitHub left it out (too large, or binary).
        "too_large": patch is None and changed > 0,
    }


def mr_state(raw: dict[str, Any]) -> str:
    if raw.get("merged_at") or raw.get("merged"):
        return "merged"
    return "opened" if raw.get("state") == "open" else "closed"


def mr_of(raw: dict[str, Any]) -> dict[str, Any]:
    """A GitHub pull request as a GitLab merge request."""
    head = raw.get("head") or {}
    base = raw.get("base") or {}
    state = mr_state(raw)
    return {
        "id": int(raw["id"]),
        "iid": int(raw["number"]),
        "title": raw.get("title"),
        "description": raw.get("body") or "",
        "state": state,
        "draft": bool(raw.get("draft")),
        "author": user_of(raw.get("user")) or GHOST,
        "source_branch": head.get("ref"),
        "target_branch": base.get("ref"),
        "sha": head.get("sha"),
        "created_at": _ts(raw.get("created_at")),
        "updated_at": _ts(raw.get("updated_at")),
        "merged_at": _ts(raw.get("merged_at")),
        "closed_at": _ts(raw.get("closed_at")) if state == "closed" else None,
        "merge_commit_sha": raw.get("merge_commit_sha") if state == "merged" else None,
        "squash_commit_sha": None,
        "labels": [str(label.get("name")) for label in raw.get("labels") or [] if label],
        "reviewers": [u for u in map(user_of, raw.get("requested_reviewers") or []) if u],
        "web_url": raw.get("html_url"),
        "diff_refs": {
            "base_sha": base.get("sha"),
            "start_sha": base.get("sha"),
            "head_sha": head.get("sha"),
        },
    }


def issue_of(raw: dict[str, Any]) -> dict[str, Any]:
    milestone = raw.get("milestone") or {}
    assignees = [u for u in map(user_of, raw.get("assignees") or []) if u]
    return {
        "id": encode_id(KIND_ITEM, int(raw["id"])),
        "iid": int(raw["number"]),
        "title": raw.get("title"),
        "description": raw.get("body") or "",
        "state": "opened" if raw.get("state") == "open" else "closed",
        "labels": [str(label.get("name")) for label in raw.get("labels") or [] if label],
        "assignees": assignees,
        "assignee": assignees[0] if assignees else None,
        "author": user_of(raw.get("user")),
        "milestone": (
            {"title": milestone.get("title"), "due_date": str(milestone["due_on"])[:10]}
            if milestone.get("due_on")
            else ({"title": milestone.get("title")} if milestone else None)
        ),
        "web_url": raw.get("html_url"),
        "created_at": _ts(raw.get("created_at")),
        "updated_at": _ts(raw.get("updated_at")),
        "closed_at": _ts(raw.get("closed_at")),
        "issue_type": "issue",
        "time_stats": {},
    }


def run_of(raw: dict[str, Any]) -> dict[str, Any]:
    """A GitHub Actions workflow run as a GitLab pipeline."""
    completed = raw.get("status") == "completed"
    if completed:
        status = RUN_CONCLUSION.get(str(raw.get("conclusion") or ""), "failed")
    else:
        status = RUN_STATUS.get(str(raw.get("status") or ""), "running")
    started = _parse(raw.get("run_started_at") or raw.get("created_at"))
    updated = _parse(raw.get("updated_at"))
    duration = (
        int((updated - started).total_seconds()) if completed and started and updated else None
    )
    event = str(raw.get("event") or "")
    return {
        "id": encode_id(KIND_ITEM, int(raw["id"])),
        "sha": raw.get("head_sha"),
        "ref": raw.get("head_branch"),
        "status": status,
        "source": RUN_EVENT.get(event, event or None),
        "name": raw.get("name"),
        "created_at": _ts(raw.get("created_at")),
        "updated_at": _ts(raw.get("updated_at")),
        "started_at": _ts(raw.get("run_started_at")),
        "finished_at": _ts(raw.get("updated_at")) if completed else None,
        "duration": duration,
        "coverage": None,
        "web_url": raw.get("html_url"),
    }


def commit_note_id(pr: str, sha: str) -> int:
    """A pushed commit has no timeline id: one from the PR and the sha, so the same commit in
    two PRs (stacked, develop → main) makes a note in each, not one note moved between them."""
    digest = hashlib.sha256(f"{pr}\0{sha}".encode()).digest()
    return encode_id(KIND_COMMIT, int.from_bytes(digest[:8], "big") % ID_KIND_SPAN)


def timeline_notes(events: Iterable[dict[str, Any]], pr: str = "") -> list[dict[str, Any]]:
    """The notes of a PR (`pr`: "<repo id>/<number>") from its timeline: comments, reviews and
    review comments as notes, each pushed commit as GitLab's system note `added 1 commit`
    (review rounds, docs/specs/04)."""
    notes: list[dict[str, Any]] = []
    for event in events:
        kind = event.get("event")
        if kind == "commented":
            notes.append(_note(KIND_ISSUE_COMMENT, event, event.get("user") or event.get("actor")))
        elif kind == "reviewed":
            state = str(event.get("state") or "").lower()
            if state == "pending" or (state == "commented" and not event.get("body")):
                # An empty COMMENTED review is the wrapper GitHub makes for each line comment:
                # the line comment itself is the note.
                continue
            body = event.get("body") or state
            note = _note(KIND_REVIEW, event, event.get("user"), created="submitted_at")
            note["body"] = body
            notes.append(note)
        elif kind == "line-commented":
            for comment in event.get("comments") or []:
                notes.append(_note(KIND_REVIEW_COMMENT, comment, comment.get("user")))
        elif kind == "committed":
            sha = str(event.get("sha") or "")
            if not sha:
                continue
            when = (event.get("committer") or {}).get("date") or (event.get("author") or {}).get(
                "date"
            )
            notes.append(
                {
                    "id": commit_note_id(pr, sha),
                    "body": f"added 1 commit\n\n* {sha[:8]}",
                    "system": True,
                    "author": GHOST,
                    "created_at": _ts(when),
                }
            )
        elif kind == "head_ref_force_pushed" and event.get("id"):
            notes.append(
                {
                    "id": encode_id(KIND_ITEM, int(event["id"])),
                    "body": "added 1 commit\n\n(force-push)",
                    "system": True,
                    "author": user_of(event.get("actor")) or GHOST,
                    "created_at": _ts(event.get("created_at")),
                }
            )
    return notes


def _note(kind: int, raw: dict[str, Any], user: Any, created: str = "created_at") -> dict[str, Any]:
    return {
        "id": encode_id(kind, int(raw["id"])),
        "body": raw.get("body") or "",
        "system": False,
        "author": user_of(user) or GHOST,
        "created_at": _ts(raw.get(created) or raw.get("created_at")),
        "updated_at": _ts(raw.get("updated_at")),
    }


class GitHubClient(GitLabClient):
    kind = "github"

    def __init__(self, base_url: str, token: str, **kwargs: Any) -> None:
        super().__init__(base_url, token, **kwargs)
        self.web_base = web_url(base_url)
        self._deployment_sha: dict[int, str] = {}

    @staticmethod
    def _make_http(
        base_url: str, token: str, timeout: float, transport: httpx.BaseTransport | None
    ) -> httpx.Client:
        return httpx.Client(
            base_url=api_url(base_url),
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": API_VERSION,
            },
            timeout=timeout,
            transport=transport,
            follow_redirects=True,  # tarballs redirect to codeload
        )

    def _retry_after(self, response: httpx.Response) -> str | bool | None:
        """GitHub's rate limits answer 403 or 429 with `x-ratelimit-remaining: 0` (wait for
        `x-ratelimit-reset`) or a `retry-after` (secondary limit)."""
        if response.status_code in (403, 429):
            if response.headers.get("retry-after"):
                return response.headers["retry-after"]
            if response.headers.get("x-ratelimit-remaining") == "0":
                reset = response.headers.get("x-ratelimit-reset")
                try:
                    return str(max(int(reset or 0) - int(time.time()), 1))
                except ValueError:
                    return None
            if response.status_code == 403:
                return False
        return super()._retry_after(response)

    # -- helpers -----------------------------------------------------------------------------

    @staticmethod
    def _repo(project_id: int) -> str:
        return f"/repositories/{int(project_id)}"

    def _items(self, path: str, key: str, params: dict[str, Any] | None = None) -> Iterator[Any]:
        """Pages of an answer that wraps its list (`{"total_count", key: [...]}`)."""
        query: dict[str, Any] | None = {"per_page": 100, **(params or {})}
        url = path
        while True:
            response = self.request("GET", url, params=query)
            yield from (response.json() or {}).get(key) or []
            next_link = response.links.get("next", {}).get("url")
            if not next_link:
                return
            url, query = next_link, None

    def _pulls_since(
        self, project_id: int, state: str, updated_after: datetime | None
    ) -> Iterator[Any]:
        params = {"state": state, "sort": "updated", "direction": "desc"}
        for raw in self.paginate(f"{self._repo(project_id)}/pulls", params):
            updated = _parse(raw.get("updated_at"))
            if updated_after and updated and updated < updated_after:
                return
            yield raw

    # -- endpoints, GitLab names -------------------------------------------------------------

    def current_user(self) -> Any:
        return user_of(self.get("/user"))

    def project(self, project_id: int) -> Any:
        return project_of(self.get(self._repo(project_id)))

    def project_by_path(self, path: str) -> Any:
        owner_repo = "/".join(quote(p, safe="") for p in path.strip("/").split("/")[:2])
        return project_of(self.get(f"/repos/{owner_repo}"))

    def commits(self, project_id: int, since: datetime | None) -> Iterator[Any]:
        """Commits of the default branch (GitHub cannot list every branch: docs/specs/34 §6)."""
        params: dict[str, Any] = {"since": _iso(since)} if since else {}
        return map(commit_of, self.paginate(f"{self._repo(project_id)}/commits", params))

    def _commit_raw(self, project_id: int, sha: str, limit: int | None = None) -> dict[str, Any]:
        """A commit with every file (its pages followed), at most `limit` files."""
        path = f"{self._repo(project_id)}/commits/{quote(sha, safe='')}"
        response = self.request("GET", path, params={"per_page": 100})
        raw: dict[str, Any] = response.json()
        files = list(raw.get("files") or [])
        next_link = response.links.get("next", {}).get("url")
        while next_link and (limit is None or len(files) < limit) and len(files) < MAX_PR_FILES:
            page = self.request("GET", next_link)
            files.extend(page.json().get("files") or [])
            next_link = page.links.get("next", {}).get("url")
        raw["files"] = files
        return raw

    def commit_diff(self, project_id: int, sha: str, limit: int | None = None) -> list[Any]:
        files = self._commit_raw(project_id, sha, limit)["files"]
        return [diff_entry(f) for f in islice(files, limit)]

    def commit(self, project_id: int, sha: str) -> Any:
        return commit_of(self.get(f"{self._repo(project_id)}/commits/{quote(sha, safe='')}"))

    def merge_base(self, project_id: int, refs: list[str]) -> Any:
        if len(refs) != 2:
            raise NotSupported("merge base of more than two refs")
        a, b = (quote(r, safe="") for r in refs)
        compared = self.get(f"{self._repo(project_id)}/compare/{a}...{b}")
        base = compared.get("merge_base_commit")
        if not base:
            raise GitLabError("no common ancestor", 404)
        return commit_of(base)

    def branches(self, project_id: int, search: str | None = None, limit: int = 100) -> list[Any]:
        out: list[Any] = []
        for raw in self.paginate(f"{self._repo(project_id)}/branches"):
            name = str(raw.get("name") or "")
            if search and search.lower() not in name.lower():
                continue
            out.append(
                {
                    "name": name,
                    "protected": bool(raw.get("protected")),
                    "commit": {"id": (raw.get("commit") or {}).get("sha")},
                }
            )
            if len(out) >= limit:
                break
        return out

    def branch_exists(self, project_id: int, name: str) -> bool:
        try:
            self.get(f"{self._repo(project_id)}/branches/{quote(name, safe='')}")
        except GitLabError as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    def iter_commits_on_ref(
        self,
        project_id: int,
        ref: str,
        since: datetime | None,
        until: datetime | None,
        skip: int = 0,
    ) -> Iterator[Any]:
        """`ref` "*" is the default branch here (GitHub lists one branch at a time)."""
        params: dict[str, Any] = {}
        if skip:
            params["page"] = skip // 100 + 1
        if ref != ALL_BRANCHES:
            params["sha"] = ref
        if since:
            params["since"] = _iso(since)
        if until:
            params["until"] = _iso(until)
        items = self.paginate(f"{self._repo(project_id)}/commits", params)
        return map(commit_of, islice(items, skip % 100, None))

    def merge_requests(self, project_id: int, updated_after: datetime | None) -> Iterator[Any]:
        """Oldest update first, as GitLab's `sort=asc` (GitHub pages newest first)."""
        pulls = list(self._pulls_since(project_id, "all", updated_after))
        return iter([mr_of(p) for p in reversed(pulls)])

    def open_merge_requests(self, project_id: int, limit: int = 40) -> list[Any]:
        return [mr_of(p) for p in islice(self._pulls_since(project_id, "open", None), limit)]

    def merge_request(self, project_id: int, iid: int) -> Any:
        return mr_of(self.get(f"{self._repo(project_id)}/pulls/{int(iid)}"))

    def mr_diffs(self, project_id: int, iid: int) -> list[Any]:
        files = self.paginate(f"{self._repo(project_id)}/pulls/{int(iid)}/files")
        return [diff_entry(f) for f in islice(files, MAX_PR_FILES)]

    def mr_commits(self, project_id: int, iid: int) -> Iterator[Any]:
        return map(commit_of, self.paginate(f"{self._repo(project_id)}/pulls/{int(iid)}/commits"))

    def mr_notes(self, project_id: int, iid: int) -> Iterator[Any]:
        events = self.paginate(f"{self._repo(project_id)}/issues/{int(iid)}/timeline")
        notes = timeline_notes(events, f"{int(project_id)}/{int(iid)}")
        return iter(sorted(notes, key=lambda n: (n.get("created_at") or "", n["id"])))

    def mr_approvals(self, project_id: int, iid: int) -> Any:
        latest: dict[int, dict[str, Any]] = {}
        for review in self.paginate(f"{self._repo(project_id)}/pulls/{int(iid)}/reviews"):
            user = user_of(review.get("user"))
            state = str(review.get("state") or "")
            if user and state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest[user["id"]] = {"user": user, "state": state}
        approved = [v for v in latest.values() if v["state"] == "APPROVED"]
        return {"approved": bool(approved), "approved_by": [{"user": v["user"]} for v in approved]}

    def commit_merge_requests(self, project_id: int, sha: str) -> list[Any]:
        path = f"{self._repo(project_id)}/commits/{quote(sha, safe='')}/pulls"
        return [mr_of(p) for p in self.paginate(path)]

    # -- CI ----------------------------------------------------------------------------------

    def pipelines(self, project_id: int, updated_after: datetime | None) -> Iterator[Any]:
        params = {"created": f">={_iso(updated_after)}"} if updated_after else {}
        runs = self._items(f"{self._repo(project_id)}/actions/runs", "workflow_runs", params)
        return map(run_of, runs)

    def pipeline(self, project_id: int, pipeline_id: int) -> Any:
        """The run as the list gave it is complete: nothing more to add (saves a call)."""
        return {}

    # Runs are listed by creation time: unfinished ones are read again (docs/specs/34 §2.1).
    lists_pipelines_by_creation = True

    def pipeline_run(self, project_id: int, pipeline_id: int) -> Any:
        kind, run_id = decode_id(pipeline_id)
        if kind != KIND_ITEM:
            raise GitLabError("not a GitHub workflow run", 404)
        return run_of(self.get(f"{self._repo(project_id)}/actions/runs/{run_id}"))

    def pipeline_test_summary(self, project_id: int, pipeline_id: int) -> Any:
        raise GitLabError("GitHub has no test report summary", 404)

    # -- deployments, issues -----------------------------------------------------------------

    def environments(self, project_id: int) -> Iterator[Any]:
        envs = self._items(f"{self._repo(project_id)}/environments", "environments")
        return iter([{"name": e.get("name"), "tier": None} for e in envs])

    def deployments(self, project_id: int, updated_after: datetime | None) -> Iterator[Any]:
        repo = self._repo(project_id)
        found: list[dict[str, Any]] = []
        for raw in self.paginate(f"{repo}/deployments"):
            created = _parse(raw.get("created_at"))
            if updated_after and created and created < updated_after - DEPLOY_LOOKBACK:
                # Newest first. Listed by creation: a deployment waiting for approval or still
                # running is read again for DEPLOY_LOOKBACK after it was made (docs/specs/34 §6).
                break
            statuses = self.get(f"{repo}/deployments/{int(raw['id'])}/statuses", {"per_page": 1})
            latest = statuses[0] if statuses else {}
            state = str(latest.get("state") or "pending")
            finished = _ts(latest.get("created_at")) if state in DEPLOY_FINISHED else None
            dep_id = encode_id(KIND_ITEM, int(raw["id"]))
            self._deployment_sha[dep_id] = str(raw.get("sha") or "")
            found.append(
                {
                    "id": dep_id,
                    "status": DEPLOY_STATE.get(state, "created"),
                    "environment": {"name": raw.get("environment")},
                    "sha": raw.get("sha"),
                    "ref": raw.get("ref"),
                    "created_at": _ts(raw.get("created_at")),
                    "updated_at": _ts(latest.get("created_at") or raw.get("updated_at")),
                    "finished_at": finished,
                }
            )
        return iter(reversed(found))

    def deployment_merge_requests(self, project_id: int, deployment_id: int) -> Iterator[Any]:
        """GitHub links no PRs to a deployment: the merged PRs of its commit."""
        sha = self._deployment_sha.get(int(deployment_id))
        if not sha:
            return iter([])
        return iter([m for m in self.commit_merge_requests(project_id, sha) if m["merged_at"]])

    def issues(
        self, project_id: int, updated_after: datetime | None, **filters: Any
    ) -> Iterator[Any]:
        """Issues, pull requests left out. GitHub issues have no type: `issue_type=incident`
        finds none (incidents go by label, docs/specs/34 §6)."""
        repo = self._repo(project_id)
        if filters.get("issue_type") == "incident":
            return iter([])
        if "iids[]" in filters:
            return iter(self._issues_by_number(repo, filters["iids[]"]))
        params: dict[str, Any] = {"state": "all"}
        if filters.get("labels"):
            params["labels"] = filters["labels"]
        if updated_after:
            params["since"] = _iso(updated_after)
        items = self.paginate(f"{repo}/issues", params)
        return (issue_of(i) for i in items if "pull_request" not in i)

    def _issues_by_number(self, repo: str, numbers: Iterable[Any]) -> list[Any]:
        out: list[Any] = []
        for number in numbers:
            try:
                raw = self.get(f"{repo}/issues/{int(number)}")
            except GitLabError as exc:
                if exc.status_code in (404, 410):
                    continue
                raise
            if "pull_request" not in raw:
                out.append(issue_of(raw))
        return out

    def issue_closed_by(self, project_id: int, iid: int) -> Iterator[Any]:
        """The merged PRs of this repository that the issue's timeline refers to."""
        out: dict[int, dict[str, Any]] = {}
        for event in self.paginate(f"{self._repo(project_id)}/issues/{int(iid)}/timeline"):
            if event.get("event") != "cross-referenced":
                continue
            source = (event.get("source") or {}).get("issue") or {}
            pull = source.get("pull_request") or {}
            same_repo = int((source.get("repository") or {}).get("id") or 0) == int(project_id)
            if pull.get("merged_at") and same_repo:
                out[int(source["number"])] = {"iid": int(source["number"])}
        return iter(out.values())

    # -- people --------------------------------------------------------------------------------

    def user(self, user_id: int) -> Any:
        return user_of(self.get(f"/user/{int(user_id)}")) or {}

    def user_by_username(self, username: str) -> Any | None:
        try:
            return user_of(self.get(f"/users/{quote(username, safe='')}"))
        except GitLabError as exc:
            if exc.status_code == 404:
                return None
            raise

    def project_member(self, project_id: int, user_id: int) -> Any:
        return self.user(user_id)

    def project_members(self, project_id: int) -> Iterator[Any]:
        for raw in self.paginate(f"{self._repo(project_id)}/collaborators"):
            user = user_of(raw)
            if user is None:
                continue
            permissions = raw.get("permissions") or {}
            level = 50 if permissions.get("admin") else 40 if permissions.get("maintain") else 30
            yield {**user, "access_level": level if permissions.get("push") else 20}

    def group_projects(self, group: str) -> Iterator[Any]:
        """Repositories of an organisation, else of a user; archived ones left out."""
        name = quote(group.strip("/"), safe="")
        try:
            first = self.get(f"/orgs/{name}")
        except GitLabError as exc:
            if exc.status_code != 404:
                raise
            first = None
        path = f"/orgs/{name}/repos" if first else f"/users/{name}/repos"
        return (
            project_of(r) for r in self.paginate(path, {"type": "all"}) if not r.get("archived")
        )

    def group_members(self, group: str) -> Iterator[Any]:
        name = quote(group.strip("/"), safe="")
        return (u for u in map(user_of, self.paginate(f"/orgs/{name}/members")) if u)

    # -- files -----------------------------------------------------------------------------

    def _raw_request(self, project_id: int, path: str, ref: str) -> tuple[str, dict[str, Any]]:
        url = f"{self._repo(project_id)}/contents/{quote(path, safe='/')}"
        headers = {"Accept": "application/vnd.github.raw"}
        return url, {"params": {"ref": ref}, "headers": headers}

    def file_raw(self, project_id: int, path: str, ref: str) -> str:
        response = self.request(
            "GET",
            f"{self._repo(project_id)}/contents/{quote(path, safe='/')}",
            params={"ref": ref},
            headers={"Accept": "application/vnd.github.raw"},
        )
        return response.text

    def file_exists(self, project_id: int, path: str, ref: str) -> bool:
        try:
            self.request(
                "GET",
                f"{self._repo(project_id)}/contents/{quote(path, safe='/')}",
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
        body = {
            "message": message,
            "branch": branch,
            "content": base64.b64encode(content.encode()).decode(),
        }
        path_url = f"{self._repo(project_id)}/contents/{quote(path, safe='/')}"
        return self.request("PUT", path_url, json=body).json()

    def root_tree_id(self, project_id: int, ref: str, name: str, max_pages: int = 20) -> str | None:
        tree = self.get(f"{self._repo(project_id)}/git/trees/{quote(ref, safe='')}")
        for entry in tree.get("tree") or []:
            if entry.get("path") == name and entry.get("type") == "tree":
                return str(entry.get("sha") or "") or None
        return None

    def create_branch(self, project_id: int, name: str, ref: str) -> Any:
        repo = self._repo(project_id)
        sha = self.get(f"{repo}/commits/{quote(ref, safe='')}").get("sha")
        return self.post(f"{repo}/git/refs", {"ref": f"refs/heads/{name}", "sha": sha})

    def commit_files(
        self,
        project_id: int,
        branch: str,
        message: str,
        files: dict[str, str],
        *,
        fresh: bool = False,
    ) -> str:
        """Every file in one commit on `branch` (the git data API: a tree with the files on top
        of the branch's, a commit, the ref moved); returns the commit's sha."""
        repo = self._repo(project_id)
        ref = quote(branch, safe="/")
        head = self.get(f"{repo}/git/ref/heads/{ref}")["object"]["sha"]
        base_tree = self.get(f"{repo}/git/commits/{head}")["tree"]["sha"]
        tree = self.post(
            f"{repo}/git/trees",
            {
                "base_tree": base_tree,
                "tree": [
                    {"path": path, "mode": "100644", "type": "blob", "content": content}
                    for path, content in sorted(files.items())
                ],
            },
        )
        commit = self.post(
            f"{repo}/git/commits", {"message": message, "tree": tree["sha"], "parents": [head]}
        )
        self.request("PATCH", f"{repo}/git/refs/heads/{ref}", json={"sha": commit["sha"]})
        return str(commit["sha"])

    def find_merge_request(self, project_id: int, source: str, target: str) -> str:
        repo = self._repo(project_id)
        owner = str(self.get(repo).get("owner", {}).get("login") or "")
        found = self.get(
            f"{repo}/pulls", {"head": f"{owner}:{source}", "base": target, "state": "open"}
        )
        return str(found[0].get("html_url") or "") if found else ""

    def create_merge_request(
        self, project_id: int, source: str, target: str, title: str, description: str
    ) -> str:
        out = self.post(
            f"{self._repo(project_id)}/pulls",
            {"head": source, "base": target, "title": title, "body": description},
        )
        return str(out.get("html_url") or "")

    def tree_paths(
        self, project_id: int, ref: str, limit: int = 5000, under: str = ""
    ) -> list[str]:
        tree = self.get(
            f"{self._repo(project_id)}/git/trees/{quote(ref, safe='')}", {"recursive": "1"}
        )
        entries = tree.get("tree") or []
        paths = [str(e["path"]) for e in entries if e.get("type") == "blob" and e.get("path")]
        if under:
            paths = [p for p in paths if p.startswith(under + "/")]
        return paths[:limit]

    def archive(
        self, project_id: int, sha: str, dest: Path, max_bytes: int, path: str | None = None
    ) -> int:
        """The tarball at `sha` (one top folder, as GitLab's). `path`: only that folder is
        kept (GitHub has no such filter: the whole tarball is read, within max_bytes)."""
        self._limiter.acquire()
        total = 0
        target = dest
        if path:
            fd, name = tempfile.mkstemp(suffix=".tar.gz")
            os.close(fd)
            target = Path(name)
        try:
            try:
                with self._http.stream(
                    "GET", f"{self._repo(project_id)}/tarball/{quote(sha, safe='')}"
                ) as response:
                    if response.is_error:
                        raise GitLabError(
                            f"GET tarball -> HTTP {response.status_code}", response.status_code
                        )
                    with open(target, "wb") as out:
                        for piece in response.iter_bytes():
                            total += len(piece)
                            if total > max_bytes:
                                raise ArchiveTooLarge(f"archive larger than {max_bytes} bytes")
                            out.write(piece)
            except httpx.TransportError as exc:
                raise GitLabError(f"GET tarball: {exc.__class__.__name__}") from exc
            if path:
                return keep_folder(target, dest, path, max_bytes * 4)
            return total
        finally:
            if path:
                target.unlink(missing_ok=True)

    # -- notes, discussions ------------------------------------------------------------------

    def create_mr_note(self, project_id: int, iid: int, body: str) -> Any:
        raw = self.post(f"{self._repo(project_id)}/issues/{int(iid)}/comments", {"body": body})
        return {**raw, "id": encode_id(KIND_ISSUE_COMMENT, int(raw["id"]))}

    def update_mr_note(self, project_id: int, iid: int, note_id: int, body: str) -> Any:
        kind, github_id = decode_id(note_id)
        if kind == KIND_ISSUE_COMMENT:
            path = f"{self._repo(project_id)}/issues/comments/{github_id}"
        elif kind == KIND_REVIEW_COMMENT:
            path = f"{self._repo(project_id)}/pulls/comments/{github_id}"
        else:
            raise NotSupported("editing this kind of note")
        raw = self.request("PATCH", path, json={"body": body}).json()
        return {**raw, "id": note_id}

    def mr_discussions(self, project_id: int, iid: int) -> Iterator[Any]:
        """Review comments, one discussion each (enough to find our own markers)."""
        for raw in self.paginate(f"{self._repo(project_id)}/pulls/{int(iid)}/comments"):
            yield {
                "id": str(raw.get("id")),
                "notes": [
                    {
                        "id": encode_id(KIND_REVIEW_COMMENT, int(raw["id"])),
                        "body": raw.get("body") or "",
                        "author": user_of(raw.get("user")),
                        "system": False,
                    }
                ],
            }

    def create_mr_discussion(
        self, project_id: int, iid: int, body: str, position: dict[str, Any]
    ) -> Any:
        """A review comment on the head's version of the line (`side=RIGHT`)."""
        payload = {
            "body": body,
            "commit_id": position.get("head_sha"),
            "path": position.get("new_path"),
            "line": int(position["new_line"]),
            "side": "RIGHT",
        }
        return self.post(f"{self._repo(project_id)}/pulls/{int(iid)}/comments", payload)

    # -- branches and labels (DPI readiness) ---------------------------------------------

    def protected_branches(self, project_id: int) -> Iterator[Any]:
        items = self.paginate(f"{self._repo(project_id)}/branches", {"protected": "true"})
        return ({"name": b.get("name")} for b in items)

    def labels(self, project_id: int) -> Iterator[Any]:
        return (
            {
                "name": label.get("name"),
                "color": "#" + str(label.get("color") or "").lstrip("#"),
                "description": label.get("description"),
            }
            for label in self.paginate(f"{self._repo(project_id)}/labels")
        )

    def create_label(self, project_id: int, name: str, color: str, description: str) -> Any:
        body = {"name": name, "color": color.lstrip("#"), "description": description}
        return self.post(f"{self._repo(project_id)}/labels", body)

    def protect_branch(
        self, project_id: int, branch: str, *, push_access_level: int, merge_access_level: int
    ) -> Any:
        raise NotSupported("bảo vệ nhánh")

    def unprotect_branch(self, project_id: int, branch: str) -> None:
        raise NotSupported("bảo vệ nhánh")

    # -- webhooks ----------------------------------------------------------------------------

    @staticmethod
    def _hook_body(url: str, token: str) -> dict[str, Any]:
        return {
            "name": "web",
            "active": True,
            "events": HOOK_EVENTS,
            "config": {"url": url, "content_type": "json", "secret": token, "insecure_ssl": "0"},
        }

    def project_hooks(self, project_id: int) -> list[Any]:
        return [
            {**h, "url": (h.get("config") or {}).get("url")}
            for h in self.paginate(f"{self._repo(project_id)}/hooks")
        ]

    def add_project_hook(self, project_id: int, url: str, token: str) -> Any:
        return self.post(f"{self._repo(project_id)}/hooks", self._hook_body(url, token))

    def update_project_hook(self, project_id: int, hook_id: int, url: str, token: str) -> Any:
        path = f"{self._repo(project_id)}/hooks/{int(hook_id)}"
        return self.request("PATCH", path, json=self._hook_body(url, token)).json()

    def delete_project_hook(self, project_id: int, hook_id: int) -> None:
        try:
            self.request("DELETE", f"{self._repo(project_id)}/hooks/{int(hook_id)}")
        except GitLabError as exc:
            if exc.status_code != 404:
                raise


def keep_folder(source: Path, dest: Path, folder: str, max_bytes: int | None = None) -> int:
    """Copy into `dest` (tar.gz) only the members of `source` under `<top>/<folder>/`, keeping
    the top folder: what GitLab's `archive?path=` gives. Returns the size written. Members are
    streamed, and their unpacked total is capped at `max_bytes` (a compressed bomb)."""
    wanted = PurePosixPath(folder.strip("/"))
    unpacked = 0
    with (
        tarfile.open(source, "r:gz") as tar_in,
        open(dest, "wb") as raw_out,
        gzip.GzipFile(fileobj=raw_out, mode="wb") as gz,
        tarfile.open(fileobj=gz, mode="w") as tar_out,
    ):
        for member in tar_in:
            parts = PurePosixPath(member.name).parts
            if len(parts) < 2:
                continue
            rel = PurePosixPath(*parts[1:])
            if rel != wanted and wanted not in rel.parents:
                continue
            if member.isfile():
                unpacked += member.size
                if max_bytes is not None and unpacked > max_bytes:
                    raise ArchiveTooLarge(f"folder over {max_bytes} bytes unpacked")
            tar_out.addfile(member, tar_in.extractfile(member) if member.isfile() else None)
    return dest.stat().st_size
