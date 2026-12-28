"""The acceptance report, "Biên bản nghiệm thu" (docs/specs/35 §12.8): what is accepted, what it
rests on and how its test cases last ran, written from what the system holds. No model writes
it; the conclusion and the signatures are a person's."""

from dataclasses import dataclass, field
from typing import Any

from app.docstudio import kb, templates

BLANK = "<...>"
CONCLUSION = "<Đồng ý nghiệm thu / Nghiệm thu có điều kiện / Không nghiệm thu>"


@dataclass
class Tally:
    """The cases of one function, by how each last ran."""

    cases: int = 0
    passed: int = 0
    failed: int = 0
    other: int = 0  # blocked, retest, skipped
    untested: int = 0  # in Testcase, never run

    def add(self, status: str | None) -> None:
        self.cases += 1
        if status == "passed":
            self.passed += 1
        elif status == "failed":
            self.failed += 1
        elif status in (None, "untested"):
            self.untested += 1
        else:
            self.other += 1


@dataclass
class Basis:
    """What the report rests on: the approved documents of the same scope."""

    docs: list[tuple[str, int, str]] = field(default_factory=list)  # (kind label, id, title)


def _cell(text: str) -> str:
    flat = " ".join(str(text).split())
    return flat.replace("\\", "\\\\").replace("|", "\\|")


def functions_of(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [i for i in items if i["kind"] == "function" and kb.in_tree(i)]


def body(
    *,
    project: str,
    title: str,
    items: list[dict[str, Any]],
    version: int | None,
    basis: Basis,
    tallies: dict[str, Tally],
    today: str,
    template: str = templates.ACCEPTANCE,
) -> tuple[str, list[str]]:
    """`template`: the dự án's (38 §10), with a place for each part. `items`: the knowledge in
    scope. `tallies`: function key -> how its cases last ran; a function without one has no case
    in Testcase yet."""
    keys = kb.by_key(items)
    functions = functions_of(items)
    warnings: list[str] = []
    out = ["| Hạng mục | Nội dung |", "|---|---|"]
    out.append(f"| Dự án | {_cell(project)} |")
    out.append(f"| Ngày lập | {today} |")
    out.append(f"| Kho nghiệp vụ | {f'v{version}' if version else '—'} |")
    based = "; ".join(f"{label} #{doc_id} {name}" for label, doc_id, name in basis.docs)
    out.append(f"| Căn cứ | {_cell(based) if based else BLANK} |")
    if not basis.docs:
        warnings.append("Chưa có BRD / SRS / test case nào được duyệt cho phạm vi này.")
    parts = {"tieu_de": title, "du_an": project, "ngay": today, "thong_tin_chung": "\n".join(out)}
    out = ["| STT | Module | Chức năng | Số quy tắc |", "|---|---|---|---|"]
    rules: dict[str, int] = {}
    for item in items:
        if item["kind"] == "rule" and item.get("parent"):
            rules[item["parent"]] = rules.get(item["parent"], 0) + 1
    for n, f in enumerate(functions, start=1):
        module = keys.get(f.get("parent") or "", {}).get("title", "")
        out.append(f"| {n} | {_cell(module)} | {_cell(f['title'])} | {rules.get(f['key'], 0)} |")
    if not functions:
        out.append(f"| 1 | {BLANK} | {BLANK} | |")
    parts["pham_vi"] = "\n".join(out)
    out = [
        "| Chức năng | Số test case | Pass | Fail | Khác | Chưa chạy |",
        "|---|---|---|---|---|---|",
    ]
    total = Tally()
    for f in functions:
        t = tallies.get(f["key"])
        if t is None:
            out.append(f"| {_cell(f['title'])} | | | | | |")
            continue
        out.append(
            f"| {_cell(f['title'])} | {t.cases} | {t.passed} | {t.failed} | {t.other} "
            f"| {t.untested} |"
        )
        for name in ("cases", "passed", "failed", "other", "untested"):
            setattr(total, name, getattr(total, name) + getattr(t, name))
    out.append(
        f"| **Tổng** | {total.cases} | {total.passed} | {total.failed} | {total.other} "
        f"| {total.untested} |"
    )
    out += [
        "",
        "Số test case / Pass / Fail lấy từ lần chạy gần nhất của các test case đã đồng bộ sang "
        "Testcase; "
        "chức năng chưa đồng bộ để trống.",
    ]
    missing = [f["title"] for f in functions if f["key"] not in tallies]
    if missing:
        warnings.append(
            f"{len(missing)} chức năng chưa có test case nào trong Testcase: "
            + "; ".join(missing[:5])
        )
    if total.failed or total.untested:
        warnings.append(
            f"Còn {total.failed} test case Fail và {total.untested} test case chưa chạy."
        )
    parts["ket_qua_kiem_thu"] = "\n".join(out)
    return templates.filled(template, parts).rstrip() + "\n", warnings


def rests_on(scope: list[str], places: list[str], *, imported: bool) -> bool:
    """Whether a report about `scope` rests on a document made for, or hung at, `places`.
    A generated one is about everything inside its places, so it counts above and below. An
    uploaded one is about the places it hangs at only (docs/specs/38 §12): hung at a module it
    is no basis for a report about one function of the module, and without a place for none
    but the report about everything."""
    if not scope:
        return True
    if imported:
        return any(b == a or b.startswith(f"{a}/") for a in scope for b in places)
    return not places or any(
        a == b or a.startswith(f"{b}/") or b.startswith(f"{a}/") for a in scope for b in places
    )
