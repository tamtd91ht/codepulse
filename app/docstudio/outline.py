"""A document cut into the rules its own structure names (docs/specs/38 §6): headings, the rows of
a table that carry a code, lines such as "R1: ..." or "AC-2 ...". No model reads it and no word is
changed: every part is the lines it stands on, so nothing of the text is left out."""

import re
import unicodedata
from dataclasses import dataclass, field
from itertools import pairwise

from app.docstudio import kb, split

HEADING = re.compile(r"^(#{1,6})\s+(\S.*)$")
# A code at the start of a line: only the prefixes requirements use ("Bước 1:", "HTTP 200:" and
# "Hình 2:" are not rules). In the first column of a table any code in capitals counts.
NUMBERS = r"[-_. ]?\d{1,4}(?:\.\d{1,4})*[a-z]?"
CODE_AT = re.compile(
    rf"^\s{{0,40}}(?:[-*+]\s{{1,8}})?[*_]{{0,2}}((?:R|BR|AC|FR|NFR|QT|UC|US|REQ|RULE|VR|YC){NUMBERS})"
    r"(?![A-Za-z0-9])[*_]{0,2}"
)
CELL_CODE = re.compile(rf"^[A-Z]{{1,6}}{NUMBERS}$")
MARKS = ":.)]-\u2013\u2014"  # between a code and its text
NUMBER = re.compile(
    r"^(?:(?i:chương|phần|mục)\s+(?:\d{1,2}(?:\.\d{1,2})*|[IVXLC]{1,6})[.):]?"
    r"|\d{1,2}(?:\.\d{1,2})+[.):]?|(?:\d{1,2}|[IVXLC]{1,6})[.):])\s+"
)
TITLE_FROM = 90  # a rule without a name is called by the beginning of its text

# Headings every document has: they say what kind of text follows, not which function it is about.
GENERIC = (
    "quy tac", "business rule", "acceptance", "tieu chi", "yeu cau", "mo ta", "tong quan",
    "gioi thieu", "muc dich", "muc tieu", "pham vi", "luong", "ngoai le", "du lieu", "giao dien",
    "phu luc", "ghi chu", "thuat ngu", "tac nhan", "dieu kien", "boi canh", "overview", "scope",
    "functional", "non functional", "use case", "user story", "chi tiet", "danh sach", "noi dung",
)  # fmt: skip
# About the document itself: proposed, not picked.
ASIDE = (
    "muc luc", "lich su", "phe duyet", "ky duyet", "tai lieu tham khao", "table of contents",
    "revision history", "change log", "version history", "phien ban tai lieu",
)  # fmt: skip


@dataclass
class Part:
    title: str
    text: str
    first: int  # the lines of the source it stands on, counted from 1, both included
    last: int
    code: str | None = None
    functions: list[str] = field(default_factory=list)  # the headings above that name something
    under: str = ""  # the heading it stands under
    aside: bool = False
    row: bool = False  # a row of a table


def fold(text: str) -> str:
    """Lower case, no marks, one space between words."""
    plain = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    ascii_text = plain.encode("ascii", "ignore").decode().lower()
    return " ".join(re.findall(r"[a-z0-9]+", ascii_text))


DOC_WORD = re.compile(
    r"(?i)^(?:brd|srs|prd|frd|tài liệu(?: đặc tả| yêu cầu)?)(?:[\s:_\u2013\u2014-]+)(?=\S)"
)


def heading(line: str) -> tuple[int, str] | None:
    m = HEADING.match(line.rstrip())
    if m is None:
        return None
    text = m.group(2)
    bare = text.rstrip("#")
    return len(m.group(1)), bare.rstrip() if bare != text and bare[-1:].isspace() else text


def coded(line: str) -> tuple[str, str] | None:
    """(code, what it says) of a line that begins with the code of a rule. "R1-R5 ..." speaks of
    several and is none."""
    m = CODE_AT.match(line)
    if m is None:
        return None
    rest = line[m.end() :].strip()
    after = line[m.end() : m.end() + 1]
    if not after or not (after.isspace() or after in MARKS):
        return None
    if after in ".-" and not line[m.end() + 1 : m.end() + 2].isspace():
        return None
    said = rest.lstrip(MARKS + " \t").removeprefix("**").strip()
    return (m.group(1), said) if said else None


