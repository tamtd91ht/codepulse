import json
from decimal import Decimal
from typing import Any

import httpx
import respx

from app.collector.gitlab.client import GitLabClient
from app.models import Review, ReviewFinding
from app.review.inline import MAX_INLINE, anchor_for, anchors, key_of, pick, post, render
from tests.collector.fake_gitlab import API, BASE

DISCUSSIONS = f"{API}/projects/7/merge_requests/3/discussions"
HEAD = "h" * 40
REFS = {"base_sha": "b" * 40, "start_sha": "s" * 40, "head_sha": HEAD}
DIFF = "@@ -10,4 +10,5 @@ def f():\n ctx_a\n-old\n+new_1\n+new_2\n ctx_b\n ctx_c\n"
ENTRIES: list[dict[str, Any]] = [{"old_path": "app/x.py", "new_path": "app/x.py", "diff": DIFF}]


def finding(
    severity: str = "critical",
    line: int = 11,
    *,
    title: str = "SQL injection",
    verified: str = "confirmed",
    status: str = "open",
    confidence: float = 0.9,
    fingerprint: str | None = "f" * 64,
    line_end: int | None = None,
) -> ReviewFinding:
    return ReviewFinding(
        severity=severity,
        category="security",
        rule_id="RK-SEC-1",
        file_path="app/x.py",
        line_start=line,
        line_end=line_end,
        title=title,
        message="Câu SQL ghép chuỗi từ input.",
        suggestion="Dùng tham số.",
        confidence=Decimal(str(confidence)),
        verified=verified,
        status=status,
        fingerprint=fingerprint,
    )


def review() -> Review:
    return Review(reviewed_sha=HEAD, rubric_version="v4", score=Decimal("40"))


def test_anchors_map_added_and_context_lines() -> None:
    lines = anchors(ENTRIES)["app/x.py"]
    assert sorted(lines) == [10, 11, 12, 13, 14]
    assert (lines[10].old_line, lines[10].added) == (10, False)
    assert (lines[11].old_line, lines[11].added) == (None, True)
    assert (lines[13].old_line, lines[14].old_line) == (12, 13)  # the deleted line shifts old


def test_anchors_skip_deleted_and_empty_files() -> None:
    entries: list[dict[str, Any]] = [
        {"new_path": "gone.py", "diff": DIFF, "deleted_file": True},
        {"new_path": "bin.png", "diff": ""},
    ]
    assert anchors(entries) == {}


def test_anchor_prefers_first_line_then_an_added_line_in_range() -> None:
    lines = anchors(ENTRIES)
    assert anchor_for(finding(line=13), lines).new_line == 13  # type: ignore[union-attr]
    f = finding(line=5, line_end=12)
    assert anchor_for(f, lines).new_line == 11  # type: ignore[union-attr]
    assert anchor_for(finding(line=40), lines) is None


def test_pick_keeps_counted_critical_high_most_severe_first() -> None:
    chosen = pick(
        review(),
        [
            finding("high", title="race"),
            finding("critical", title="sqli"),
            finding("medium", title="naming"),
            finding("critical", title="ghost", verified="rejected", status="rejected"),
            finding("critical", title="doubt", verified="unverified", confidence=0.5),
            finding("high", title="disputed", status="false_positive"),
        ],
    )
    assert [f.title for f in chosen] == ["sqli", "race"]


def test_render_carries_marker_and_text() -> None:
    body = render(review(), finding())
    assert body.startswith(f"<!-- codepulse-finding:{'f' * 32} -->")
    assert "🔴 **critical** · security · `RK-SEC-1`" in body
    assert "**SQL injection**" in body and "**Gợi ý:** Dùng tham số." in body
    assert "đã kiểm chứng" in body


def test_key_without_fingerprint_is_stable_across_line_moves() -> None:
    a, b = finding(fingerprint=None), finding(fingerprint=None, line=40)
    assert key_of(a) == key_of(b) and len(key_of(a)) == 32


def test_pick_follows_the_configured_unverified_threshold() -> None:
    doubtful = [finding(verified="unverified", confidence=0.6)]
    assert pick(review(), doubtful) == []
    assert len(pick(review(), doubtful, min_confidence_unverified=0.5)) == 1


@respx.mock
def test_a_renamed_file_sends_both_paths() -> None:
    respx.get(DISCUSSIONS).respond(json=[])
    route = respx.post(DISCUSSIONS).respond(201, json={})
    entries = [{"old_path": "app/old.py", "new_path": "app/x.py", "diff": DIFF}]
    with GitLabClient(BASE, "t") as client:
        assert post(client, 7, 3, review(), [finding()], entries, REFS, HEAD) == 1
    position = json.loads(route.calls.last.request.content)["position"]
    assert (position["old_path"], position["new_path"]) == ("app/old.py", "app/x.py")


