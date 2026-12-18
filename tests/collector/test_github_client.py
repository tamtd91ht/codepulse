"""GitHubClient answers like GitLabClient (docs/specs/34 §2)."""

import io
import json
import tarfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from app.collector.github.client import (
    GITHUB_ID_BASE,
    KIND_ISSUE_COMMENT,
    KIND_REVIEW_COMMENT,
    GitHubClient,
    NotSupported,
    api_url,
    decode_id,
    encode_id,
    web_url,
)
from app.collector.gitlab.client import GitLabError
from app.collector.gitlab.collect import GitLabCollector, Known
from app.collector.gitlab.extract import extract, first_review_at, review_rounds
from app.models import Project, RawGitlab

API = "https://api.github.com"
REPO = f"{API}/repositories/42"
SHA = "a" * 40
HEAD = "b" * 40


def user(uid: int, login: str) -> dict[str, Any]:
    return {"id": uid, "login": login, "type": "User", "html_url": f"https://github.com/{login}"}


def pull(number: int, updated: str, **extra: Any) -> dict[str, Any]:
    return {
        "id": 9000 + number,
        "number": number,
        "title": f"PR {number}",
        "body": "Closes #3",
        "state": "open",
        "user": user(1, "alice"),
        "head": {"ref": "feature/x", "sha": HEAD},
        "base": {"ref": "main", "sha": SHA},
        "created_at": "2026-12-01T08:00:00Z",
        "updated_at": updated,
        "merged_at": None,
        "closed_at": None,
        "merge_commit_sha": "c" * 40,
        "labels": [{"name": "bug"}],
        "requested_reviewers": [user(2, "bob")],
        "html_url": f"https://github.com/acme/api/pull/{number}",
        **extra,
    }


def gh_commit(sha: str, *, files: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "sha": sha,
        "commit": {
            "message": "Fix parser\n\nlonger text",
            "author": {"name": "Alice", "email": "alice@acme.io", "date": "2026-12-01T09:00:00Z"},
            "committer": {
                "name": "Alice",
                "email": "alice@acme.io",
                "date": "2026-12-01T09:01:00Z",
            },
        },
        "parents": [{"sha": "0" * 40}],
        "html_url": f"https://github.com/acme/api/commit/{sha}",
    }
    if files is not None:
        out["files"] = files
        out["stats"] = {"additions": 2, "deletions": 1, "total": 3}
    return out


PATCH = "@@ -1,2 +1,3 @@\n a\n-b\n+c\n+d"


def client() -> GitHubClient:
    return GitHubClient("https://github.com", "t", sleep=lambda s: None)


def test_api_and_web_urls() -> None:
    assert api_url("https://github.com") == "https://api.github.com"
    assert api_url("https://api.github.com/") == "https://api.github.com"
    assert api_url("https://ghe.acme.io") == "https://ghe.acme.io/api/v3"
    assert api_url("https://ghe.acme.io/api/v3") == "https://ghe.acme.io/api/v3"
    assert web_url("https://api.github.com") == "https://github.com"
    assert web_url("https://ghe.acme.io/api/v3") == "https://ghe.acme.io"


def test_ids_round_trip_below_the_jira_offset() -> None:
    value = encode_id(KIND_REVIEW_COMMENT, 1_234_567_890)
    assert GITHUB_ID_BASE < value < 10**15
    assert decode_id(value) == (KIND_REVIEW_COMMENT, 1_234_567_890)
    assert decode_id(77) == (0, 77)


@respx.mock
def test_headers_and_project() -> None:
    route = respx.get(REPO).respond(
        json={
            "id": 42,
            "name": "api",
            "full_name": "acme/api",
            "default_branch": "main",
            "html_url": "https://github.com/acme/api",
            "private": True,
            "owner": {"login": "acme", "type": "Organization"},
        }
    )
    with client() as c:
        project = c.project(42)
    assert project["path_with_namespace"] == "acme/api"
    assert project["default_branch"] == "main" and project["visibility"] == "private"
    sent = route.calls.last.request
    assert sent.headers["Authorization"] == "Bearer t"
    assert sent.headers["X-GitHub-Api-Version"] == "2022-11-28"


