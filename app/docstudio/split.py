"""One long document cut into the parts its own headings name (docs/specs/35 §12.6), so each
part can be put at the function it is about. No model reads it: the headings are found by
their form, and a person says where each part goes."""

import re
from dataclasses import dataclass

MAX_PARTS = 40
HEADING_MAX = 160
MIN_INTRO = 200  # what stands before the first heading is a part of its own from this length

_MARKDOWN = re.compile(r"^(#{1,4})\s+(\S.*)$")
# "1. Tên", "2) Tên", "I. Tên", "Chương 3: Tên", "Phần 2 - Tên": the first level only.
# Roman numerals in capitals only ("i. ...", "c) ..." are the items of a list), and no indent.
_NUMBERED = re.compile(
    r"^(?:(?i:chương|phần|mục)\s+)?(?:\d{1,2}|[IVXLC]{1,6})[.):\-]\s+(\S.{0,150})$"
)


@dataclass
class Part:
    heading: str
    text: str
    line: int  # where it starts in the source, counted from 1


def _marks(lines: list[str]) -> list[tuple[int, str]]:
    """The lines that start a part: the highest markdown level used twice or more, else the
    numbered lines of the first level."""
    found: dict[int, list[tuple[int, str]]] = {}
    code: set[int] = set()  # the lines inside a fenced block: never a heading
    fence = ""
    for n, line in enumerate(lines):
        start = line.lstrip()[:3]
        if fence:
            code.add(n)
            if start == fence:
                fence = ""
        elif start in ("```", "~~~"):
            fence = start
            code.add(n)
    for n, line in enumerate(lines):
        match = None if n in code else _MARKDOWN.match(line)
        if match:
            found.setdefault(len(match.group(1)), []).append((n, match.group(2).strip(" #")))
    for level in sorted(found):
        if len(found[level]) >= 2:
            return found[level]
    numbered = []
    for n, line in enumerate(lines):
        match = None if n in code or line[:1].isspace() else _NUMBERED.match(line.rstrip())
        # A heading stands alone: a numbered sentence of a list ends with its full stop.
        if match and not line.rstrip().endswith((".", ";", ",")):
            numbered.append((n, match.group(1).strip()))
    return numbered if len(numbered) >= 2 else []


def parts(text: str) -> list[Part]:
    """Empty when the text has fewer than two headings: there is nothing to cut it by."""
    lines = text.split("\n")
    marks = _marks(lines)[:MAX_PARTS]
    if len(marks) < 2:
        return []
    out: list[Part] = []
    intro = "\n".join(lines[: marks[0][0]]).strip()
    if len(intro) >= MIN_INTRO:
        out.append(Part("Phần mở đầu", intro, 1))
    for i, (start, heading) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(lines)
        body = "\n".join(lines[start:end]).strip()
        if i == 0 and intro and len(intro) < MIN_INTRO:
            body = f"{intro}\n\n{body}"  # a title line or two stay with the first part
        out.append(Part(heading[:HEADING_MAX], body, start + 1))
    return out