@respx.mock
def test_a_failed_post_is_not_retried() -> None:
    respx.get(DISCUSSIONS).respond(json=[])
    route = respx.post(DISCUSSIONS).respond(502)
    with GitLabClient(BASE, "t") as client:
        assert post(client, 7, 3, review(), [finding()], ENTRIES, REFS, HEAD) == 0
    assert route.call_count == 1


@respx.mock
def test_posts_once_per_finding_with_position() -> None:
    discussions: list[dict[str, Any]] = [{"notes": [{"body": "LGTM"}]}]

    def create(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        discussions.append({"notes": [{"body": payload["body"]}]})
        return httpx.Response(201, json={"id": "d1"})

    respx.get(DISCUSSIONS).mock(side_effect=lambda r: httpx.Response(200, json=discussions))
    route = respx.post(DISCUSSIONS).mock(side_effect=create)
    findings = [finding(line=11), finding("high", line=13, title="race", fingerprint="a" * 64)]
    with GitLabClient(BASE, "t") as client:
        assert post(client, 7, 3, review(), findings, ENTRIES, REFS, HEAD) == 2
        # A re-review of the same MR does not post the same findings again.
        assert post(client, 7, 3, review(), findings, ENTRIES, REFS, HEAD) == 0
    assert route.call_count == 2
    first = json.loads(route.calls[0].request.content)["position"]
    assert first == {
        "position_type": "text",
        "base_sha": REFS["base_sha"],
        "start_sha": REFS["start_sha"],
        "head_sha": HEAD,
        "old_path": "app/x.py",
        "new_path": "app/x.py",
        "new_line": 11,
    }
    second = json.loads(route.calls[1].request.content)["position"]
    assert (second["new_line"], second["old_line"]) == (13, 12)  # context line: both lines


@respx.mock
def test_skips_when_the_mr_moved_on_or_refs_are_missing() -> None:
    route = respx.post(DISCUSSIONS).respond(201, json={})
    with GitLabClient(BASE, "t") as client:
        moved = {**REFS, "head_sha": "x" * 40}
        assert post(client, 7, 3, review(), [finding()], ENTRIES, moved, HEAD) == 0
        assert post(client, 7, 3, review(), [finding()], ENTRIES, None, HEAD) == 0
    assert route.call_count == 0


@respx.mock
def test_caps_the_number_of_discussions() -> None:
    respx.get(DISCUSSIONS).respond(json=[])
    route = respx.post(DISCUSSIONS).respond(201, json={})
    many = [finding(line=11, fingerprint=f"{i:032x}" + "0" * 32) for i in range(MAX_INLINE + 3)]
    with GitLabClient(BASE, "t") as client:
        assert post(client, 7, 3, review(), many, ENTRIES, REFS, HEAD) == MAX_INLINE
    assert route.call_count == MAX_INLINE


@respx.mock
def test_gitlab_errors_never_fail_the_review() -> None:
    respx.get(DISCUSSIONS).respond(json=[])
    route = respx.post(DISCUSSIONS).mock(
        side_effect=[
            httpx.Response(400, json={"message": "line_code"}),
            httpx.Response(201, json={}),
        ]
    )
    findings = [finding(line=11), finding(line=12, fingerprint="a" * 64)]
    with GitLabClient(BASE, "t") as client:
        assert post(client, 7, 3, review(), findings, ENTRIES, REFS, HEAD) == 1
    assert route.call_count == 2


@respx.mock
def test_stops_on_forbidden() -> None:
    respx.get(DISCUSSIONS).respond(json=[])
    route = respx.post(DISCUSSIONS).respond(403)
    findings = [finding(line=11), finding(line=12, fingerprint="a" * 64)]
    with GitLabClient(BASE, "t") as client:
        assert post(client, 7, 3, review(), findings, ENTRIES, REFS, HEAD) == 0
    assert route.call_count == 1


@respx.mock
def test_unreadable_discussions_post_nothing() -> None:
    respx.get(DISCUSSIONS).respond(500)
    route = respx.post(DISCUSSIONS).respond(201)
    with GitLabClient(BASE, "t") as client:
        assert post(client, 7, 3, review(), [finding()], ENTRIES, REFS, HEAD) == 0
    assert route.call_count == 0