@respx.mock
def test_merge_requests_oldest_first_and_stop_at_the_window() -> None:
    respx.get(f"{REPO}/pulls").respond(
        json=[
            pull(3, "2026-12-03T00:00:00Z"),
            pull(2, "2026-12-02T00:00:00Z", state="closed", merged_at="2026-12-02T00:00:00Z"),
            pull(1, "2026-11-01T00:00:00Z"),  # before the window: never asked further
        ]
    )
    with client() as c:
        mrs = list(c.merge_requests(42, datetime(2026, 12, 1, tzinfo=UTC)))
    assert [m["iid"] for m in mrs] == [2, 3]
    merged, opened = mrs
    assert merged["state"] == "merged" and merged["merge_commit_sha"] == "c" * 40
    assert opened["state"] == "opened" and opened["merge_commit_sha"] is None
    assert opened["author"] == {**opened["author"], "id": 1, "username": "alice"}
    assert opened["reviewers"][0]["username"] == "bob"
    assert opened["labels"] == ["bug"] and opened["description"] == "Closes #3"
    assert opened["diff_refs"] == {"base_sha": SHA, "start_sha": SHA, "head_sha": HEAD}
    assert opened["created_at"] == "2026-12-01T08:00:00+00:00"


@respx.mock
def test_diffs_are_gitlab_entries() -> None:
    respx.get(f"{REPO}/pulls/7/files").respond(
        json=[
            {"filename": "a.py", "status": "modified", "patch": PATCH, "changes": 3},
            {"filename": "new.py", "previous_filename": "old.py", "status": "renamed"},
            {"filename": "big.bin", "status": "added", "changes": 9000},
            {"filename": "gone.py", "status": "removed", "patch": "@@ -1 +0,0 @@\n-x"},
        ]
    )
    with client() as c:
        entries = c.mr_diffs(42, 7)
    assert entries[0] == {
        "old_path": "a.py",
        "new_path": "a.py",
        "diff": PATCH,
        "new_file": False,
        "deleted_file": False,
        "renamed_file": False,
        "too_large": False,
    }
    assert (entries[1]["old_path"], entries[1]["renamed_file"]) == ("old.py", True)
    assert entries[2]["too_large"] and entries[2]["new_file"]
    assert entries[3]["deleted_file"]


@respx.mock
def test_commit_diff_follows_file_pages() -> None:
    first = gh_commit(SHA, files=[{"filename": "a.py", "status": "modified", "patch": PATCH}])
    second = {"files": [{"filename": "b.py", "status": "added", "patch": "@@ -0,0 +1 @@\n+x"}]}
    respx.get(f"{REPO}/commits/{SHA}", params={"page": "2"}).respond(json=second)
    respx.get(f"{REPO}/commits/{SHA}").respond(
        json=first, headers={"Link": f'<{REPO}/commits/{SHA}?page=2>; rel="next"'}
    )
    with client() as c:
        entries = c.commit_diff(42, SHA)
        one = c.commit(42, SHA)
    assert [e["new_path"] for e in entries] == ["a.py", "b.py"]
    assert one["id"] == SHA and one["title"] == "Fix parser"
    assert one["author_email"] == "alice@acme.io" and one["parent_ids"] == ["0" * 40]


TIMELINE = [
    {"event": "committed", "sha": "d" * 40, "committer": {"date": "2026-12-01T09:00:00Z"}},
    {
        "event": "reviewed",
        "id": 501,
        "user": user(2, "bob"),
        "state": "changes_requested",
        "body": "",
        "submitted_at": "2026-12-01T10:00:00Z",
    },
    {
        "event": "line-commented",
        "comments": [
            {"id": 601, "user": user(2, "bob"), "body": "nit", "created_at": "2026-12-01T10:01:00Z"}
        ],
    },
    {"event": "committed", "sha": "e" * 40, "committer": {"date": "2026-12-01T11:00:00Z"}},
    {
        "event": "commented",
        "id": 701,
        "actor": user(1, "alice"),
        "body": "done",
        "created_at": "2026-12-01T11:05:00Z",
    },
    {"event": "labeled", "id": 801},
]


