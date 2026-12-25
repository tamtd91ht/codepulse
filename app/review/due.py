"""Deadlines of open critical / high findings (docs/specs/36 §4, task 11.11; user 2026-12-24:
critical 7 days, high 30, configurable; the author is reminded 2 days before, the lead is told
when it is overdue, the dự án's managers when it is twice overdue; the owner stays the author).

A finding is due `days` after its change was made (`Review.counted_at`, what the board's age
counts from). `remind` runs once a day and tells each person once per finding and stage, as one
notification per person and stage ("3 finding critical / high quá hạn"), never one per finding:
the first run after this ships finds every old finding overdue at once.
"""

import logging
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import BusinessProject, ProjectGrant, Review, ReviewFinding
from app.notifications import inbox

log = logging.getLogger(__name__)

SEVERE = ("critical", "high")
STAGES = ("soon", "overdue", "escalated")  # in order: a later one is never followed by an earlier
MAX_ROWS = 5000

# A secret that reached the repository is compromised whatever the code does next: the board
# puts these first and says the secret must be rotated (docs/specs/36 §4).
#
# Until 2026-12-25 any security finding that named a token or a password counted ("thiếu kiểm
# tra thu hồi token" was flagged for rotation, and no severity rule or register entry could
# ever apply to it). A secret *in the code* is a secret word next to a word saying its value
# is written there; the review also says so itself (`exposure.secret_in_code`, rubric v5).
_NOUN = (
    r"(?:secret|token|password|passwd|pwd|passphrase|mật khẩu|api[ _-]?key|private key|"
    r"credential|thông tin đăng nhập|connection string|chuỗi kết nối|access key|signing key|"
    r"encryption key|kh(?:oá|óa|oa) (?:bí mật|ký|mã hoá|mã hóa|api|riêng)|bí mật)"
)
_WRITTEN = (
    r"(?:hard[- ]?cod\w*|ghi cứng|gán cứng|viết cứng|cứng trong|nhúng|embedded|plain ?text|"
    r"bản rõ|(?:đã|được|bị) commit|committed|commit (?:lên|vào)|check(?:ed)?[- ]in|"
    r"\*\*\*REDACTED\*\*\*|mặc định|default|"
    r"(?:nằm |ngay )?trong (?:file|code|cấu hình|config|mã nguồn|source|repo)|"
    r"in (?:the )?(?:code|config|source|repo))"
)
# Between the two: the same sentence (a dot inside a file name does not end it), 80 characters.
_GAP = r"(?:[^\n;.]|\.(?! ))" + "{0,80}"
SECRET = re.compile(rf"{_NOUN}{_GAP}{_WRITTEN}|{_WRITTEN}{_GAP}{_NOUN}", re.IGNORECASE)
# Notes CodePulse appends to a finding's message (severity rules, the exposure ladder, the
# risk register, duplicates, merged lines): not the review's words, never matched for a secret.
APPENDED = (
    "\nQuy tắc mức độ «",
    "\nMức độ theo phạm vi ảnh hưởng «",
    "\nRủi ro đã chấp nhận (",
    "\nTrùng finding #",
    "\nCùng vùng dòng, review còn nêu: ",
    "\nCùng mục sổ rủi ro, còn ở: ",
    "\n(Mức review báo: ",
)


def own_words(message: str | None) -> str:
    """A finding's message as the review wrote it, without what CodePulse appended."""
    text = message or ""
    cut = [i for i in (text.find(mark) for mark in APPENDED) if i >= 0]
    return text[: min(cut)] if cut else text


def secret_in_code(category: str | None, text: str, exposure: Any = None) -> bool:
    """A security finding that a secret's value is written in the repository: the review said
    so, or its words do. Rotated, never accepted or lowered for where the file runs."""
    if category != "security":
        return False
    if isinstance(exposure, dict) and exposure.get("secret_in_code") is True:
        return True
    return bool(SECRET.search(own_words(text)))


def needs_rotation(finding: ReviewFinding) -> bool:
    """A security finding about a secret in the code: closing it takes rotating the secret."""
    return secret_in_code(
        finding.category,
        f"{finding.title or ''} {own_words(finding.message)}",
        getattr(finding, "exposure", None),
    )


def due_days(severity: str, project: BusinessProject | None, settings: Settings) -> int | None:
    """Days a finding of this severity may stay open; None for one with no deadline."""
    if severity == "critical":
        own = project.due_days_critical if project else None
        return own or settings.finding_due_days_critical
    if severity == "high":
        own = project.due_days_high if project else None
        return own or settings.finding_due_days_high
    return None


