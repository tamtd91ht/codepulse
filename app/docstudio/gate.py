"""What keeps a document from being approved (docs/specs/38 §5), and the state of each test case
under review. Pure: no database here."""

import hashlib
import json
import re
from typing import Any

from app.docstudio import kb

Item = dict[str, Any]
Case = dict[str, Any]

# Left by the model, or by a person, where something is still to be answered.
OPEN = re.compile(r"<\s*cần bổ sung\s*:?\s*([^<>]*)>", re.IGNORECASE)
VERDICTS = ("pass", "fix", "drop")


def _texts(case: Case) -> list[str]:
    out = [str(case.get(f) or "") for f in ("title", "preconditions", "test_data")]
    for step in case.get("steps") or []:
        out += [str(step.get("action") or ""), str(step.get("expected") or "")]
    return out


def questions(body: str | None, cases: list[Case]) -> int:
    return sum(len(OPEN.findall(t)) for t in [body or "", *(t for c in cases for t in _texts(c))])


def asked(text: str) -> list[str]:
    """What is still to be answered in a text, in its order."""
    return [" ".join(q.split()) for q in OPEN.findall(text)]


def open_questions(body: str | None, cases: list[Case]) -> list[tuple[int | None, str]]:
    """(case or None for the text, question), each once."""
    found: list[tuple[int | None, str]] = [(None, q) for q in asked(body or "")]
    found += [(int(c["id"]), q) for c in cases for t in _texts(c) for q in asked(t)]
    return list(dict.fromkeys(found))


def answered(text: str, question: str, answer: str) -> str:
    """The text with that question replaced by its answer, wherever it is asked."""
    return OPEN.sub(
        lambda m: answer if " ".join(m.group(1).split()) == question else m.group(0), text
    )


def answered_case(case: Case, question: str, answer: str) -> Case:
    out = dict(case)
    for field in ("title", "preconditions", "test_data"):
        out[field] = answered(str(case.get(field) or ""), question, answer)
    out["steps"] = [
        {k: answered(str(v or ""), question, answer) for k, v in s.items()}
        for s in case.get("steps") or []
    ]
    return out


def incomplete(case: Case) -> bool:
    """Without a step, or with one that does not say what is expected."""
    steps = case.get("steps") or []
    return not steps or any(not str(s.get("expected") or "").strip() for s in steps)


def digest(case: Case) -> str:
    """The words of a case. Not what it is linked to: a moved rule changes no word."""
    said = {k: v for k, v in case.items() if k not in ("id", "refs")}
    text = json.dumps(said, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def origin(cases: list[Case]) -> dict[str, str]:
    """As the model wrote them, to tell later which a person changed."""
    return {str(c["id"]): digest(c) for c in cases}


def rules_in(items: list[Item], scope: list[str]) -> list[Item]:
    inside = kb.descendants(items, scope) if scope else kb.ordered(items)
    return [i for i in inside if i["kind"] == "rule"]


def uncovered(items: list[Item], scope: list[str], cases: list[Case]) -> list[Item]:
    tested = {r for c in cases for r in c.get("refs") or []}
    return [i for i in rules_in(items, scope) if i["key"] not in tested]


def places_with_rules(items: list[Item]) -> set[str]:
    """The modules and functions that have rules of their own: a case names the rule it tests."""
    out = set()
    for item in items:
        if item["kind"] == "rule":
            parts = item["key"].split("/")
            out |= {"/".join(parts[:n]) for n in range(1, len(parts))}
    return out


def case_state(case: Case, review: dict[str, Any], first: dict[str, str] | None) -> dict[str, Any]:
    """`review`: what is kept for this case ({verdict, digest, by, at, notes}); `first`: origin()
    of the set, None for one written before it was kept or not by a model."""
    now = digest(case)
    verdict = review.get("verdict")
    was = (first or {}).get(str(case["id"]))
    return {
        "digest": now,
        "added": first is not None and was is None,
        "edited": was is not None and was != now,
        "verdict": verdict,
        # Changed since it was judged: to be looked at again.
        "again": verdict is not None and review.get("digest") != now,
        "notes": review.get("notes") or [],
    }


def unsettled(state: dict[str, Any]) -> bool:
    asked = state["verdict"] in ("fix", "drop") and not state["again"]
    return asked or any(not n.get("done") for n in state["notes"])


def _codes(cases: list[Case]) -> str:
    said = ", ".join(f"TC-{c['id']}" for c in cases[:8])
    return said + (f" và {len(cases) - 8} test case khác" if len(cases) > 8 else "")


def blockers(
    kind: str,
    *,
    stale: bool,
    body: str | None,
    cases: list[Case],
    states: dict[int, dict[str, Any]],
    items: list[Item],
    scope: list[str],
) -> list[dict[str, str]]:
    """Why it should not be approved yet, each in words for the approver."""
    out = []
    if stale:
        out.append(("stale", "nghiệp vụ tài liệu dựa vào đã đổi (cần sinh lại)"))
    open_ = questions(body, cases)
    if open_:
        out.append(("questions", f"còn {open_} chỗ “cần bổ sung” chưa trả lời"))
    if kind == "testcases":
        thin = [c for c in cases if incomplete(c)]
        if thin:
            out.append(
                ("incomplete", f"test case thiếu bước hoặc kết quả mong đợi: {_codes(thin)}")
            )
        left = uncovered(items, scope, cases)
        if left:
            names = ", ".join(str(i.get("code") or i["title"]) for i in left[:8])
            more = f" và {len(left) - 8} quy tắc khác" if len(left) > 8 else ""
            out.append(("uncovered", f"quy tắc chưa có ca: {names}{more}"))
        asked = [c for c in cases if unsettled(states[c["id"]])]
        if asked:
            out.append(("review", f"test case chưa xử lý xong nhận xét: {_codes(asked)}"))
    return [{"code": c, "text": t} for c, t in out]
