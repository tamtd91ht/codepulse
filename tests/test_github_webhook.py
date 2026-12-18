"""GitHub webhook (docs/specs/34 §3), links and repo references (§4)."""

import hashlib
import hmac
import json
from typing import Any

import pytest
from fastapi import HTTPException

from app.collector.gitlab.repo_ref import parse_repo_ref, resolve_repo_ref
from app.collector.links import repo_url, tagged, web_link
from app.models import Connection
from app.webhook import github
from app.webhook.jobs import NULL_SHA

SECRET = "s" * 32


def sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_signature() -> None:
    body = b'{"a": 1}'
    assert github.signature_ok(SECRET, body, sign(body))
    assert not github.signature_ok(SECRET, body + b" ", sign(body))
    assert not github.signature_ok(SECRET, body, sign(body).removeprefix("sha256="))
    assert not github.signature_ok("other" * 8, body, sign(body))


REPO = {"id": 42, "default_branch": "main"}


def test_push_becomes_a_push_hook() -> None:
    event, payload = github.to_gitlab(  # type: ignore[misc]
        "push",
        {
            "ref": "refs/heads/main",
            "before": "a" * 40,
            "after": "b" * 40,
            "repository": REPO,
            "pusher": {"email": "alice@acme.io"},
            "commits": [
                {
                    "id": "b" * 40,
                    "message": "m",
                    "author": {"name": "A", "email": "alice@acme.io"},
                    "modified": [".claude/rules.md"],
                }
            ],
        },
    )
    assert event == "Push Hook"
    assert payload["project"] == {"id": 42, "default_branch": "main"}
    assert payload["after"] == "b" * 40 and payload["user_email"] == "alice@acme.io"
    assert payload["commits"][0]["modified"] == [".claude/rules.md"]
    _, deleted = github.to_gitlab(  # type: ignore[misc]
        "push", {"ref": "refs/heads/x", "deleted": True, "after": "0" * 40, "repository": REPO}
    )
    assert deleted["after"] == NULL_SHA


@pytest.mark.parametrize(
    ("action", "merged", "expected"),
    [
        ("opened", False, "open"),
        ("reopened", False, "reopen"),
        ("synchronize", False, "update"),
        ("closed", True, "merge"),
        ("closed", False, None),
        ("labeled", False, None),
    ],
)
def test_pull_request_actions(action: str, merged: bool, expected: str | None) -> None:
    out = github.to_gitlab(
        "pull_request",
        {
            "action": action,
            "before": "a" * 40,
            "repository": REPO,
            "pull_request": {
                "number": 7,
                "merged": merged,
                "head": {"sha": "b" * 40, "repo": {"id": 42}},
            },
        },
    )
    if expected is None:
        assert out is None
        return
    assert out is not None
    event, payload = out
    attrs = payload["object_attributes"]
    assert event == "Merge Request Hook"
    assert (attrs["iid"], attrs["action"], attrs["last_commit"]["id"]) == (7, expected, "b" * 40)
    assert ("oldrev" in attrs) == (expected == "update")


def test_fork_pull_requests_and_tags_start_nothing() -> None:
    fork = {"sha": "b" * 40, "repo": {"id": 99}}
    pr = {"number": 7, "merged": False, "head": fork}
    assert (
        github.to_gitlab(
            "pull_request", {"action": "opened", "repository": REPO, "pull_request": pr}
        )
        is None
    )
    tag = {"ref": "refs/tags/v1", "after": "c" * 40, "repository": REPO}
    assert github.to_gitlab("push", tag) is None


def test_unsigned_delivery_is_refused_before_parsing() -> None:
    with pytest.raises(HTTPException) as exc:
        github.accept(None, None, None, None, b"not json", "push", "d", "")  # type: ignore[arg-type]
    assert exc.value.status_code == 401


def test_failed_enqueue_frees_the_delivery_for_redelivery(monkeypatch: pytest.MonkeyPatch) -> None:
    body = json.dumps({"ref": "refs/heads/main", "repository": REPO, "commits": []}).encode()
    monkeypatch.setattr(github, "matching_projects", lambda *a: [1])
    redis = FakeRedis()

    class Broken:
        def enqueue(self, *args: Any, **kwargs: Any) -> None:
            raise ConnectionError("redis down")

    with pytest.raises(ConnectionError):
        github.accept(None, redis, Broken(), None, body, "push", "d1", sign(body))  # type: ignore[arg-type]
    assert "webhook:github:d1" not in redis.keys


def test_workflow_run_and_others() -> None:
    assert github.to_gitlab("workflow_run", {"action": "completed", "repository": REPO}) == (
        "Pipeline Hook",
        {"object_kind": "pipeline", "project": {"id": 42, "default_branch": "main"}},
    )
    assert github.to_gitlab("workflow_run", {"action": "requested", "repository": REPO}) is None
    assert github.to_gitlab("ping", {"repository": REPO}) is None