@respx.mock
def test_notes_come_from_the_timeline() -> None:
    respx.get(f"{API}/repositories/42/issues/7/timeline").respond(json=TIMELINE)
    with client() as c:
        notes = list(c.mr_notes(42, 7))
    assert [(n["system"], n["body"][:14]) for n in notes] == [
        (True, "added 1 commit"),
        (False, "changes_reques"),
        (False, "nit"),
        (True, "added 1 commit"),
        (False, "done"),
    ]
    assert decode_id(notes[4]["id"]) == (KIND_ISSUE_COMMENT, 701)
    assert notes[1]["author"]["username"] == "bob"


@respx.mock
def test_collector_runs_unchanged_on_github() -> None:
    """The GitLab collector + extract on a GitHub repo: commits, PR, notes, runs."""
    respx.get(REPO).respond(
        json={"id": 42, "full_name": "acme/api", "default_branch": "main", "owner": {}}
    )
    respx.get(f"{REPO}/commits").respond(json=[gh_commit(SHA)])
    respx.get(f"{REPO}/commits/{SHA}").respond(
        json=gh_commit(SHA, files=[{"filename": "a.py", "status": "modified", "patch": PATCH}])
    )
    respx.get(f"{REPO}/pulls").respond(json=[pull(7, "2026-12-02T00:00:00Z")])
    respx.get(f"{REPO}/pulls/7/commits").respond(json=[gh_commit(HEAD)])
    respx.get(f"{REPO}/issues/7/timeline").respond(json=TIMELINE)
    respx.get(f"{REPO}/pulls/7/files").respond(
        json=[{"filename": "a.py", "status": "modified", "patch": PATCH}]
    )
    respx.get(f"{REPO}/actions/runs").respond(
        json={
            "total_count": 1,
            "workflow_runs": [
                {
                    "id": 3001,
                    "head_sha": HEAD,
                    "head_branch": "feature/x",
                    "status": "completed",
                    "conclusion": "failure",
                    "event": "pull_request",
                    "created_at": "2026-12-01T09:00:00Z",
                    "run_started_at": "2026-12-01T09:00:10Z",
                    "updated_at": "2026-12-01T09:05:10Z",
                    "html_url": "https://github.com/acme/api/actions/runs/3001",
                }
            ],
        }
    )
    respx.get(f"{REPO}/environments").respond(json={"total_count": 0, "environments": []})
    respx.get(f"{REPO}/deployments").respond(json=[])
    respx.get(f"{REPO}/issues").respond(
        json=[
            {"id": 11, "number": 3, "title": "Bug", "state": "open", "labels": []},
            {"id": 12, "number": 7, "title": "PR 7", "state": "open", "pull_request": {}},
        ]
    )
    project = Project(id=1, external_id=42, path_with_namespace="acme/api")
    rows: list[RawGitlab] = []
    with client() as c:
        GitLabCollector(c).fetch(project, None, Known(), rows, incident_labels=())
    out = extract(rows)

    assert out.default_branch == "main"
    assert out.commits[SHA].author_email == "alice@acme.io"
    assert [(f.path, f.additions, f.deletions) for f in out.commits[SHA].files or []] == [
        ("a.py", 2, 1)
    ]
    mr = out.merge_requests[7]
    assert (mr.state, mr.source_branch, mr.head_sha) == ("opened", "feature/x", HEAD)
    assert first_review_at(mr) == datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    assert review_rounds(mr) == 1  # bob reviewed, then a commit was pushed
    run = next(iter(out.pipelines.values()))
    assert (run.status, run.source, run.duration_sec) == ("failed", "merge_request_event", 300)
    assert decode_id(run.id) == (0, 3001)
    assert list(out.issues) == [3]  # the PR is not an issue


@respx.mock
def test_issues_have_no_type_and_incidents_go_by_label() -> None:
    route = respx.get(f"{REPO}/issues").respond(json=[])
    with client() as c:
        assert list(c.issues(42, None, issue_type="incident")) == []
        list(c.issues(42, None, labels="incident"))
    assert route.call_count == 1
    assert route.calls.last.request.url.params["labels"] == "incident"


