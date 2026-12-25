"""The register of accepted risks (docs/specs/36 §4, task 11.8; user 2026-12-24: the dự án's
lead / manager or an admin adds, each entry is looked at again after 90 days).

A finding the team has already answered with "we know, and we accept it" used to come back in
every review of the same files, at full severity, to be disputed again. An entry of the
register says where the accepted risk lives (repo, path globs, optionally a category and a
keyword); a finding of a later review that matches an entry in force is kept as an `info` note
naming the entry, so it is told and not scored.

Never covered: a finding about a secret in the code (a leaked token is rotated, not accepted),
and a finding more severe than the entry's `max_severity` (accepting a high does not accept the
critical found in the same file later). An entry written by a confirmed close request lowers to
the severity the decider accepted at (`lower_to`), as that decision did; one written by hand
makes a note (`info`).

In force: not revoked, and `review_at` not passed. An entry past its date simply stops applying
until someone extends it: accepting a risk is a decision that is looked at again.
"""

import glob
import re
from dataclasses import replace
from datetime import date, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import AcceptedRisk, FindingClosure, Project, ReviewFinding
from app.review.exposure import said as before_exposure_note
from app.review.postprocess import SEVERITY_RANK, Finding
from app.review.prepare import redact
from app.review.severity_rules import NOTE, about_secret, matches

REVIEW_DAYS = 90
# docs/specs/37 §4: the register as the reviewing model sees it.
MAX_PROMPT_RISKS = 30
MAX_PROMPT_CHARS = 6_000
MIN_WIDE_KEYWORD = 4  # an entry for the whole dự án is told apart by its keyword alone
ALSO = "Cùng mục sổ rủi ro, còn ở: "
MAX_ALSO = 10
_TAG = re.compile(r"<\s*(/?)\s*accepted_risks\b", re.IGNORECASE)
_SPACE = re.compile(r"\s+")


def in_force(session: Session, project: Project, today: date) -> list[AcceptedRisk]:
    """The entries that apply to a review of `project` today."""
    if project.business_project_id is None:
        return []
    return list(
        session.scalars(
            select(AcceptedRisk)
            .where(
                AcceptedRisk.business_project_id == project.business_project_id,
                or_(AcceptedRisk.project_id.is_(None), AcceptedRisk.project_id == project.id),
                AcceptedRisk.revoked_at.is_(None),
                AcceptedRisk.review_at >= today,
            )
            .order_by(AcceptedRisk.id)
        )
    )


def covers(risk: AcceptedRisk, finding: Finding) -> bool:
    if about_secret(finding):
        return False
    rank = SEVERITY_RANK.get(finding.severity, 0)
    if risk.max_severity and rank > SEVERITY_RANK.get(risk.max_severity, 0):
        return False
    if rank <= SEVERITY_RANK.get(risk.lower_to or "info", 0):
        return False  # nothing to lower
    if risk.category and risk.category != finding.category:
        return False
    paths = list(risk.paths or [])
    # Not the notes a severity rule or the exposure ladder appended.
    said = before_exposure_note(finding.message).split(f"\n{NOTE}")[0]
    keyword = (risk.keyword or "").lower()
    named = bool(keyword) and keyword in f"{finding.title} {said}".lower()
    if not paths:
        # The whole dự án (docs/specs/37 §4): only its category and keyword tell it apart, so
        # both must hold in the review's own words; the model citing it is not enough.
        return bool(risk.category) and named
    # The review saying which entry this is (`risk:<id>`, it was shown the register) stands in
    # for the keyword; the place, the category and the limit above are still checked here.
    # Only for an entry that names a category: a keyword-only entry is narrowed by nothing but
    # its keyword, and a citation the diff could talk the model into must not widen it.
    cited = bool(risk.category) and (finding.rule_id or "").strip().lower() == f"risk:{risk.id}"
    if risk.keyword and not (named or cited):
        return False
    return matches(finding.file_path, paths)


def render(risks: list[AcceptedRisk]) -> str:
    """The entries in force as the reviewing model reads them (docs/specs/37 §4): one line an
    entry, written by the dự án's leads, so redacted and unable to close its tag. "" when the
    register is empty."""
    lines: list[str] = []
    used = 0
    for risk in risks[:MAX_PROMPT_RISKS]:
        parts = [
            f"risk:{risk.id}",
            "ở: " + (", ".join(list(risk.paths or [])[:6]) or "toàn dự án"),
            f"loại: {risk.category or 'bất kỳ'}",
        ]
        if risk.keyword:
            parts.append(f"từ khoá: {risk.keyword}")
        if risk.max_severity:
            parts.append(f"nặng nhất được che: {risk.max_severity}")
        if risk.reference:
            parts.append(f"căn cứ: {risk.reference}")
        # An entry made from a close request carries the author's argument, which a lead
        # confirmed for that finding: shown as that, not as the leads' own words.
        whose = "lý do (lời tác giả, lead đã xác nhận đóng)" if risk.closure_id else "lý do"
        parts.append(f"{whose}: {risk.reason[:300]}")
        line = _SPACE.sub(" ", " | ".join(parts)).strip()
        if used + len(line) + 1 > MAX_PROMPT_CHARS:
            break
        lines.append(line)
        used += len(line) + 1
    if not lines:
        return ""
    return _TAG.sub(r"&lt;\1accepted_risks", redact("\n".join(lines)))


