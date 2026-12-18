"""Inline MR discussions for critical/high findings (docs/specs/06 "Đăng comment lên MR",
task 6.2).

Opt-in per repo (`projects.post_mr_inline`), next to the summary note of app/review/comment.py.
Only findings that count for the score are posted (a refuted or doubtful one is not put on the
author's code), at most MAX_INLINE per review. Each discussion carries a hidden marker with the
finding's fingerprint: a finding already discussed on the MR (an earlier round, an earlier push)
is not posted again. A finding whose line GitLab cannot anchor (not in the MR diff) is left to
the summary note. Never raises: the comment is optional.
"""

import hashlib
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.collector.gitlab.client import GitLabClient, GitLabError
from app.models import Review, ReviewFinding
from app.review.postprocess import SEVERITY_RANK
from app.review.prepare import HUNK_HEADER
from app.scoring.formula import (
    MIN_CONFIDENCE_UNVERIFIED,
    ScoredFinding,
    counts_for_score,
    rule_for,
)

log = logging.getLogger(__name__)

SEVERE = ("critical", "high")
MAX_INLINE = 10
MAX_TEXT = 1500  # characters of the message / suggestion shown in one discussion
MARKER = "<!-- codepulse-finding:{key} -->"
MARKER_RE = re.compile(r"<!-- codepulse-finding:([0-9a-f]{16,64}) -->")
SEVERITY_ICONS = {"critical": "🔴", "high": "🟠"}
VERIFIED_LABEL = {
    "confirmed": "đã kiểm chứng",
    "downgraded": "đã kiểm chứng, hạ mức",
    "unverified": "chưa kiểm chứng được",
}


@dataclass(frozen=True)
class Anchor:
    old_path: str
    new_path: str
    new_line: int
    old_line: int | None  # set for an unchanged (context) line: GitLab needs both then
    added: bool


def anchors(entries: Iterable[dict[str, Any]]) -> dict[str, dict[int, Anchor]]:
    """new path -> new line -> where GitLab can put a discussion: the added and context lines
    of the MR diff (a line outside the diff cannot be commented on)."""
    out: dict[str, dict[int, Anchor]] = {}
    for entry in entries:
        diff = entry.get("diff")
        if not diff or entry.get("deleted_file"):
            continue
        new_path = str(entry.get("new_path") or entry.get("old_path") or "")
        old_path = str(entry.get("old_path") or new_path)
        lines = out.setdefault(new_path, {})
        old_no = new_no = 0
        started = False
        for line in str(diff).splitlines():
            if m := HUNK_HEADER.match(line):
                old_no, new_no, started = int(m[1]), int(m[3]), True
                continue
            if not started or line.startswith("\\"):
                continue
            op = line[0] if line else " "
            if op == "+":
                lines[new_no] = Anchor(old_path, new_path, new_no, None, True)
                new_no += 1
            elif op == "-":
                old_no += 1
            else:
                lines[new_no] = Anchor(old_path, new_path, new_no, old_no, False)
                old_no += 1
                new_no += 1
    return out


def key_of(f: ReviewFinding) -> str:
    """The marker key: the finding's fingerprint (stable across pushes), else its file and
    title (not its line, which moves with every push)."""
    if f.fingerprint:
        return f.fingerprint[:32]
    raw = f"{f.file_path}\x00{f.category}\x00{f.title}".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def pick(
    review: Review,
    findings: Iterable[ReviewFinding],
    min_confidence_unverified: float = MIN_CONFIDENCE_UNVERIFIED,
) -> list[ReviewFinding]:
    """The critical/high findings that count for the score, most severe and confident first.
    `min_confidence_unverified`: the threshold the score used (VERIFY_MIN_CONFIDENCE_UNVERIFIED)."""
    rule = rule_for(review.rubric_version)
    chosen = [
        f
        for f in findings
        if f.severity in SEVERE
        and f.file_path
        and f.line_start
        and counts_for_score(
            ScoredFinding(
                f.severity,
                float(f.confidence or 0),
                f.status or "open",
                f.verified or "skipped",
            ),
            rule,
            min_confidence_unverified,
        )
    ]
    return sorted(chosen, key=lambda f: (-SEVERITY_RANK[f.severity], -float(f.confidence or 0)))


