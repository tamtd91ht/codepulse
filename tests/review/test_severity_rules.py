"""Severity rules enforced in code (docs/specs/36 §4, 11.7)."""

from typing import Any

import pytest
from pydantic import ValidationError

from app.review.postprocess import Finding
from app.review.severity_rules import (
    BUILT_IN,
    PathRule,
    enforce,
    matches,
    project_rules,
    too_broad,
)


def finding(path: str, severity: str = "critical", **kw: Any) -> Finding:
    base: dict[str, Any] = {
        "severity": severity,
        "category": "security",
        "file_path": path,
        "line_start": 3,
        "line_end": 4,
        "title": "SQL injection",
        "message": "Nối chuỗi vào câu truy vấn.",
        "suggestion": "",
        "confidence": 0.9,
        "code_excerpt": "",
        "fingerprint": path,
    }
    return Finding(**{**base, **kw})


def test_paths_match_at_the_root_and_below_whatever_the_case() -> None:
    assert matches("tests/api/test_x.py", BUILT_IN.paths)
    assert matches("src/Test/java/OrderTest.java", BUILT_IN.paths)
    assert matches("web/src/order.spec.ts", BUILT_IN.paths)
    assert matches("README.md", BUILT_IN.paths) and matches("config/.env.dev", BUILT_IN.paths)
    assert not matches("src/main/java/Order.java", BUILT_IN.paths)
    assert not matches("src/contest/latest.py", BUILT_IN.paths)


def test_code_that_does_not_run_in_production_is_at_most_medium() -> None:
    kept = finding("src/main/Order.java")
    result = enforce([finding("src/test/OrderTest.java"), kept, finding("docs/a.md", "low")], [])
    assert [f.severity for f in result.findings] == ["medium", "critical", "low"]  # only lowers
    assert result.findings[1] is kept
    assert "«non-production-code»" in result.findings[0].message
    assert "hạ từ critical xuống medium" in result.findings[0].message
    assert result.applied == [
        {
            "rule": "non-production-code",
            "file_path": "src/test/OrderTest.java",
            "line_start": 3,
            "title": "SQL injection",
            "from": "critical",
            "to": "medium",
        }
    ]


def test_a_secret_in_a_test_file_is_still_a_leaked_secret() -> None:
    leak = finding("config/.env.dev", title="Token registry hardcode", message="Token thật.")
    assert enforce([leak], []).findings == [leak]
    # A rule without categories does not cover it either; one naming `security` does.
    broad = PathRule(id="dev", paths=["config/*"], lower_to="medium", reason="chỉ dùng cho dev")
    assert enforce([leak], [broad]).findings == [leak]
    explicit = broad.model_copy(update={"categories": ["security"]})
    assert enforce([leak], [explicit]).findings[0].severity == "medium"


def test_a_rule_names_a_place_and_goes_no_lower_than_medium() -> None:
    for wide in ("*", "*.py", "?*", "*/*", "[a-z]*", "src/*", "*/app/*", "src/main/java/*"):
        assert too_broad(wide), wide
        with pytest.raises(ValidationError):
            PathRule(id="x", paths=[wide], lower_to="medium", reason="lý do")
    for narrow in ("legacy/*", "src/billing/*", "*/generated/*.py", "deploy/kafka/values.yml"):
        assert not too_broad(narrow), narrow
    with pytest.raises(ValidationError):
        PathRule.model_validate(
            {"id": "x", "paths": ["legacy/*"], "lower_to": "low", "reason": "lý do"}
        )


def test_keep_takes_a_production_package_out_of_the_built_in_rule() -> None:
    f = finding("api/docs/router.py")
    assert enforce([f], []).findings[0].severity == "medium"
    keep = PathRule(id="docs-api", paths=["api/docs/*"], lower_to="keep", reason="module thật")
    result = enforce([f], [keep])
    assert result.findings == [f] and result.applied == []


def test_the_du_ans_own_rule_comes_first_and_a_decided_finding_is_left_alone() -> None:
    own = PathRule(
        id="legacy", paths=["legacy/*"], categories=["security"], lower_to="high", reason="sắp bỏ"
    )
    result = enforce(
        [finding("legacy/tests/a.py"), finding("legacy/a.py", status="rejected")], [own]
    )
    assert [f.severity for f in result.findings] == ["high", "critical"]
    assert result.applied[0]["rule"] == "legacy"


def test_a_stored_rule_that_no_longer_validates_is_skipped() -> None:
    good = {"id": "a", "paths": ["xy/*"], "lower_to": "medium", "reason": "lý do"}
    rules = project_rules([good, {"id": "b", "paths": [], "lower_to": "critical"}, "junk"])
    assert [r.id for r in rules] == ["a"] and project_rules(None) == []
