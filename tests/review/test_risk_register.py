"""The register of accepted risks (docs/specs/36 §4, 11.8)."""

from datetime import date
from types import SimpleNamespace
from typing import Any

from app.review.postprocess import Finding
from app.review.risk_register import apply, covers


def finding(path: str, **kw: Any) -> Finding:
    base: dict[str, Any] = {
        "severity": "high",
        "category": "security",
        "file_path": path,
        "line_start": 3,
        "line_end": 4,
        "title": "Kafka không bật TLS",
        "message": "Kết nối plaintext.",
        "suggestion": "",
        "confidence": 0.9,
        "code_excerpt": "",
        "fingerprint": path,
    }
    return Finding(**{**base, **kw})


def risk(**kw: Any) -> Any:
    base = {
        "id": 7,
        "paths": ["deploy/kafka/*"],
        "category": "security",
        "keyword": "TLS",
        "reason": "Kafka chỉ chạy trong mạng nội bộ (ADR-12).",
        "review_at": date(2027, 3, 24),
        "max_severity": None,
        "lower_to": None,
    }
    return SimpleNamespace(**{**base, **kw})


def test_a_finding_the_register_covers_is_a_note_and_says_which_entry() -> None:
    covered, other = finding("deploy/kafka/values.yml"), finding("src/Order.java")
    out, applied = apply([covered, other], [risk()])
    assert [f.severity for f in out] == ["info", "high"] and out[1] is other
    assert "sổ rủi ro #7" in out[0].message and "mức review báo: high" in out[0].message
    assert applied == [
        {
            "risk": 7,
            "file_path": "deploy/kafka/values.yml",
            "line_start": 3,
            "title": "Kafka không bật TLS",
            "from": "high",
            "to": "info",
        }
    ]


def test_category_and_keyword_narrow_an_entry() -> None:
    f = finding("deploy/kafka/values.yml")
    assert covers(risk(), f)
    assert not covers(risk(category="bug"), f)
    assert not covers(risk(keyword="mật khẩu"), f)
    assert covers(risk(category=None, keyword=None), f)
    decided = finding("deploy/kafka/values.yml", status="rejected")
    assert apply([decided], [risk()]) == ([decided], [])
    # Settled by a dispute or a close in this MR: that decision stands (service._store).
    assert apply([f], [risk()], frozenset({f.fingerprint})) == ([f], [])


def test_an_entry_never_covers_a_secret_nor_more_than_was_accepted() -> None:
    wide = risk(keyword=None)
    leak = finding("deploy/kafka/values.yml", title="Hardcode token", message="Token thật.")
    assert not covers(wide, leak)
    assert not covers(risk(max_severity="medium"), finding("deploy/kafka/values.yml"))
    worse = finding("deploy/kafka/values.yml", severity="critical")
    assert not covers(risk(max_severity="high"), worse)
    # From a close request accepted at medium: stored at medium, still scored there.
    out, applied = apply([finding("deploy/kafka/values.yml")], [risk(lower_to="medium")])
    assert out[0].severity == "medium" and "tính ở mức medium" in out[0].message
    assert applied[0]["to"] == "medium"
    assert not covers(risk(lower_to="medium"), finding("deploy/kafka/values.yml", severity="low"))


def test_the_keyword_is_looked_for_in_what_the_review_said_not_in_a_rules_note() -> None:
    noted = finding(
        "deploy/kafka/values.yml", message="Kết nối plaintext.\nQuy tắc mức độ «x»: TLS"
    )
    assert covers(risk(), noted)  # the title says TLS
    assert not covers(risk(keyword="quy tắc"), noted)
