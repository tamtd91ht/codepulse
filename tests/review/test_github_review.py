"""AI review of a GitHub pull request (docs/specs/34): the same service, GitHub endpoints."""

import json
from typing import Any

import pytest
import respx
from sqlalchemy.orm import Session

from app.collector.github.client import GitHubClient
from app.models import MergeRequest, Project
from app.review.providers import FakeLLMProvider, ReviewPrompt
from app.review.service import ReviewService
from tests.collector.test_github_client import HEAD, REPO, pull
from tests.collector.test_github_sync import github_project
from tests.review.test_service import SETTINGS

pytestmark = pytest.mark.integration

DIFF = "@@ -1,3 +1,6 @@\n a\n b\n c\n+q = 'SELECT * FROM t WHERE id=' + uid\n+run(q)\n+ok()"


def sqli(prompt: ReviewPrompt) -> dict[str, Any]:
    return {
        "summary": "Query added.",
        "score": 40,
        "findings": [
            {
                "severity": "critical",
                "category": "security",
                "file_path": "app/db.py",
                "line_start": 4,
                "line_end": 4,
                "title": "SQL injection",
                "message": "Input concatenated into SQL.",
                "suggestion": "Parameterize.",
                "confidence": 0.9,
            }
        ],
    }


def test_review_of_a_pull_request_posts_comment_and_inline(db_session: Session) -> None:
    project: Project = github_project(db_session)
    project.post_mr_comment = True
    project.post_mr_inline = True
    mr = MergeRequest(project_id=project.id, iid=7, title="PR 7", head_sha=HEAD)
    db_session.add(mr)
    db_session.flush()
    with (
        respx.mock(assert_all_called=False) as router,
        GitHubClient("https://github.com", "t", max_per_second=1000) as client,
    ):
        router.get(f"{REPO}/pulls/7").respond(json=pull(7, "2026-12-02T00:00:00Z"))
        router.get(f"{REPO}/pulls/7/files").respond(
            json=[{"filename": "app/db.py", "status": "modified", "patch": DIFF, "changes": 3}]
        )
        router.get(f"{REPO}/issues/7/timeline").respond(json=[])
        note = router.post(f"{REPO}/issues/7/comments").respond(201, json={"id": 77})
        router.get(f"{REPO}/pulls/7/comments").respond(json=[])
        inline = router.post(f"{REPO}/pulls/7/comments").respond(201, json={"id": 88})
        # Anything else (file context, .claude, knowledge): not found on this repo.
        router.route(host="api.github.com").respond(404, json={"message": "Not Found"})
        review = ReviewService(db_session, client, FakeLLMProvider(sqli), SETTINGS).review_mr(
            project, mr, HEAD
        )

    assert review is not None and review.status == "done"
    assert note.call_count == 1
    assert "SQL injection" in json.loads(note.calls.last.request.content)["body"]
    assert inline.call_count == 1
    sent = json.loads(inline.calls.last.request.content)
    assert (sent["commit_id"], sent["path"], sent["line"], sent["side"]) == (
        HEAD,
        "app/db.py",
        4,
        "RIGHT",
    )