def _ruler(line: str) -> bool:
    return "-" in line and set(line.strip()) <= set("|:- \t")


def named(title: str) -> str:
    """The heading without its number, its marks and the word for the kind of document."""
    said = DOC_WORD.sub("", re.sub(r"[*_`]", "", NUMBER.sub("", title.strip())).strip(" .:-"))
    return said or title.strip()


def _starts(heading: str, words: tuple[str, ...]) -> bool:
    said = fold(named(heading))
    return any(said == w or said.startswith(w + " ") for w in words)


def cells(line: str) -> list[str]:
    raw = re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))
    return [c.strip().replace("\\|", "|") for c in raw]


def _fenced(lines: list[str]) -> set[int]:
    out: set[int] = set()
    fence = ""
    for n, line in enumerate(lines):
        start = line.lstrip()[:3]
        if fence:
            out.add(n)
            fence = "" if start == fence else fence
        elif start in ("```", "~~~"):
            fence = start
            out.add(n)
    return out


def short(text: str) -> str:
    said = " ".join(re.sub(r"[*_`]", "", text).split())
    if len(said) <= TITLE_FROM:
        return said.rstrip(" .;:")
    return said[:TITLE_FROM].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"


def _row(header: list[str], line: str) -> tuple[str | None, str, str] | None:
    """(code, title, body) of a table row: its words as they stand, each under the name of its
    column. Without a code first (a merged cell) its code is None. None when it is empty."""
    values = cells(line)
    code = re.sub(r"[*_`]", "", values[0]).strip() if values else ""
    rest = [
        (header[n] if n < len(header) else "", v) for n, v in enumerate(values) if n and v.strip()
    ]
    if not CELL_CODE.match(code):
        said = [(header[n] if n < len(header) else "", v) for n, v in enumerate(values) if v]
        body = "\n".join(f"{name}: {v}" if name else v for name, v in said)
        return (None, short(said[0][1]), body) if said else None
    if not rest:
        return code, code, code
    if len(rest) == 1:
        return code, short(rest[0][1]), rest[0][1]
    body = "\n".join(f"{name}: {v}" if name else v for name, v in rest)
    return code, short(rest[0][1]), body


def read(text: str) -> list[Part]:
    """In the order of the document. A text without any structure is one part, all of it."""
    lines = text.split("\n")
    skip = _fenced(lines)
    marks: dict[int, tuple[int, str]] = {}
    for n, line in enumerate(lines):
        if n not in skip and (found := heading(line)):
            marks[n] = found
    if not marks:
        marks = {n: (1, said) for n, said in split._marks(lines)}
    out: list[Part] = []
    path: list[tuple[int, str]] = []
    edges = sorted({0, *marks, len(lines)})
    for start, end in pairwise(edges):
        if start in marks:
            level, said = marks[start]
            path = [p for p in path if p[0] < level] + [(level, said)]
        parts = _section(lines, start, end, path, start in marks, skip)
        # A heading that says it all: nothing under it, and no heading of its own below.
        if not parts and start in marks and marks.get(end, (0, ""))[0] <= marks[start][0]:
            own = marks[start][1]
            if re.search(r"\w", named(own)) and not _starts(own, GENERIC):
                names = [named(h) for _, h in path[:-1] if not _starts(h, GENERIC + ASIDE)]
                aside = any(_starts(h, ASIDE) for _, h in path)
                body = named(own)
                parts = [Part(body, body, start + 1, start + 1, None, names, own, aside)]
        out += parts
    return out