@respx.mock
def test_closed_by_reads_merged_prs_of_the_same_repo() -> None:
    respx.get(f"{REPO}/issues/3/timeline").respond(
        json=[
            {
                "event": "cross-referenced",
                "source": {
                    "issue": {
                        "number": 7,
                        "pull_request": {"merged_at": "2026-12-02T00:00:00Z"},
                        "repository": {"id": 42},
                    }
                },
            },
            {
                "event": "cross-referenced",
                "source": {
                    "issue": {
                        "number": 8,
                        "pull_request": {"merged_at": None},
                        "repository": {"id": 42},
                    }
                },
            },
            {
                "event": "cross-referenced",
                "source": {
                    "issue": {
                        "number": 9,
                        "pull_request": {"merged_at": "x"},
                        "repository": {"id": 5},
                    }
                },
            },
        ]
    )
    with client() as c:
        assert list(c.issue_closed_by(42, 3)) == [{"iid": 7}]


@respx.mock
def test_public_email_of_a_user() -> None:
    respx.get(f"{API}/user/5").respond(json={**user(5, "carol"), "email": "carol@acme.io"})
    with client() as c:
        assert c.user(5)["public_email"] == "carol@acme.io"


@respx.mock
def test_summary_note_is_an_issue_comment_and_edits_round_trip() -> None:
    created = respx.post(f"{REPO}/issues/7/comments").respond(201, json={"id": 77, "body": "x"})
    edited = respx.patch(f"{REPO}/issues/comments/77").respond(json={"id": 77, "body": "y"})
    with client() as c:
        note = c.create_mr_note(42, 7, "x")
        assert decode_id(note["id"]) == (KIND_ISSUE_COMMENT, 77)
        c.update_mr_note(42, 7, note["id"], "y")
        with pytest.raises(NotSupported):
            c.update_mr_note(42, 7, encode_id(4, 1), "z")
    assert json.loads(created.calls.last.request.content) == {"body": "x"}
    assert json.loads(edited.calls.last.request.content) == {"body": "y"}


@respx.mock
def test_inline_discussion_is_a_review_comment_on_the_head() -> None:
    route = respx.post(f"{REPO}/pulls/7/comments").respond(201, json={"id": 1})
    respx.get(f"{REPO}/pulls/7/comments").respond(json=[{"id": 9, "body": "<!-- m -->"}])
    position = {"head_sha": HEAD, "new_path": "a.py", "new_line": 12, "old_path": "a.py"}
    with client() as c:
        c.create_mr_discussion(42, 7, "body", position)
        discussions = list(c.mr_discussions(42, 7))
    assert json.loads(route.calls.last.request.content) == {
        "body": "body",
        "commit_id": HEAD,
        "path": "a.py",
        "line": 12,
        "side": "RIGHT",
    }
    assert discussions[0]["notes"][0]["body"] == "<!-- m -->"


@respx.mock
def test_hooks_use_the_secret_and_the_three_events() -> None:
    respx.get(f"{REPO}/hooks").respond(
        json=[{"id": 3, "config": {"url": "https://cp/api/v1/webhooks/github"}}]
    )
    added = respx.post(f"{REPO}/hooks").respond(201, json={"id": 4})
    respx.delete(f"{REPO}/hooks/9").respond(404)
    with client() as c:
        assert c.project_hooks(42)[0]["url"] == "https://cp/api/v1/webhooks/github"
        c.add_project_hook(42, "https://cp/api/v1/webhooks/github", "s3cret")
        c.delete_project_hook(42, 9)  # already gone: fine
    body = json.loads(added.calls.last.request.content)
    assert body["events"] == ["push", "pull_request", "workflow_run"]
    assert body["config"]["secret"] == "s3cret" and body["config"]["content_type"] == "json"