def anchor_for(f: ReviewFinding, lines: dict[str, dict[int, Anchor]]) -> Anchor | None:
    """The finding's first line, else the first added (then any) diff line in its range."""
    in_file = lines.get(f.file_path or "") or {}
    start = int(f.line_start or 0)
    end = max(start, int(f.line_end or start))
    if start in in_file:
        return in_file[start]
    span = [in_file[n] for n in range(start, min(end, start + 200) + 1) if n in in_file]
    added = [a for a in span if a.added]
    return (added or span)[0] if span else None


def _clip(text: str | None) -> str:
    text = (text or "").strip()
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT].rstrip() + "…"


def render(review: Review, f: ReviewFinding) -> str:
    head = f"{SEVERITY_ICONS.get(f.severity, '')} **{f.severity}** · {f.category}"
    if f.rule_id:
        head += f" · `{f.rule_id}`"
    lines = [MARKER.format(key=key_of(f)), head, "", f"**{_clip(f.title)}**"]
    if f.message:
        lines += ["", _clip(f.message)]
    if f.suggestion:
        lines += ["", f"**Gợi ý:** {_clip(f.suggestion)}"]
    verified = VERIFIED_LABEL.get(f.verified or "")
    tail = f"CodePulse · rubric {review.rubric_version}"
    if verified:
        tail += f" · {verified}"
    lines += ["", f"<sub>{tail} · tín hiệu coaching, không phải căn cứ duy nhất.</sub>"]
    return "\n".join(lines)


def _posted(client: GitLabClient, project_external_id: int, iid: int) -> set[str]:
    keys: set[str] = set()
    for discussion in client.mr_discussions(project_external_id, iid):
        for note in discussion.get("notes") or []:
            keys.update(MARKER_RE.findall(note.get("body") or ""))
    return keys


def post(
    client: GitLabClient,
    project_external_id: int,
    iid: int,
    review: Review,
    findings: Iterable[ReviewFinding],
    entries: Iterable[dict[str, Any]],
    diff_refs: dict[str, Any] | None,
    head_sha: str,
    min_confidence_unverified: float = MIN_CONFIDENCE_UNVERIFIED,
) -> int:
    """Open one discussion per new critical/high finding; returns how many were opened."""
    chosen = pick(review, findings, min_confidence_unverified)
    if not chosen:
        return 0
    refs = diff_refs or {}
    base, start, head = refs.get("base_sha"), refs.get("start_sha"), refs.get("head_sha")
    if not (base and start and head) or head != head_sha:
        # No refs, or the MR moved on since the diff was read: positions would point elsewhere.
        log.info("inline discussions skipped: diff refs", extra={"project": project_external_id})
        return 0
    lines = anchors(entries)
    opened = 0
    try:
        done = _posted(client, project_external_id, iid)
    except (GitLabError, ValueError) as exc:
        status = exc.status_code if isinstance(exc, GitLabError) else None
        log.warning(
            "could not read MR discussions",
            extra={"project": project_external_id, "iid": iid, "status": status},
        )
        return 0
    for f in chosen:
        if opened >= MAX_INLINE:
            break
        key = key_of(f)
        anchor = anchor_for(f, lines)
        if key in done or anchor is None:
            continue
        position: dict[str, Any] = {
            "position_type": "text",
            "base_sha": base,
            "start_sha": start,
            "head_sha": head,
            "old_path": anchor.old_path,
            "new_path": anchor.new_path,
            "new_line": anchor.new_line,
        }
        if anchor.old_line is not None:
            position["old_line"] = anchor.old_line
        try:
            # No retry: a POST whose answer was lost may have created the discussion already.
            with client.retries(0):
                client.create_mr_discussion(project_external_id, iid, render(review, f), position)
        except (GitLabError, ValueError) as exc:  # ValueError: a body that is not JSON
            status = exc.status_code if isinstance(exc, GitLabError) else None
            log.warning(
                "could not open MR discussion",
                extra={"project": project_external_id, "iid": iid, "status": status},
            )
            if status in (401, 403, 404):
                break  # no right to comment, or the MR is gone: the others fail the same way
            continue
        done.add(key)
        opened += 1
    return opened