def _section(
    lines: list[str],
    start: int,
    end: int,
    path: list[tuple[int, str]],
    headed: bool,
    skip: set[int],
) -> list[Part]:
    own = path[-1][1] if path else ""
    above = [named(h) for _, h in path if not _starts(h, GENERIC) and not _starts(h, ASIDE)]
    aside = any(_starts(h, ASIDE) for _, h in path)
    parts: list[Part] = []
    loose: list[tuple[int, int]] = []  # what no rule took, as runs of lines

    def add(first: int, last: int, code: str | None, title: str, body: str, row: bool) -> None:
        parts.append(Part(title, body, first + 1, last + 1, code, above, own, aside, row))

    n = start + (1 if headed else 0)
    while n < end:
        line = lines[n]
        if n in skip:
            loose.append((n, n))
            n += 1
            continue
        if line.lstrip().startswith("|") and n + 1 < end and _ruler(lines[n + 1]):
            stop = n + 2
            while stop < end and lines[stop].lstrip().startswith("|"):
                stop += 1
            header = cells(line)
            found = [(k, _row(header, lines[k])) for k in range(n + 2, stop)]
            if any(r and r[0] for _, r in found):
                for k, r in found:
                    if r:
                        add(k, k, *r, True)
            else:
                loose.append((n, stop - 1))
            n = stop
            continue
        if rule := coded(line):
            stop = n + 1
            while stop < end and not (
                stop not in skip
                and (
                    coded(lines[stop])
                    or (
                        lines[stop].lstrip().startswith("|")
                        and stop + 1 < end
                        and _ruler(lines[stop + 1])
                    )
                )
            ):
                stop += 1
            last = stop - 1
            while last > n and not lines[last].strip():
                last -= 1
            code, said = rule
            body = "\n".join([said, *lines[n + 1 : last + 1]]).strip()
            add(n, last, code, short(said), body, False)
            n = stop
            continue
        loose.append((n, n))
        n += 1
    left = _joined(lines, loose)
    names = [h for h in above if h != named(own)]
    for k, (first, last) in enumerate(left):
        body = "\n".join(lines[first : last + 1]).strip("\n")
        title = named(own) if own else short(body.strip().split("\n")[0])
        if k:
            title = f"{title} ({k + 1})"
        parts.append(Part(title, body, first + 1, last + 1, None, names, own, aside))
    return sorted(parts, key=lambda p: p.first)


def _joined(lines: list[str], loose: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Runs that touch become one; a run without a single word is no part."""
    runs: list[tuple[int, int]] = []
    for first, last in loose:
        if runs and runs[-1][1] + 1 == first:
            runs[-1] = (runs[-1][0], last)
        else:
            runs.append((first, last))
    out = []
    for first, last in runs:
        while first < last and not lines[first].strip():
            first += 1
        while last > first and not lines[last].strip():
            last -= 1
        if re.search(r"\w", "\n".join(lines[first : last + 1])):
            out.append((first, last))
    return out


# -- does it belong where it was put ---------------------------------------------------------------

EMPTY_WORDS = {
    "quan", "ly", "chuc", "nang", "module", "he", "thong", "luong", "man", "hinh", "trang", "tinh",
    "va", "cho", "theo", "cua", "brd", "srs", "admin",
}  # fmt: skip
FIT_MIN = 400  # a short note says too little to judge
OFTEN = 3


def _phrase(name: str) -> str:
    words = fold(name).split()
    said = [w for w in words if w not in EMPTY_WORDS]
    return " ".join(said if len(said) > 1 else words)


def misplaced(
    name: str, text: str, place: list[str], others: list[str]
) -> tuple[str, str | None] | None:
    """(what the text is about, the place among `others` it names) when nothing in it speaks of
    where it was put (`place`: the names of the module and the function). None when it fits, or
    when there is too little to tell."""
    if len(text) < FIT_MIN or not place:
        return None
    lines = text.split("\n")
    heads = [found[1] for line in lines if (found := heading(line))]
    top = f" {fold(name)} | {' | '.join(fold(h) for h in heads)} "
    whole = f" {fold(text)} "

    def about(node: str) -> int:
        phrase = _phrase(node)
        if not phrase:
            return 0
        inside = whole.count(f" {phrase} ")
        return inside + (100 if f" {phrase} " in top else 0)

    if any(about(p) >= OFTEN for p in place):
        return None
    ranked = sorted(((about(o), o) for o in others if o not in place), reverse=True)
    best = ranked[0][1] if ranked and ranked[0][0] >= OFTEN else None
    topic = next((named(h) for h in heads if not _starts(h, GENERIC + ASIDE)), name)
    return topic[: kb.TITLE_MAX], best
