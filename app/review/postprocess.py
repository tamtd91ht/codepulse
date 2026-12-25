"""Post-processing of LLM findings (docs/specs/06 "Hậu xử lý")."""

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

from app.review.due import secret_in_code
from app.review.prepare import DiffFile, redact
from app.review.schema import LLMFinding

MAX_EXCERPT_LINES = 40  # docs/specs/AGENTS.md: store at most 40 lines of the diff hunk
SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
WHITESPACE = re.compile(r"\s+")
PRE_EXISTING = "[có từ trước]"


@dataclass
class Finding:
    severity: str
    category: str
    file_path: str
    line_start: int
    line_end: int
    title: str
    message: str
    suggestion: str
    confidence: float
    code_excerpt: str
    fingerprint: str
    rule_id: str | None = None
    # docs/specs/19 §4.3: what the independent verification said (app/review/verify.py).
    verified: str = "skipped"  # confirmed|downgraded|rejected|unverified|skipped
    verification: dict[str, Any] | None = None
    status: str = "open"  # open; rejected when the verification refuted it
    # docs/specs/22 §4: the model's component per criteria set (set id -> key), unchecked here.
    criteria: dict[str, str] | None = None
    # docs/specs/37 §2: where and how far the harm reaches, as the model declared it.
    exposure: dict[str, Any] | None = None
    # docs/specs/37 §3: the open finding of another review this one repeats (its id).
    duplicate_of: int | None = None


@dataclass
class PostprocessResult:
    findings: list[Finding]
    dropped: Counter[str] = field(default_factory=Counter)


def _excerpt(file: DiffFile, start: int, end: int) -> str:
    """Lines of the hunk(s) overlapping [start, end], as they appear in the diff."""
    out: list[str] = []
    for hunk in file.hunks:
        lo, hi = hunk.new_range
        if hi < start or lo > end:
            continue
        for op, number, text in hunk.lines:
            if number is not None and start <= number <= end:
                out.append(f"{op}{text}")
    return "\n".join(out[:MAX_EXCERPT_LINES])


def fingerprint(file_path: str, category: str, code: str, title: str) -> str:
    """Stable across line moves: file + category + normalised flagged code (else the title)."""
    normalised = WHITESPACE.sub(" ", code).strip().lower() or title.strip().lower()
    return hashlib.sha256(f"{file_path}\x00{category}\x00{normalised}".encode()).hexdigest()


def _replaces_lines(file: DiffFile, start: int, end: int) -> bool:
    """The change replaced lines where the finding sits (a hunk over [start, end] removes
    some): only then can the problem have been there before. Lines purely added, and a file
    the change adds, are the change's own (docs/specs/37 §3)."""
    if file.new_file:
        return False
    for hunk in file.hunks:
        lo, hi = hunk.new_range
        if lo <= end and start <= hi and any(op == "-" for op, _n, _t in hunk.lines):
            return True
    return False


