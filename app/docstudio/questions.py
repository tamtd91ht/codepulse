"""The questions of a document given to somebody (docs/specs/38 §5.1)."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.docstudio import gate
from app.models import BizDoc, BizQuestion


def settle(session: Session, doc: BizDoc, user_id: int) -> None:
    """After the document changed by hand: a question no longer in it is closed, and one closed
    that way is open again when it is back (an undo)."""
    rows = session.scalars(
        select(BizQuestion)
        .where(BizQuestion.doc_id == doc.id, BizQuestion.answer.is_(None))
        .order_by(BizQuestion.id)
    ).all()
    if not rows:
        return
    there = set(gate.open_questions(doc.body, list((doc.result or {}).get("cases") or [])))
    for row in rows:
        if (row.case_id, row.text) in there:
            row.answered_at = row.answered_by = None
        elif row.answered_at is None:
            row.answered_at, row.answered_by = datetime.now(UTC), user_id
