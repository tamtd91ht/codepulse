"""What a dự án's leads declared in CodePulse, for the checks that follow a review: the second
look at a dispute and the check of a close request (docs/specs/37 §4, §6).

Both used to judge "the team accepted this risk" and "the token lives 15 minutes" from the
author's words and whatever the code showed, and two analyses of the same problem came out
different. Here they get the register of accepted risks in force and the dự án's declared
system facts: written by its leads, so more reliable than the argument, and still data.
"""

from datetime import date

from sqlalchemy.orm import Session

from app.models import BusinessProject, Project
from app.review.facts import render as render_facts
from app.review.risk_register import in_force
from app.review.risk_register import render as render_risks


def for_analysis(session: Session, project: Project, today: date) -> str | None:
    """The block both checks are given, or None when the dự án declared nothing."""
    parts: list[str] = []
    risks = render_risks(in_force(session, project, today))
    if risks:
        parts.append("SỔ RỦI RO ĐÃ CHẤP NHẬN (đang hiệu lực; mỗi dòng một mục):\n" + risks)
    bp = (
        session.get(BusinessProject, project.business_project_id)
        if project.business_project_id is not None
        else None
    )
    facts = render_facts(bp.review_facts if bp else None)
    if facts:
        parts.append("THAM SỐ HỆ THỐNG (mỗi dòng: tên = giá trị, nguồn):\n" + facts)
    return "\n\n".join(parts) or None
