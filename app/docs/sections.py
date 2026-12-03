"""The sections of a Markdown document (docs/specs/29 §20): its outline, one section by its
heading, and one section rewritten. An agent reads and changes a document a section at a time: a
whole runbook does not fit its context, and a write that names its section cannot drop the rest.

A section is a heading line (`#` … `######`, not inside a code fence) and everything up to the
next heading of the same or a higher level; its sub-sections are part of it.
"""

import re
from dataclasses import dataclass

from app.assistant.knowledge import fold

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
# A code fence opens with three or more ` or ~ (at most three spaces before them).
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ARROW = chr(0x203A)  # the angle mark the web puts between the parts of a section's path


@dataclass(frozen=True)
class Section:
    level: int
    title: str
    path: str  # "Mục > Mục con", as the search hits name it
    start: int  # index of its heading line
    end: int  # index after its last line (its sub-sections included)
    chars: int


class SectionError(ValueError):
    """`code`: not_found | ambiguous | invalid; `choices`: the paths that could be meant."""

    def __init__(self, code: str, message: str, choices: list[str]) -> None:
        super().__init__(message)
        self.code = code
        self.choices = choices


def _lines(body: str) -> list[str]:
    return body.replace("\r\n", "\n").split("\n")


def _headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(line, level, title) of every heading outside a code fence. A fence closes on a line of
    the same mark, at least as long, with nothing after it (CommonMark): a ``` example inside a
    ```` block, or a line that merely starts with an inline ```code```, does not switch it."""
    heads: list[tuple[int, int, str]] = []
    fence: str | None = None
    for i, line in enumerate(lines):
        m = FENCE.match(line)
        if fence is not None:
            closes = m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence)
            if m and closes and not m.group(2).strip():
                fence = None
            continue
        # Backticks in the info string: an inline code span at the start of a line, no fence.
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence = m.group(1)
            continue
        h = HEADING.match(line)
        if h:
            heads.append((i, len(h.group(1)), h.group(2).strip()))
    return heads


def outline(body: str) -> list[Section]:
    lines = _lines(body)
    heads = _headings(lines)
    out: list[Section] = []
    trail: list[tuple[int, str]] = []
    for n, (at, level, title) in enumerate(heads):
        end = next((a for a, lv, _ in heads[n + 1 :] if lv <= level), len(lines))
        while trail and trail[-1][0] >= level:
            trail.pop()
        trail.append((level, title))
        out.append(
            Section(
                level=level,
                title=title,
                path=" > ".join(t for _, t in trail),
                start=at,
                end=end,
                chars=len("\n".join(lines[at:end])),
            )
        )
    return out


def _key(text: str) -> str:
    return " ".join(fold(text.replace(ARROW, ">")).split())


def find(body: str, name: str) -> Section:
    """The section called `name`: its heading as written or without accents, or its path
    ("Triển khai > Rollback", the last parts are enough) when a heading is used twice."""
    if not name.strip():
        raise SectionError("not_found", "tên mục trống", [])
    sections = outline(body)
    # The whole name as one heading first: a title may itself hold ">" ("Client -> Server").
    whole = _key(name)
    hits = [s for s in sections if _key(s.title) == whole or _key(s.path) == whole]
    if not hits:
        wanted = [_key(p) for p in name.replace(ARROW, ">").split(">") if p.strip()]
        for s in sections:
            parts = [_key(p) for p in s.path.split(" > ")]
            if wanted and parts[-len(wanted) :] == wanted:
                hits.append(s)
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise SectionError(
            "not_found", f"tài liệu không có mục “{name.strip()}”", [s.path for s in sections]
        )
    raise SectionError(
        "ambiguous",
        f"có {len(hits)} mục tên “{name.strip()}”: ghi cả mục cha (Mục cha > Mục con); hai mục "
        "cùng tên cùng mục cha thì sửa bằng body (cả tài liệu)",
        [s.path for s in hits],
    )


def text_of(body: str, section: Section) -> str:
    return "\n".join(_lines(body)[section.start : section.end]).strip("\n")


def subsections(body: str, section: Section) -> list[Section]:
    """The sections inside `section`."""
    return [s for s in outline(body) if section.start < s.start < section.end]


def _content(section: Section, content: str, what: str) -> list[str]:
    """What is put under a section's heading: `content` without a copy of that heading
    (whatever level it was written at). A heading in it of the section's level or higher would
    end the section and re-nest what follows: refused."""
    lines = _lines(content.strip("\n"))
    if lines:
        m = HEADING.match(lines[0])
        if m and _key(m.group(2)) == _key(section.title):
            lines = lines[1:]
    while lines and not lines[0].strip():
        lines = lines[1:]
    if not any(line.strip() for line in lines):
        raise SectionError("invalid", f"{what} không có nội dung ngoài heading của mục", [])
    high = [t for _, lv, t in _headings(lines) if lv <= section.level]
    if high:
        raise SectionError(
            "invalid",
            f"{what} có heading “{high[0]}” ngang hoặc cao hơn mục “{section.title}” (cấp "
            f"{section.level}): trong một mục chỉ dùng heading cấp {section.level + 1} trở xuống; "
            "thêm mục ngang cấp thì append vào mục cha hoặc cuối tài liệu",
            [],
        )
    return lines


def replace(body: str, name: str, content: str) -> str:
    """The document with the content of section `name` (its sub-sections included) replaced;
    its heading stays."""
    lines = _lines(body)
    s = find(body, name)
    new = _content(s, content, "content")
    tail = lines[s.end :]
    # The blank line under the heading as the document had it (none stays none): the same
    # content sent back is the same document, not a new version.
    inside = lines[s.start + 1 : s.end]
    gap = [""] if not any(x.strip() for x in inside) or not inside[0].strip() else []
    return "\n".join(
        [*lines[: s.start], lines[s.start], *gap, *new, *([""] if tail else []), *tail]
    )


def append(body: str, name: str | None, content: str) -> str:
    """The document with `content` added at the end of section `name` (after its sub-sections),
    or at the end of the document."""
    lines = _lines(body)
    if name is None:
        return body.rstrip("\n") + "\n\n" + content.strip("\n") + "\n"
    s = find(body, name)
    new = _content(s, content, "content")
    head = lines[: s.end]
    while head and not head[-1].strip():
        head.pop()
    tail = lines[s.end :]
    return "\n".join([*head, "", *new, *([""] if tail else []), *tail])
