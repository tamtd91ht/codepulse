"""The severity ladder on the reach a finding declares (docs/specs/37 §2)."""

from typing import Any

import pytest

from app.review.exposure import NOTE, enforce, said
from app.review.postprocess import Finding
from app.review.schema import Exposure, LLMFinding


def finding(
    severity: str = "critical", exposure: dict[str, str] | None = None, **kw: Any
) -> Finding:
    base: dict[str, Any] = {
        "severity": severity,
        "category": "security",
        "file_path": "src/auth/Guard.java",
        "line_start": 3,
        "line_end": 4,
        "title": "Thiếu kiểm tra thu hồi token",
        "message": "Route không gọi requireNotRevoked().",
        "suggestion": "",
        "confidence": 0.9,
        "code_excerpt": "",
        "fingerprint": "fp",
        "exposure": exposure,
    }
    return Finding(**{**base, **kw})


def reach(**kw: str) -> dict[str, Any]:
    return {
        "environment": "unknown",
        "window": "unknown",
        "scope": "unknown",
        "precondition": "unknown",
        "why": "",
        **kw,
    }


@pytest.mark.parametrize(
    ("declared", "reported", "expected", "rule"),
    [
        ({"environment": "dev"}, "critical", "medium", "dev-only"),
        ({"environment": "dev"}, "high", "medium", "dev-only"),
        ({"environment": "staging"}, "critical", "high", "not-production"),
        ({"window": "bounded"}, "critical", "high", "bounded-window"),
        (
            {"scope": "tenant", "precondition": "authenticated"},
            "critical",
            "high",
            "narrow-reach",
        ),
        (
            {"window": "bounded", "scope": "tenant", "precondition": "stolen_credential"},
            "high",
            "medium",
            "bounded-and-narrow",
        ),
        (
            {"window": "bounded", "scope": "user", "precondition": "authenticated"},
            "critical",
            "medium",
            "bounded-and-narrow",
        ),
    ],
)
def test_the_ladder_lowers_by_what_was_declared(
    declared: dict[str, str], reported: str, expected: str, rule: str
) -> None:
    out, applied = enforce([finding(reported, reach(**declared, why="application-dev.yml:12"))])
    assert out[0].severity == expected
    assert applied == [
        {
            "rule": rule,
            "file_path": "src/auth/Guard.java",
            "line_start": 3,
            "title": "Thiếu kiểm tra thu hồi token",
            "from": reported,
            "to": expected,
        }
    ]
    assert f"{NOTE}{rule}»" in out[0].message and "application-dev.yml:12" in out[0].message
    assert said(out[0].message) == "Route không gọi requireNotRevoked()."


@pytest.mark.parametrize(
    "declared",
    [
        {},  # nothing known lowers nothing
        {"environment": "production", "window": "unbounded", "scope": "cross_tenant"},
        {"environment": "production", "window": "unbounded", "precondition": "none"},
        # Narrow reach needs both the scope and something needed first.
        {"scope": "tenant"},
        {"scope": "tenant", "precondition": "none"},
        {"scope": "cross_tenant", "precondition": "authenticated"},
    ],
)
def test_a_critical_stays_when_nothing_limits_it(declared: dict[str, str]) -> None:
    out, applied = enforce([finding("critical", reach(**declared))])
    assert out[0].severity == "critical" and applied == []


def test_rules_only_lower_and_leave_what_is_not_open() -> None:
    medium = finding("medium", reach(window="bounded"))
    low = finding("low", reach(environment="dev"))
    refuted = finding("critical", reach(environment="dev"), status="rejected")
    undeclared = finding("critical", None)
    out, applied = enforce([medium, low, refuted, undeclared])
    assert [f.severity for f in out] == ["medium", "low", "critical", "critical"]
    assert applied == []


def test_a_secret_in_the_code_is_never_lowered_by_its_reach() -> None:
    leaked = finding(
        "critical",
        reach(environment="dev"),
        title="Hard-coded JWT secret",
        message="Secret mặc định nằm trong code.",
    )
    out, applied = enforce([leaked])
    assert out[0].severity == "critical" and applied == []
    # The review saying so is enough, whatever words it used.
    said_so = finding("critical", reach(environment="dev") | {"secret_in_code": True})
    assert enforce([said_so])[0][0].severity == "critical"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hard-coded JWT secret trong AuthConfig", True),
        ("Mật khẩu DB ghi cứng trong code", True),
        ("Secret dev có giá trị mặc định", True),
        ("API key đã commit lên repo", True),
        ("Giá trị ***REDACTED*** là token thật", True),
        ("Mật khẩu DB trong application.yml được ghi cứng", True),
        ("Hard coded password in LoginService", True),
        ("Encryption key hard-coded", True),
        ("Khóa mã hóa AES ghi cứng", True),
        ("Lộ AWS secret trong file .env", True),
        ("DB password in config file", True),
        ("Khóa ký JWT mặc định", True),
        # A finding that merely concerns tokens is not a secret written in the code.
        ("Thiếu kiểm tra thu hồi token: route không gọi requireNotRevoked()", False),
        ("Access token bị đánh cắp vẫn dùng được tới khi hết hạn", False),
        ("Không giới hạn số lần thử mật khẩu", False),
    ],
)
def test_a_secret_in_the_code_is_told_from_a_finding_about_tokens(
    text: str, expected: bool
) -> None:
    from app.review.due import secret_in_code

    assert secret_in_code("security", text) is expected
    assert secret_in_code("bug", text) is False


def test_a_note_codepulse_appended_is_not_the_reviews_word_about_a_secret() -> None:
    from app.review.severity_rules import about_secret

    lowered, _ = enforce(
        [
            finding(
                "high",
                reach(
                    window="bounded",
                    scope="tenant",
                    precondition="stolen_credential",
                    why="JWT TTL mặc định 15 phút, token tự hết",
                ),
            )
        ]
    )
    assert lowered[0].severity == "medium" and "mặc định" in lowered[0].message
    assert not about_secret(lowered[0])


def test_what_the_model_declares_is_read_leniently() -> None:
    parsed = Exposure.model_validate(
        {"environment": "DEV", "window": "forever", "scope": None, "why": "x " * 400}
    )
    assert parsed.environment == "dev" and parsed.window == "unknown" and parsed.scope == "unknown"
    assert len(parsed.why) <= 300
    assert Exposure().stated() is None
    assert (parsed.stated() or {})["environment"] == "dev"
    assert Exposure(secret_in_code=True).stated() == {
        "environment": "unknown",
        "window": "unknown",
        "scope": "unknown",
        "precondition": "unknown",
        "secret_in_code": True,
        "why": "",
    }
    raw = {
        "severity": "high",
        "category": "bug",
        "file_path": "a.py",
        "line_start": 1,
        "line_end": 1,
        "title": "t",
        "message": "m",
        "confidence": 0.8,
    }
    assert LLMFinding.model_validate({**raw, "exposure": "dev only"}).exposure is None
    assert LLMFinding.model_validate(raw).exposure is None
