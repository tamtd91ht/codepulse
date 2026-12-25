"""The severity ladder applied to what the model declared about a finding's reach
(docs/specs/37 §2; user 2026-12-25: "AI thường tìm đúng lỗi nhưng chấm mức quá nặng").

Rubric v5 asks, for every critical / high finding, where the faulty code runs, for how long the
hole stays open, how far it reaches and what an attacker needs first (`exposure`,
app/review/schema.py). The rubric tells the model the ladder; the rules here apply it, so two
findings that declare the same reach end at the same severity whatever words the model chose,
and each rule applied is written on the finding and in the review's basis.

Like the path rules (app/review/severity_rules.py): rules only lower, the first that matches
wins, `unknown` lowers nothing, and a finding about a secret in the code is never lowered (a
token committed for dev is as leaked as any other).
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from app.review.postprocess import SEVERITY_RANK, Finding
from app.review.severity_rules import about_secret

NOTE = "Mức độ theo phạm vi ảnh hưởng «"
NARROW = ("tenant", "user")
NEEDS = ("authenticated", "privileged", "stolen_credential", "internal_access")
WORDS = {
    "authenticated": "phải đăng nhập",
    "privileged": "phải có quyền quản trị",
    "stolen_credential": "phải có token / secret đã bị lấy từ trước",
    "internal_access": "phải ở trong mạng nội bộ hoặc đọc được repo",
    "tenant": "trong một tenant",
    "user": "chỉ dữ liệu của chính người thao tác",
}


def _behind(e: dict[str, Any]) -> bool:
    """Reach limited to one tenant or user, and something needed first."""
    return e.get("scope") in NARROW and e.get("precondition") in NEEDS


def _reach(e: dict[str, Any]) -> str:
    return f"{WORDS[e['scope']]}, {WORDS[e['precondition']]}"


@dataclass(frozen=True)
class Rule:
    id: str
    when: Callable[[dict[str, Any]], bool]
    cap: str
    say: Callable[[dict[str, Any]], str]


RULES: tuple[Rule, ...] = (
    Rule(
        "dev-only",
        lambda e: e.get("environment") == "dev",
        "medium",
        lambda e: "chỉ ảnh hưởng môi trường dev",
    ),
    Rule(
        "bounded-and-narrow",
        lambda e: e.get("window") == "bounded" and _behind(e),
        "medium",
        lambda e: f"thời gian khai thác tự hết và phạm vi hẹp ({_reach(e)})",
    ),
    Rule(
        "not-production",
        lambda e: e.get("environment") == "staging",
        "high",
        lambda e: "chỉ ảnh hưởng staging, chưa tới production",
    ),
    Rule(
        "bounded-window",
        lambda e: e.get("window") == "bounded",
        "high",
        lambda e: "thời gian khai thác tự hết (token / phiên hết hạn)",
    ),
    Rule(
        "narrow-reach",
        _behind,
        "high",
        lambda e: f"phạm vi hẹp ({_reach(e)})",
    ),
)


def said(message: str) -> str:
    """A finding's message without the note appended here (what the review itself wrote)."""
    return message.split(f"\n{NOTE}")[0]


def enforce(findings: list[Finding]) -> tuple[list[Finding], list[dict[str, Any]]]:
    """Apply the ladder to the open findings; returns them with what was applied."""
    out: list[Finding] = []
    applied: list[dict[str, Any]] = []
    for f in findings:
        e = f.exposure
        rank = SEVERITY_RANK.get(f.severity, 0)
        rule = (
            next((r for r in RULES if r.when(e) and SEVERITY_RANK[r.cap] < rank), None)
            if e and f.status == "open" and not about_secret(f)
            else None
        )
        if rule is None or e is None:
            out.append(f)
            continue
        why = f" Căn cứ review nêu: {e['why']}" if e.get("why") else ""
        note = f"{NOTE}{rule.id}»: {rule.say(e)} — hạ từ {f.severity} xuống {rule.cap}.{why}"
        applied.append(
            {
                "rule": rule.id,
                "file_path": f.file_path,
                "line_start": f.line_start,
                "title": f.title,
                "from": f.severity,
                "to": rule.cap,
            }
        )
        out.append(replace(f, severity=rule.cap, message=f"{f.message}\n{note}"))
    return out, applied