class FakeRedis:
    def __init__(self) -> None:
        self.keys: set[str] = set()

    def set(self, key: str, value: Any, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.keys:
            return False
        self.keys.add(key)
        return True

    def delete(self, key: str) -> None:
        self.keys.discard(key)


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[Any, ...]] = []

    def enqueue(self, func: str, *args: Any, **kwargs: Any) -> None:
        self.jobs.append((func, *args))


def _accept(
    monkeypatch: pytest.MonkeyPatch, body: bytes, event: str, signature: str, redis: FakeRedis
) -> tuple[dict[str, str], FakeQueue]:
    def projects(session: Any, box: Any, repo_id: int, raw: bytes, sig: str) -> list[int]:
        return [5] if repo_id == 42 and github.signature_ok(SECRET, raw, sig) else []

    monkeypatch.setattr(github, "matching_projects", projects)
    queue = FakeQueue()
    out = github.accept(None, redis, queue, None, body, event, "d-1", signature)  # type: ignore[arg-type]
    return out, queue


def test_accept_queues_the_translated_event_once(monkeypatch: pytest.MonkeyPatch) -> None:
    body = json.dumps(
        {
            "action": "opened",
            "repository": REPO,
            "pull_request": {"number": 7, "head": {"sha": "b" * 40, "repo": {"id": 42}}},
        }
    ).encode()
    redis = FakeRedis()
    out, queue = _accept(monkeypatch, body, "pull_request", sign(body), redis)
    assert out == {"status": "queued"}
    func, event, payload, project_ids = queue.jobs[0]
    assert func == "app.webhook.jobs.process_gitlab_event"
    assert event == "Merge Request Hook" and project_ids == [5]
    assert payload["object_attributes"]["action"] == "open"
    again, queue = _accept(monkeypatch, body, "pull_request", sign(body), redis)
    assert again == {"status": "duplicate"} and not queue.jobs


def test_accept_refuses_a_bad_signature(monkeypatch: pytest.MonkeyPatch) -> None:
    body = json.dumps({"repository": REPO}).encode()
    with pytest.raises(HTTPException) as err:
        _accept(monkeypatch, body, "push", sign(body, "x" * 32), FakeRedis())
    assert err.value.status_code == 401
    with pytest.raises(HTTPException) as err:
        _accept(monkeypatch, b"not json", "push", "sha256=00", FakeRedis())
    assert err.value.status_code == 400  # signed (by form) but not JSON


def test_accept_ignores_unhandled_events(monkeypatch: pytest.MonkeyPatch) -> None:
    body = json.dumps({"zen": "hi", "repository": REPO}).encode()
    out, queue = _accept(monkeypatch, body, "ping", sign(body), FakeRedis())
    assert out == {"status": "ignored"} and not queue.jobs


def test_links_by_source() -> None:
    gitlab = repo_url("https://gitlab.acme.io/", "grp/api", "gitlab")
    hub = repo_url("https://github.com", "acme/api", "github")
    assert web_link(gitlab, "mr", 7) == "https://gitlab.acme.io/grp/api/-/merge_requests/7"
    assert web_link(hub, "mr", 7) == "https://github.com/acme/api/pull/7"
    assert web_link(hub, "commit", "abc") == "https://github.com/acme/api/commit/abc"
    assert web_link(hub, "blob", "abc/a.py") == "https://github.com/acme/api/blob/abc/a.py"
    assert web_link(gitlab, "tree", "main") == "https://gitlab.acme.io/grp/api/-/tree/main"
    assert web_link("https://x/y", "issue", 3) == "https://x/y/-/issues/3"  # untagged: GitLab
    assert web_link(None, "mr", 1) is None
    assert tagged("u", None).kind == "gitlab"


def _connection(cid: int, kind: str, base: str) -> Connection:
    return Connection(id=cid, name=f"c{cid}", kind=kind, base_url=base, token_encrypted="x")


def test_github_repo_links_resolve_to_owner_and_repo() -> None:
    gl = _connection(1, "gitlab", "https://gitlab.acme.io")
    gh = _connection(2, "github", "https://github.com")
    both = [gl, gh]
    for text in (
        "https://github.com/acme/api",
        "https://www.github.com/acme/api/pull/7/files",
        "https://github.com/acme/api.git",
        "git@github.com:acme/api.git",
        "https://github.com/acme/api/tree/main/src",
    ):
        connection, ref = resolve_repo_ref(parse_repo_ref(text), both, None)
        assert (connection.id, ref) == (2, "acme/api"), text
    connection, ref = resolve_repo_ref(parse_repo_ref("acme/api/pull/7"), [gh], None)
    assert (connection.id, ref) == (2, "acme/api")
    connection, ref = resolve_repo_ref(
        parse_repo_ref("https://gitlab.acme.io/grp/sub/api"), both, None
    )
    assert (connection.id, ref) == (1, "grp/sub/api")


def test_login_names_are_trusted_except_on_github_com() -> None:
    from app.identity.platform import logins_are_company_names

    assert logins_are_company_names(Connection(kind="gitlab", base_url="https://gitlab.acme.vn"))
    assert logins_are_company_names(Connection(kind="github", base_url="https://github.acme.vn"))
    assert not logins_are_company_names(Connection(kind="github", base_url="https://github.com"))
