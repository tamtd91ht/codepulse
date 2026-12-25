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

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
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
    columns = (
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
    holding = (
        Review.status == "done",
        Review.id != review.id,
        other,
        ReviewFinding.status.in_(UNRESOLVED),
        ReviewFinding.severity != "info",
        ReviewFinding.duplicate_of.is_(None),
        ReviewFinding.file_path.in_(sorted(paths)),
    )
    # Two plain joins, not one over both kinds of target: each is driven by the partial index
    # on the open findings' file (ix_review_findings_open_file) and the repo's own rows.
    of_mrs = (
        select(*columns)
        .join(Review, Review.id == ReviewFinding.review_id)
        .join(MergeRequest, MergeRequest.id == Review.mr_id)
        .where(
            MergeRequest.project_id == project.id,
            # An MR closed without merging holds nothing open: its code went nowhere.
            MergeRequest.state.is_distinct_from("closed"),
            *holding,
        )
        .order_by(ReviewFinding.id)
        .limit(MAX_ROWS)
    )
    of_commits = (
        select(*columns)
        .join(Review, Review.id == ReviewFinding.review_id)
        .join(Commit, Commit.sha == Review.commit_sha)
        .where(Commit.project_id == project.id, Review.mr_id.is_(None), *holding)
        .order_by(ReviewFinding.id)
        .limit(MAX_ROWS)
    )
    rows = sorted(
        [*session.execute(of_mrs).all(), *session.execute(of_commits).all()], key=lambda r: r[0]
    )[:MAX_ROWS]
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


REPORTED = re.compile(re.escape(NOTE) + r"\d+ [^\n]*\(mức review báo: (\w+)\)")
BACK = "Finding gốc #{id} không còn được theo dõi ({why}): tính lại cho thay đổi này."
MAX_SETTLE = 500


def _live_copy(session: Session, held: Review, original: ReviewFinding) -> int | bool | None:
    """The same finding in the current review of the original's change: its id; None when
    that review has none (the problem left the change); False while a review of the change is
    still to come (asked again later)."""
    same = (
        Review.target_type == held.target_type,
        Review.mr_id.is_not_distinct_from(held.mr_id),
        Review.commit_sha.is_not_distinct_from(held.commit_sha),
    )
    if session.scalar(
        select(Review.id).where(*same, Review.status.in_(("queued", "running"))).limit(1)
    ):
        return False
    if not original.fingerprint:
        return None
    found = session.scalar(
        select(ReviewFinding.id)
        .join(Review, Review.id == ReviewFinding.review_id)
        .where(
            *same,
            Review.status == "done",
            ReviewFinding.fingerprint == original.fingerprint,
            ReviewFinding.status.in_(UNRESOLVED),
            ReviewFinding.severity != "info",
            ReviewFinding.duplicate_of.is_(None),
        )
        .order_by(ReviewFinding.id)
        .limit(1)
    )
    return int(found) if found is not None else None


def settle(session: Session, settings: Settings, limit: int = MAX_SETTLE) -> dict[str, int]:
    """The notes whose open finding is no longer held (docs/specs/37 §3; nightly, with the
    re-scan). A note says "not charged here: finding #N is the one to fix", which holds only
    while #N is tracked:

    - #N's review was replaced (a new head, a new round) and the new review still reports the
      problem: the note points at that row.
    - the new review no longer reports it, or #N sits on an MR closed without merging: nobody
      is fixing it for this change, so the note is a finding again, at the severity the review
      reported, and its review is scored again.

    Left as notes: an original a person decided (fixed, wrong, accepted) - that decision is
    about the problem, and the re-scan and the close flow follow the code from there."""
    from app.scoring.rescore import rescore_copies

    original, held = ReviewFinding.__table__.alias("o"), Review.__table__.alias("ro")
    theirs = MergeRequest.__table__.alias("mo")
    rows = session.execute(
        select(ReviewFinding.id, original.c.id, theirs.c.state)
        .join(Review, Review.id == ReviewFinding.review_id)
        .outerjoin(MergeRequest, MergeRequest.id == Review.mr_id)
        .join(original, original.c.id == ReviewFinding.duplicate_of)
        .join(held, held.c.id == original.c.review_id)
        .outerjoin(theirs, theirs.c.id == held.c.mr_id)
        .where(
            ReviewFinding.duplicate_of.is_not(None),
            ReviewFinding.severity == "info",
            ReviewFinding.status == "open",
            Review.status == "done",
            MergeRequest.state.is_distinct_from("closed"),  # its own change went nowhere
            original.c.status.in_(UNRESOLVED),
            (held.c.status != "done") | (theirs.c.state == "closed"),
        )
        .order_by(ReviewFinding.id)
        .limit(limit)
    ).all()
    out = {"repointed": 0, "restored": 0, "waiting": 0}
    rescored: set[int] = set()
    for note_id, original_id, state in rows:
        note = session.get(ReviewFinding, note_id)
        first = session.get(ReviewFinding, original_id)
        review = session.get(Review, first.review_id) if first and first.review_id else None
        if note is None or first is None or review is None or note.review_id is None:
            continue
        why = "MR của nó đã đóng mà không merge"
        if state != "closed":
            live = _live_copy(session, review, first)
            if live is False:
                out["waiting"] += 1
                continue
            if live is not None:
                note.duplicate_of = live
                note.message = (note.message or "").replace(f"{NOTE}{first.id} ", f"{NOTE}{live} ")
                out["repointed"] += 1
                continue
            why = "review mới nhất của thay đổi đó không còn báo"
        said = REPORTED.search(note.message or "")
        severity = said.group(1) if said and said.group(1) in RANK else first.severity
        note.severity, note.duplicate_of = severity, None
        note.message = f"{note.message or ''}\n{BACK.format(id=first.id, why=why)}"
        rescored.add(note.review_id)
        out["restored"] += 1
    session.flush()
    if rescored:
        rescore_copies(session, sorted(rescored), settings)
    session.commit()
    return out