def due_at(
    severity: str, opened: datetime | None, project: BusinessProject | None, settings: Settings
) -> datetime | None:
    days = due_days(severity, project, settings)
    return opened + timedelta(days=days) if days is not None and opened is not None else None


def stage_of(now: datetime, opened: datetime, days: int, soon_days: int) -> str | None:
    """Which reminder a finding opened at `opened` with `days` to fix has reached."""
    due = opened + timedelta(days=days)
    if now >= opened + timedelta(days=2 * days):
        return "escalated"
    if now >= due:
        return "overdue"
    if now >= due - timedelta(days=soon_days):
        return "soon"
    return None


TITLES = {
    "soon": "{n} finding critical / high của bạn sắp tới hạn xử lý",
    "overdue": "{n} finding critical / high trong team đã quá hạn xử lý",
    "escalated": "{n} finding critical / high của dự án quá gấp đôi hạn xử lý",
}


def remind(
    session: Session,
    settings: Settings,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, int]:
    """One day's reminders; returns how many findings entered each stage."""
    out = dict.fromkeys(STAGES, 0)
    if not settings.finding_due_reminders:
        return out
    now = clock()
    rows = session.execute(
        select(ReviewFinding, Review)
        .join(Review, Review.id == ReviewFinding.review_id)
        .where(
            ReviewFinding.status == "open",
            ReviewFinding.severity.in_(SEVERE),
            Review.status == "done",
            Review.counted_at.is_not(None),
        )
        .order_by(ReviewFinding.id)
        .limit(MAX_ROWS)
    ).all()
    projects: dict[int | None, BusinessProject | None] = {None: None}
    # (stage, recipient) -> finding ids; the finding ids that moved to each stage
    tell: dict[tuple[str, int], list[int]] = defaultdict(list)
    moved: dict[str, list[int]] = defaultdict(list)
    leads: dict[tuple[int, int | None], list[int]] = {}
    managers: dict[int, list[int]] = {}
    for finding, review in rows:
        bp_id = inbox._bp_of_review(session, review)
        if bp_id not in projects:
            projects[bp_id] = session.get(BusinessProject, bp_id)
        days = due_days(finding.severity, projects[bp_id], settings)
        opened = review.counted_at
        if days is None or opened is None:
            continue
        stage = stage_of(now, opened, days, settings.finding_due_soon_days)
        if stage is None or (
            finding.due_notice in STAGES and STAGES.index(finding.due_notice) >= STAGES.index(stage)
        ):
            continue
        author = review.author_user_id
        recipients: list[int] = []
        if stage == "soon":
            recipients = [author] if author is not None else []
        elif stage == "overdue" and author is not None:
            key = (author, bp_id)
            if key not in leads:
                leads[key] = inbox.dispute_deciders(session, author, bp_id, settings)
            recipients = leads[key]
        elif stage == "escalated" and bp_id is not None:
            if bp_id not in managers:
                managers[bp_id] = list(
                    session.scalars(
                        select(ProjectGrant.user_id).where(
                            ProjectGrant.business_project_id == bp_id,
                            ProjectGrant.role == "manage",
                        )
                    )
                )
            # With the people who decide for the author: a finding first seen this late (the
            # backlog from before the deadlines) never had its "overdue" notice.
            key = (author or 0, bp_id)
            if author is not None and key not in leads:
                leads[key] = inbox.dispute_deciders(session, author, bp_id, settings)
            recipients = [u for u in {*managers[bp_id], *leads.get(key, [])} if u != author]
        moved[stage].append(finding.id)
        for user_id in recipients:
            tell[(stage, user_id)].append(finding.id)
    for (stage, user_id), ids in sorted(tell.items()):
        inbox.notify(
            session,
            [user_id],
            kind="finding_due",
            title=TITLES[stage].format(n=len(ids)),
            body="Mở Critical Board để xem hạn của từng finding.",
            link="/critical" + (f"?user={user_id}" if stage == "soon" else ""),
            tone="warn" if stage == "soon" else "bad",
            ref=f"finding_due:{stage}:{now.date().isoformat()}",
        )
    for stage, ids in moved.items():
        out[stage] = len(ids)
        session.execute(
            update(ReviewFinding)
            .where(ReviewFinding.id.in_(ids))
            .values(due_notice=stage)
            .execution_options(synchronize_session=False)
        )
    session.commit()
    log.info("finding due reminders", extra=out)
    return out


def remind_job() -> dict[str, int]:
    from app.admin_settings import with_overrides
    from app.config import get_settings
    from app.db import get_sessionmaker

    with get_sessionmaker()() as session:
        tuned = with_overrides(session, get_settings())
        session.commit()
        return remind(session, tuned)