@respx.mock
def test_rate_limit_403_waits_for_the_reset_then_retries() -> None:
    waits: list[float] = []
    route = respx.get(REPO).mock(
        side_effect=[
            httpx.Response(403, headers={"x-ratelimit-remaining": "0", "retry-after": "7"}),
            httpx.Response(200, json={"id": 42, "full_name": "acme/api", "owner": {}}),
        ]
    )
    with GitHubClient("https://github.com", "t", sleep=waits.append) as c:
        assert c.project(42)["path_with_namespace"] == "acme/api"
    assert route.call_count == 2 and waits[0] == 7.0


@respx.mock
def test_plain_403_is_not_retried() -> None:
    route = respx.get(REPO).respond(403, json={"message": "Resource not accessible"})
    with client() as c, pytest.raises(GitLabError) as err:
        c.project(42)
    assert err.value.status_code == 403 and route.call_count == 1


@respx.mock
def test_protecting_branches_is_not_supported() -> None:
    with client() as c, pytest.raises(NotSupported) as err:
        c.protect_branch(42, "main", push_access_level=40, merge_access_level=40)
    assert err.value.status_code == 501


def _tarball() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in (
            ("acme-api-abc/README.md", b"hi"),
            ("acme-api-abc/.claude/rules.md", b"rule"),
            ("acme-api-abc/.claude/agents/a.md", b"agent"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(text)
            tar.addfile(info, io.BytesIO(text))
    return buffer.getvalue()


@respx.mock
def test_archive_of_a_folder_keeps_only_that_folder(tmp_path: Path) -> None:
    respx.get(f"{REPO}/tarball/{SHA}").respond(content=_tarball())
    dest = tmp_path / "repo.tar.gz"
    with client() as c:
        size = c.archive(42, SHA, dest, 10_000_000, ".claude")
    assert size == dest.stat().st_size
    with tarfile.open(dest, "r:gz") as tar:
        assert sorted(tar.getnames()) == [
            "acme-api-abc/.claude/agents/a.md",
            "acme-api-abc/.claude/rules.md",
        ]


@respx.mock
def test_group_projects_falls_back_to_a_user() -> None:
    respx.get(f"{API}/orgs/alice").respond(404)
    respx.get(f"{API}/users/alice/repos").respond(
        json=[
            {"id": 1, "full_name": "alice/a", "owner": {}},
            {"id": 2, "full_name": "alice/old", "archived": True, "owner": {}},
        ]
    )
    with client() as c:
        assert [p["path_with_namespace"] for p in c.group_projects("alice")] == ["alice/a"]


def test_a_commit_in_two_pull_requests_is_a_note_in_each() -> None:
    from app.collector.github.client import commit_note_id, timeline_notes

    event = {"event": "committed", "sha": SHA, "committer": {"date": "2026-12-01T00:00:00Z"}}
    first, second = timeline_notes([event], "42/7"), timeline_notes([event], "42/8")
    assert first[0]["id"] != second[0]["id"]
    assert first[0]["id"] == commit_note_id("42/7", SHA)  # stable across syncs


def test_an_empty_commented_review_is_no_note() -> None:
    from app.collector.github.client import timeline_notes

    wrapper = {"event": "reviewed", "id": 5, "state": "commented", "body": None, "user": {"id": 1}}
    approved = {"event": "reviewed", "id": 6, "state": "approved", "body": "", "user": {"id": 1}}
    assert [n["body"] for n in timeline_notes([wrapper, approved])] == ["approved"]


def test_a_run_unfinished_when_stored_is_read_again() -> None:
    from app.collector.github.client import KIND_ITEM, encode_id

    run_id = encode_id(KIND_ITEM, 3001)
    with (
        respx.mock(assert_all_called=False) as router,
        GitHubClient("https://github.com", "t", max_per_second=1000) as client,
    ):
        router.get(f"{REPO}/actions/runs/3001").respond(
            json={
                "id": 3001,
                "head_sha": HEAD,
                "status": "completed",
                "conclusion": "failure",
                "created_at": "2026-11-01T09:00:00Z",
                "updated_at": "2026-12-01T09:00:00Z",
            }
        )
        assert client.lists_pipelines_by_creation
        run = client.pipeline_run(42, run_id)
    assert (run["id"], run["status"]) == (run_id, "failed")
