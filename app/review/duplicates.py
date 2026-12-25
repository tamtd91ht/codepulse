"""A finding another review of the repo already holds open is not charged twice
(docs/specs/37 §3, task 13.3; user 2026-12-25: "một lỗi bị báo nhiều lần").

Inside one MR or commit a repeated finding was already one finding (fingerprints, the decisions
carried by app/review/status.py). Across changes it was not: every later change that touched
the same lines was charged the full finding again, and each copy was disputed on its own.

Here a new finding is compared with the unresolved, scored findings of the repo's other
current reviews (not those of an MR closed without merging): the same fingerprint (file,
category, flagged code), or the same file, category and title at about the same lines. A
finding heavier than the one held open is never merged into it. A match is stored as an
`info` note that names the open finding (`duplicate_of`): the first finding stays the one to
fix, with its owner and its deadline.

Never merged this way: a finding about a secret in the code, and a finding that is not open.
"""

import re
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import Commit, MergeRequest, Project, Review, ReviewFinding
from app.review.postprocess import Finding
from app.review.severity_rules import about_secret

RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
# The same title in the same file is the same problem only near the same place: lines move a
# little between changes, a second bug of the same kind elsewhere in the file is another one.
NEAR = 10

NOTE = "Trùng finding #"
UNRESOLVED = ("open", "disputed")
MAX_ROWS = 2000
SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class Open:
    """A finding of another review that is still to be dealt with."""

    id: int
    review_id: int
    fingerprint: str | None
    file_path: str | None
    category: str
    title: str | None
    severity: str
    line_start: int | None = None
    line_end: int | None = None


def _title(text: str | None) -> str:
    return SPACE.sub(" ", text or "").strip().lower()


def open_elsewhere(
    session: Session, review: Review, project: Project, paths: set[str]
) -> list[Open]:
    """The unresolved scored findings on `paths` held by the current reviews of the other MRs
    and commits of `project`, oldest first. A copy that is itself a duplicate is left out: a
    new one points at the finding to fix, not at another note."""
    if not paths:
        return []
    # IS DISTINCT FROM: one of the two columns is NULL on every review, and a NULL comparison
    # would drop the row (an MR review must still see what a commit review holds).
    other = (
        Review.mr_id.is_distinct_from(review.mr_id)
        if review.mr_id is not None
        else Review.commit_sha.is_distinct_from(review.commit_sha)
    )
    rows = session.execute(
        select(
            ReviewFinding.id,
            ReviewFinding.review_id,
            ReviewFinding.fingerprint,
            ReviewFinding.file_path,
            ReviewFinding.category,
            ReviewFinding.title,
            ReviewFinding.severity,
            ReviewFinding.line_start,
            ReviewFinding.line_end,
        )
        .join(Review, Review.id == ReviewFinding.review_id)
        .outerjoin(MergeRequest, MergeRequest.id == Review.mr_id)
        .outerjoin(Commit, Commit.sha == Review.commit_sha)
        .where(
            func.coalesce(MergeRequest.project_id, Commit.project_id) == project.id,
            Review.status == "done",
            Review.id != review.id,
            other,
            # An MR closed without merging holds nothing open: its code went nowhere.
            or_(MergeRequest.id.is_(None), MergeRequest.state.is_distinct_from("closed")),
            ReviewFinding.status.in_(UNRESOLVED),
            ReviewFinding.severity != "info",
            ReviewFinding.duplicate_of.is_(None),
            ReviewFinding.file_path.in_(sorted(paths)),
        )
        .order_by(ReviewFinding.id)
        .limit(MAX_ROWS)
    ).all()
    return [
        Open(int(fid), int(rid or 0), fp, path, str(category), title, str(severity), lo, hi)
        for fid, rid, fp, path, category, title, severity, lo, hi in rows
    ]


def _near(o: Open, f: Finding) -> bool:
    if o.line_start is None:
        return False
    return o.line_start - NEAR <= f.line_end and f.line_start <= (o.line_end or o.line_start) + NEAR


def apply(
    findings: list[Finding], held: list[Open], decided: frozenset[str] = frozenset()
) -> tuple[list[Finding], list[dict[str, Any]]]:
    """Findings another review already holds open become notes naming it; returns them with
    what was merged. The oldest open finding is the one named. `decided`: fingerprints a
    dispute or a close already settled in this MR / commit, which keep that decision."""
    by_print: dict[str, Open] = {}
    by_title: dict[tuple[str, str, str], list[Open]] = {}
    for o in held:
        if o.fingerprint:
            by_print.setdefault(o.fingerprint, o)
        if o.file_path and _title(o.title):
            by_title.setdefault((o.file_path, o.category, _title(o.title)), []).append(o)
    out: list[Finding] = []
    merged: list[dict[str, Any]] = []
    for f in findings:
        first = None
        if (
            f.status == "open"
            and f.severity != "info"
            and f.fingerprint not in decided
            and not about_secret(f)
        ):
            first = by_print.get(f.fingerprint) or next(
                (
                    o
                    for o in by_title.get((f.file_path, f.category, _title(f.title)), [])
                    if _near(o, f)
                ),
                None,
            )
            # A heavier finding than the one held open is its own: never free because a
            # lighter one (or one a dispute lowered) is open under the same name.
            if first is not None and RANK.get(f.severity, 0) > RANK.get(first.severity, 0):
                first = None
        if first is None:
            out.append(f)
            continue
        note = (
            f"{NOTE}{first.id} đang mở (review #{first.review_id}, mức {first.severity}): "
            f"không tính lại cho thay đổi này (mức review báo: {f.severity})."
        )
        merged.append(
            {
                "duplicate_of": first.id,
                "review": first.review_id,
                "file_path": f.file_path,
                "line_start": f.line_start,
                "title": f.title,
                "from": f.severity,
            }
        )
        out.append(
            replace(f, severity="info", message=f"{f.message}\n{note}", duplicate_of=first.id)
        )
    return out, merged