def apply(
    findings: list[Finding], risks: list[AcceptedRisk], decided: frozenset[str] = frozenset()
) -> tuple[list[Finding], list[dict[str, Any]]]:
    """Findings matching an entry become notes; returns them with what was applied. `decided`:
    fingerprints a dispute or a close already settled in this MR / commit, which keep that
    decision (service._store) and are left alone here."""
    out: list[Finding] = []
    applied: list[dict[str, Any]] = []
    noted: dict[int, int] = {}  # entry id -> where its note sits in `out`
    also: dict[int, list[str]] = {}
    for f in findings:
        risk = (
            next((r for r in risks if covers(r, f)), None)
            if f.status == "open" and f.fingerprint not in decided
            else None
        )
        if risk is None:
            out.append(f)
            continue
        to = risk.lower_to or "info"
        how = "ghi nhận, không tính điểm" if to == "info" else f"tính ở mức {to}"
        note = (
            f"Rủi ro đã chấp nhận (sổ rủi ro #{risk.id}, xem lại {risk.review_at.isoformat()}): "
            f"{risk.reason} — {how} (mức review báo: {f.severity})."
        )
        applied.append(
            {
                "risk": risk.id,
                "file_path": f.file_path,
                "line_start": f.line_start,
                "title": f.title,
                "from": f.severity,
                "to": to,
            }
        )
        # Only an entry that names its problem (a keyword, or the review citing it): one made
        # from a close request covers a file and a category, where two findings may be two
        # different problems and each keeps its note.
        one = bool(risk.keyword) or (f.rule_id or "").strip().lower() == f"risk:{risk.id}"
        if to == "info" and one and risk.id in noted:
            # One accepted risk met in several places of one change is one note (a platform
            # gap is not a finding per route): the first stands, the rest are named in it.
            also.setdefault(risk.id, []).append(f"{f.file_path}:{f.line_start}")
            continue
        if to == "info" and one:
            noted.setdefault(risk.id, len(out))
        out.append(replace(f, severity=to, message=f"{f.message}\n{note}"))
    for risk_id, places in also.items():
        at = noted[risk_id]
        more = f" và {len(places) - MAX_ALSO} chỗ khác" if len(places) > MAX_ALSO else ""
        out[at] = replace(
            out[at], message=f"{out[at].message}\n{ALSO}{'; '.join(places[:MAX_ALSO])}{more}."
        )
    return out, applied


def add_from_closure(
    session: Session,
    finding: ReviewFinding,
    closure: FindingClosure,
    project: Project | None,
    actor_id: int | None,
    today: date,
    reported: str | None = None,
) -> AcceptedRisk | None:
    """A close request confirmed as an accepted risk writes its own entry: this file, this
    category, this repo, up to the severity that was accepted and lowering to what the decider
    chose. None when the repo is in no dự án, the finding has no file, or an entry in force
    already says the same."""
    if project is None or project.business_project_id is None or not finding.file_path:
        return None
    path = glob.escape(finding.file_path)  # the file itself: `app/[id]/page.tsx` is no glob
    # Up to what the review reported (a dispute may have lowered it since): the next review
    # reports it at that severity again.
    before, after = reported or closure.severity_before, closure.severity_after
    same = [
        r
        for r in in_force(session, project, today)
        if r.project_id == project.id
        and list(r.paths or []) == [path]
        and r.category == finding.category
        and r.lower_to == after
        and SEVERITY_RANK.get(r.max_severity or "critical", 0) >= SEVERITY_RANK.get(before or "", 0)
    ]
    if same:
        return same[0]
    said = closure.argument or closure.reason or finding.title or "Chấp nhận rủi ro"
    risk = AcceptedRisk(
        business_project_id=project.business_project_id,
        project_id=project.id,
        paths=[path],
        category=finding.category,
        keyword=None,
        max_severity=before,
        lower_to=after,
        reason=redact(said)[:1000],
        reference=None,
        exit_condition=None,
        review_at=today + timedelta(days=REVIEW_DAYS),
        created_by=actor_id,
        closure_id=closure.id,
    )
    session.add(risk)
    session.flush()
    return risk
