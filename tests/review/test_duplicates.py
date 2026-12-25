"""A finding another review of the repo holds open is a note, not a second charge
(docs/specs/37 §3)."""

from typing import Any

from app.review.duplicates import Open, apply
from app.review.postprocess import Finding


def finding(**kw: Any) -> Finding:
    base: dict[str, Any] = {
        "severity": "high",
        "category": "security",
        "file_path": "src/routes/users.ts",
        "line_start": 10,
        "line_end": 12,
        "title": "Thiếu requireNotRevoked()",
        "message": "Route không kiểm tra thu hồi.",
        "suggestion": "",
        "confidence": 0.9,
        "code_excerpt": "",
        "fingerprint": "fp-1",
    }
    return Finding(**{**base, **kw})


def held(**kw: Any) -> Open:
    base: dict[str, Any] = {
        "id": 141,
        "review_id": 77,
        "fingerprint": "fp-1",
        "file_path": "src/routes/users.ts",
        "category": "security",
        "title": "Thiếu requireNotRevoked()",
        "severity": "high",
        "line_start": 10,
        "line_end": 12,
    }
    return Open(**{**base, **kw})


def test_the_same_fingerprint_held_open_elsewhere_is_a_note_naming_it() -> None:
    out, merged = apply([finding()], [held()])
    assert out[0].severity == "info" and out[0].duplicate_of == 141
    assert "Trùng finding #141 đang mở (review #77, mức high)" in out[0].message
    assert "mức review báo: high" in out[0].message
    assert merged == [
        {
            "duplicate_of": 141,
            "review": 77,
            "file_path": "src/routes/users.ts",
            "line_start": 10,
            "title": "Thiếu requireNotRevoked()",
            "from": "high",
        }
    ]


def test_the_same_file_category_and_title_is_the_same_problem() -> None:
    moved = finding(fingerprint="fp-other", title="  thiếu  requireNotRevoked() ")
    out, _ = apply([moved], [held(fingerprint="fp-old")])
    assert out[0].duplicate_of == 141
    # Another file, or another category, is another finding (the register's business).
    for other in (
        finding(fingerprint="x", file_path="src/routes/tasks.ts"),
        finding(fingerprint="x", category="bug"),
    ):
        out, merged = apply([other], [held(fingerprint="fp-old")])
        assert out[0].severity == "high" and out[0].duplicate_of is None and merged == []


def test_the_oldest_open_finding_is_the_one_named() -> None:
    out, _ = apply([finding()], [held(id=141), held(id=155, review_id=80)])
    assert out[0].duplicate_of == 141


def test_notes_decided_findings_and_secrets_are_left_alone() -> None:
    note = finding(severity="info")
    refuted = finding(status="rejected")
    secret = finding(title="Hard-coded API key", message="Key ghi cứng trong code.")
    out, merged = apply([note, refuted, secret], [held()])
    assert [f.duplicate_of for f in out] == [None, None, None] and merged == []
    assert [f.severity for f in out] == ["info", "high", "high"]


def test_a_finding_already_decided_in_this_change_keeps_that_decision() -> None:
    out, merged = apply([finding()], [held()], frozenset({"fp-1"}))
    assert out[0].severity == "high" and out[0].duplicate_of is None and merged == []


def test_the_same_title_elsewhere_in_the_file_is_another_problem() -> None:
    """A generic title ("Thiếu kiểm tra quyền") names many bugs: only near the same lines."""
    far = finding(fingerprint="fp-other", line_start=200, line_end=204)
    out, merged = apply([far], [held(fingerprint="fp-old")])
    assert out[0].severity == "high" and out[0].duplicate_of is None and merged == []
    shifted = finding(fingerprint="fp-other", line_start=18, line_end=20)  # moved a little
    assert apply([shifted], [held(fingerprint="fp-old")])[0][0].duplicate_of == 141
    unplaced = held(fingerprint="fp-old", line_start=None, line_end=None)
    assert apply([finding(fingerprint="fp-other")], [unplaced])[0][0].duplicate_of is None


def test_a_heavier_finding_is_never_free_because_a_lighter_one_is_open() -> None:
    worse = finding(severity="critical")
    out, merged = apply([worse], [held(severity="low")])
    assert out[0].severity == "critical" and out[0].duplicate_of is None and merged == []
    assert apply([finding(severity="medium")], [held()])[0][0].duplicate_of == 141
