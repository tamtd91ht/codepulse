from typing import Any

from app.review.postprocess import MAX_EXCERPT_LINES, fingerprint, postprocess
from app.review.prepare import parse_diff
from app.review.schema import LLMFinding

DIFF = """@@ -10,3 +10,4 @@
 conn = db()
-q = "SELECT 1"
+q = "SELECT * FROM users WHERE name = '" + user + "'"
+rows = conn.execute(q)
 return rows
"""
FILES = {"app/auth.py": parse_diff("app/auth.py", DIFF)}


def finding(**overrides: Any) -> LLMFinding:
    base = {
        "severity": "critical",
        "category": "security",
        "file_path": "app/auth.py",
        "line_start": 11,
        "line_end": 12,
        "title": "SQL injection",
        "message": "m",
        "suggestion": "s",
        "confidence": 0.9,
    }
    return LLMFinding.model_validate({**base, **overrides})


def test_valid_finding_gets_excerpt_and_fingerprint() -> None:
    (f,) = postprocess([finding()], FILES, 0.5).findings
    assert f.severity == "critical"
    assert f.code_excerpt.splitlines() == [
        '+q = "SELECT * FROM users WHERE name = \'" + user + "\'"',
        "+rows = conn.execute(q)",
    ]
    assert len(f.fingerprint) == 64


def test_drops_low_confidence_unknown_files_and_lines_outside_hunks() -> None:
    result = postprocess(
        [
            finding(confidence=0.3),
            finding(file_path="other.py"),
            finding(line_start=200, line_end=201),
        ],
        FILES,
        0.5,
    )
    assert result.findings == []
    assert result.dropped == {"low_confidence": 1, "file_not_in_diff": 1, "line_not_in_diff": 1}


def test_context_line_is_downgraded_to_info() -> None:
    (f,) = postprocess([finding(line_start=10, line_end=10)], FILES, 0.5).findings
    assert f.severity == "info"


def test_duplicates_across_chunks_keep_the_strongest() -> None:
    result = postprocess(
        [finding(severity="high", confidence=0.95), finding(), finding(confidence=0.6)], FILES, 0.5
    )
    (f,) = result.findings
    assert (f.severity, f.confidence) == ("critical", 0.9)
    assert result.dropped["duplicate"] == 2


def test_fingerprint_ignores_line_numbers_and_whitespace() -> None:
    assert fingerprint("a.py", "bug", "x  =  1", "t") == fingerprint("a.py", "bug", "x = 1", "t")
    assert fingerprint("a.py", "bug", "x = 1", "t") != fingerprint("a.py", "security", "x = 1", "t")


def test_excerpt_is_capped() -> None:
    body = "".join(f"+line {i}\n" for i in range(100))
    files = {"big.py": parse_diff("big.py", f"@@ -0,0 +1,100 @@\n{body}")}
    (f,) = postprocess(
        [finding(file_path="big.py", line_start=1, line_end=100)], files, 0.5
    ).findings
    assert len(f.code_excerpt.splitlines()) == MAX_EXCERPT_LINES


def test_secrets_in_the_models_text_are_redacted() -> None:
    token = "sk-ant-api03-" + "x" * 40
    (f,) = postprocess(
        [
            finding(
                title=f"Token {token} lộ",
                message=f"Thấy {token} nối vào SQL; password = 'hunter22'",
                suggestion=f"Xoá {token}",
            )
        ],
        FILES,
        0.5,
    ).findings
    for text in (f.title, f.message, f.suggestion):
        assert token not in text and "***REDACTED***" in text
    assert "hunter22" not in f.message


def test_findings_sorted_by_severity() -> None:
    result = postprocess(
        [
            finding(severity="low", title="a", line_start=12, line_end=12, category="style"),
            finding(),
        ],
        FILES,
        0.5,
    )
    assert [f.severity for f in result.findings] == ["critical", "low"]


def test_one_problem_reported_twice_on_the_same_lines_counts_once() -> None:
    # docs/specs/36 §4 (11.9): different titles and line ranges, so different fingerprints.
    result = postprocess(
        [
            finding(severity="high", title="Nối chuỗi vào SQL", line_start=11, line_end=11),
            finding(title="SQL injection", line_start=11, line_end=12),
            finding(title="Thiếu log", category="maintainability", line_start=11, line_end=12),
            finding(
                severity="low", title="Tên biến q", category="style", line_start=12, line_end=12
            ),
        ],
        FILES,
        0.5,
    )
    assert [(f.severity, f.title) for f in result.findings] == [
        ("critical", "SQL injection"),
        ("critical", "Thiếu log"),  # another category: another problem
        ("low", "Tên biến q"),
    ]
    assert "Cùng vùng dòng, review còn nêu: Nối chuỗi vào SQL." in result.findings[0].message
    assert result.dropped["same_lines"] == 1


def test_a_remark_on_a_whole_block_does_not_swallow_one_on_a_few_lines() -> None:
    from app.review.postprocess import Finding, merge_overlapping

    def at(start: int, end: int, title: str, severity: str = "high") -> Finding:
        return Finding(severity, "security", "a.py", start, end, title, "m", "s", 0.9, "", title)

    wide, narrow = at(1, 200, "Hàm quá dài"), at(50, 52, "Thiếu kiểm tra quyền")
    assert merge_overlapping([wide, narrow]) == ([wide, narrow], 0)
    note = at(50, 52, "Ghi chú", severity="info")
    assert merge_overlapping([narrow, note])[1] == 0  # a scored finding and a note stay apart
    near = at(48, 55, "Không kiểm tra quyền trước khi xoá")
    kept, merged = merge_overlapping([near, narrow])
    assert merged == 1 and len(kept) == 1 and "Cùng vùng dòng" in kept[0].message


def test_a_problem_that_was_there_before_is_a_note_not_a_score() -> None:
    """docs/specs/37 §3: the change only touched the line; the author is told, not charged."""
    said = {
        "severity": "high",
        "title": "Thiếu kiểm tra thu hồi token",
        "message": "Route không gọi requireNotRevoked(); có từ trước, commit chỉ đổi thứ tự.",
    }
    result = postprocess([finding(**said, origin="pre_existing")], FILES, 0.5)
    (note,) = result.findings
    assert note.severity == "info"
    assert note.message.startswith("[có từ trước] Route không gọi")
    assert "Mức review báo: high" in note.message
    assert result.dropped["pre_existing_as_info"] == 1
    # Introduced or worsened by the change, or not said: scored as reported.
    for origin in ("introduced", "worsened", None, "whatever"):
        (kept,) = postprocess([finding(**said, origin=origin)], FILES, 0.5).findings
        assert kept.severity == "high"
    # A secret written in the code is rotated whoever wrote it first.
    secret = finding(origin="pre_existing", title="Hard-coded API key", message="Key ghi cứng.")
    assert postprocess([secret], FILES, 0.5).findings[0].severity == "critical"
    # Lines the change only adds are its own: nothing was there before.
    added = (
        "@@ -10,2 +10,4 @@\n conn = db()\n+q = build(user)\n+rows = conn.execute(q)\n return rows\n"
    )
    only_added = {"app/auth.py": parse_diff("app/auth.py", added)}
    refused = postprocess([finding(**said, origin="pre_existing")], only_added, 0.5)
    assert refused.findings[0].severity == "high"
    assert refused.dropped["pre_existing_refused"] == 1
    # Nothing is pre-existing in a file the change adds.
    new = {"app/auth.py": parse_diff("app/auth.py", DIFF, new_file=True)}
    (charged,) = postprocess([finding(**said, origin="pre_existing")], new, 0.5).findings
    assert charged.severity == "high"