def postprocess(
    raw: list[LLMFinding], files: dict[str, DiffFile], min_confidence: float
) -> PostprocessResult:
    """Both passes ([1] agentic, [1'] no-tool) come through here. The model's text may quote
    the repository, so title, message and suggestion are redacted before anything is stored
    (the excerpt comes from the diff, redacted by app/review/prepare.py already)."""
    result = PostprocessResult(findings=[])
    best: dict[str, Finding] = {}
    for f in raw:
        if f.confidence < min_confidence:
            result.dropped["low_confidence"] += 1
            continue
        file = files.get(f.file_path.lstrip("/"))
        if file is None:
            result.dropped["file_not_in_diff"] += 1
            continue
        added = file.added_lines
        flagged = [n for n in range(f.line_start, f.line_end + 1) if n in added]
        severity = f.severity
        if not flagged:
            in_hunk = any(
                lo <= f.line_end and f.line_start <= hi
                for lo, hi in (h.new_range for h in file.hunks)
            )
            if not in_hunk:
                result.dropped["line_not_in_diff"] += 1
                continue
            severity = "info"  # points at unchanged context: keep as a hint, never penalise
            result.dropped["downgraded_to_info"] += 1
        code = "\n".join(added[n] for n in flagged)
        exposure = f.exposure.stated() if f.exposure is not None else None
        message = redact(f.message)
        if (
            f.origin == "pre_existing"
            and severity != "info"
            and _replaces_lines(file, f.line_start, f.line_end)
            and not secret_in_code(f.category, f"{f.title} {f.message}", exposure)
        ):
            # docs/specs/37 §3: there before this change, which only touched the line: told
            # to the author, not scored against them (like a finding outside the diff).
            message = (
                f"{PRE_EXISTING} {message}\n"
                f"(Mức review báo: {severity}; không tính điểm cho thay đổi này.)"
            )
            severity = "info"
            result.dropped["pre_existing_as_info"] += 1
        elif f.origin == "pre_existing" and severity != "info":
            result.dropped["pre_existing_refused"] += 1
        finding = Finding(
            severity=severity,
            category=f.category,
            file_path=file.path,
            line_start=f.line_start,
            line_end=f.line_end,
            title=redact(f.title),
            message=message,
            suggestion=redact(f.suggestion),
            confidence=round(f.confidence, 2),
            code_excerpt=_excerpt(file, f.line_start, f.line_end),
            fingerprint=fingerprint(file.path, f.category, code, f.title),
            rule_id=(f.rule_id or "").strip()[:120] or None,
            criteria=f.criteria,
            exposure=exposure,
        )
        kept = best.get(finding.fingerprint)
        if kept is None or (SEVERITY_RANK[finding.severity], finding.confidence) > (
            SEVERITY_RANK[kept.severity],
            kept.confidence,
        ):
            if kept is not None:
                result.dropped["duplicate"] += 1
            best[finding.fingerprint] = finding
        else:
            result.dropped["duplicate"] += 1
    result.findings = sorted(
        best.values(), key=lambda x: (-SEVERITY_RANK[x.severity], x.file_path, x.line_start)
    )
    result.findings, merged = merge_overlapping(result.findings)
    if merged:
        result.dropped["same_lines"] += merged
    return result


MAX_ALSO = 3  # titles of merged findings kept in the survivor's message
ALSO = "Cùng vùng dòng, review còn nêu: "


def _same_place(a: Finding, b: Finding) -> bool:
    """Same file and category, the line ranges share at least half of the shorter one and are of
    comparable length: the model reporting one problem twice in different words
    (docs/specs/36 §4, 11.9)."""
    if a.file_path != b.file_path or a.category != b.category:
        return False
    shared = min(a.line_end, b.line_end) - max(a.line_start, b.line_start) + 1
    spans = sorted((a.line_end - a.line_start + 1, b.line_end - b.line_start + 1))
    shorter, longer = spans
    # A remark on a whole file or function is not the same problem as one on three of its lines.
    return shared > 0 and shared * 2 >= shorter and longer <= max(4 * shorter, 10)


def merge_overlapping(findings: list[Finding]) -> tuple[list[Finding], int]:
    """One problem reported twice on the same lines of one review counts once: the stronger
    finding (severity, then confidence) stays and names the other's title, so nothing the
    review said is lost to the reader. Fingerprints only catch the same title on the same code.
    A scored finding never merges into an `info` note, nor the other way. Returns (kept, how
    many were merged away); the order of `findings` is kept."""
    kept: list[Finding] = []
    also: dict[int, list[str]] = {}
    merged = 0
    ranked = sorted(findings, key=lambda f: (-SEVERITY_RANK[f.severity], -f.confidence))
    for f in ranked:
        host = next(
            (
                k
                for k in kept
                if _same_place(k, f) and (k.severity == "info") == (f.severity == "info")
            ),
            None,
        )
        if host is None:
            kept.append(f)
            continue
        merged += 1
        if f.title != host.title:
            also.setdefault(id(host), []).append(f.title)
    if not merged:
        return findings, 0
    out: list[Finding] = []
    for f in findings:
        if not any(f is k for k in kept):
            continue
        titles = also.get(id(f))
        if titles and ALSO not in f.message:
            note = "; ".join(dict.fromkeys(titles[:MAX_ALSO]))
            f = replace(f, message=f"{f.message}\n{ALSO}{note}.")
        out.append(f)
    return out, merged
