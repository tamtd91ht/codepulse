from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.deps import get_queue, get_secret_box, get_session
from app.api.main import app
from app.api.security import issue_token
from app.config import Settings, get_settings
from app.crypto import SecretBox
from app.models import (
    BusinessProject,
    Commit,
    Connection,
    MergeRequest,
    MetricsTeamPeriod,
    MetricsUserPeriod,
    Project,
    ProjectGrant,
    Review,
    ReviewFinding,
    Team,
    TeamMember,
    TelegramBot,
    User,
)
from app.review.rubric import RUBRIC_VERSION

BOX = SecretBox(Fernet.generate_key().decode())
TELEGRAM_TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef"  # fake bot token for tests
WEEK = date(2026, 10, 5)


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def enqueue(self, f: str, *args: Any, **kwargs: Any) -> None:
        self.jobs.append((f, args, kwargs))


@dataclass
class World:
    admin: User
    lead: User
    manager: User
    an: User
    binh: User
    outsider: User
    backend: Team
    engineering: Team
    mobile: Team
    project: Project
    mr: MergeRequest
    an_review: Review
    binh_review: Review
    an_finding: ReviewFinding


@pytest.fixture
def settings() -> Settings:
    return Settings(
        session_secret=SecretStr("s" * 48),
        admin_emails=["admin@x.vn"],
        gitlab_oauth_url="https://gitlab.example.com",
        gitlab_oauth_client_id="cid",
        gitlab_oauth_client_secret=SecretStr("csecret"),
        app_base_url="https://codepulse.example.com",
        dashboard_url="https://dash.example.com",
    )


# docs/specs/21 §16: a role gives no set. The cutover (migration b4e6a8c0d2f3) gave each person
# the built-in sets of their roles; tests set roles up then call this to stand in for it.
# The SQL below is built from these constants only (S608 does not apply).
_ROLE_HOLDERS = {
    "member": "SELECT u.id FROM users u",
    "lead": "SELECT tm.user_id FROM team_members tm WHERE lower(tm.role) = 'lead'"
    " AND (tm.left_at IS NULL OR tm.left_at > CURRENT_DATE)",
    "manager": "SELECT tm.user_id FROM team_members tm WHERE lower(tm.role) = 'manager'"
    " AND (tm.left_at IS NULL OR tm.left_at > CURRENT_DATE)",
    "project_manager": "SELECT g.user_id FROM project_grants g JOIN users u ON u.id = g.user_id"
    " WHERE g.role = 'manage' AND NOT coalesce(u.manage_all, false)",
    "manage_all": "SELECT u.id FROM users u WHERE coalesce(u.manage_all, false)",
    "project_admin": "SELECT g.user_id FROM project_grants g WHERE g.admin_role IS NOT NULL",
    "tester": "SELECT u.id FROM users u WHERE u.is_tester",
}


def give_role_sets(session: Session) -> None:
    """Give everyone the built-in sets of the roles they have now (idempotent), and the Tester
    set to each QA team, as the §16 cutover did."""
    session.flush()
    for role, holders in _ROLE_HOLDERS.items():
        session.execute(
            text(
                "INSERT INTO user_permission_sets (user_id, set_id) SELECT DISTINCT h.id, s.id "  # noqa: S608
                f"FROM ({holders}) AS h(id) JOIN permission_sets s ON s.auto_role = :role "
                "ON CONFLICT DO NOTHING"
            ),
            {"role": role},
        )
    session.execute(
        text(
            "INSERT INTO team_permission_sets (team_id, set_id) SELECT t.id, s.id FROM teams t "
            "JOIN permission_sets s ON s.auto_role = 'tester' WHERE t.is_qa ON CONFLICT DO NOTHING"
        )
    )
    session.flush()


@pytest.fixture(autouse=True)
def _roles_come_with_their_sets(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Most tests here are about other features and set a role up mid-test (a manage grant, the
    tester flag, a lead membership) expecting that role's rights, as before §16. For them, each
    permission load first gives the sets of the roles held then, which is what an admin does
    now. It only adds: a test about losing a role takes the set itself. A module testing §16
    sets `ROLES_GIVE_SETS = False`."""
    if getattr(request.module, "ROLES_GIVE_SETS", True) is False:
        return
    from app.api import security

    original = security._permission_items

    def with_role_sets(
        session: Session, user_id: int, team_ids: set[int] | None = None
    ) -> list[tuple[str, str]]:
        give_role_sets(session)
        return original(session, user_id, team_ids)

    monkeypatch.setattr(security, "_permission_items", with_role_sets)


@pytest.fixture
def world(db_session: Session) -> World:
    s = db_session
    users = {
        name: User(full_name=name.title(), primary_email=f"{name}@x.vn")
        for name in ("admin", "lead", "manager", "an", "binh", "outsider")
    }
    engineering = Team(name="Engineering")
    s.add_all([*users.values(), engineering])
    s.flush()
    backend = Team(name="Backend", parent_id=engineering.id)
    mobile = Team(name="Mobile")
    s.add_all([backend, mobile])
    s.flush()
    joined = date(2025, 1, 1)
    s.add_all(
        [
            TeamMember(team_id=backend.id, user_id=users["lead"].id, role="lead", joined_at=joined),
            TeamMember(team_id=backend.id, user_id=users["an"].id, role="member", joined_at=joined),
            TeamMember(
                team_id=backend.id, user_id=users["binh"].id, role="member", joined_at=joined
            ),
            TeamMember(
                team_id=engineering.id,
                user_id=users["manager"].id,
                role="manager",
                joined_at=joined,
            ),
            TeamMember(team_id=mobile.id, user_id=users["outsider"].id, joined_at=joined),
        ]
    )
    connection = Connection(
        name="gl", base_url="https://gitlab.example.com", token_encrypted=BOX.encrypt("t")
    )
    s.add(connection)
    s.flush()
    # The repo belongs to a dự án everyone here may see, so the team rules decide as before
    # (docs/specs/09 "Phân quyền theo dự án"); tests about grants change them.
    demo = BusinessProject(name="Demo")
    s.add(demo)
    s.flush()
    project = Project(
        connection_id=connection.id,
        external_id=1001,
        path_with_namespace="demo/p",
        business_project_id=demo.id,
    )
    s.add(project)
    s.flush()
    for name in ("lead", "manager", "an", "binh", "outsider"):
        s.add(ProjectGrant(business_project_id=demo.id, user_id=users[name].id, role="view"))
    mr = MergeRequest(project_id=project.id, iid=7, head_sha="a" * 40)
    s.add_all([mr, Commit(sha="b" * 40, project_id=project.id)])
    s.flush()
    finished = datetime(2026, 10, 6, 9, tzinfo=UTC)
    an_review = Review(
        target_type="mr",
        mr_id=mr.id,
        reviewed_sha="a" * 40,
        status="done",
        author_user_id=users["an"].id,
        score=Decimal(50),
        finished_at=finished,
        rubric_version=RUBRIC_VERSION,
    )
    binh_review = Review(
        target_type="commit",
        commit_sha="b" * 40,
        reviewed_sha="b" * 40,
        status="failed",
        author_user_id=users["binh"].id,
        finished_at=finished,
        rubric_version=RUBRIC_VERSION,
    )
    s.add_all([an_review, binh_review])
    s.flush()
    an_finding = ReviewFinding(
        review_id=an_review.id,
        severity="critical",
        category="security",
        file_path="app/a.py",
        line_start=3,
        title="SQL injection",
        confidence=Decimal("0.9"),
    )
    s.add(an_finding)
    for user in (users["an"], users["binh"]):
        s.add(
            MetricsUserPeriod(
                user_id=user.id,
                period_type="week",
                period_start=WEEK,
                reviews_count=3,
                avg_score=Decimal(70),
                quality_index=Decimal(75),
            )
        )
    s.add(
        MetricsTeamPeriod(
            team_id=backend.id,
            period_type="week",
            period_start=WEEK,
            reviews_count=6,
            avg_score=Decimal(70),
            quality_index=Decimal(75),
        )
    )
    s.flush()
    give_role_sets(s)
    return World(
        **users,
        backend=backend,
        engineering=engineering,
        mobile=mobile,
        project=project,
        mr=mr,
        an_review=an_review,
        binh_review=binh_review,
        an_finding=an_finding,
    )


def grant(session: Session, user: User, bp_id: int | None, role: str = "view") -> None:
    """Set `user`'s grant on dự án `bp_id` (docs/specs/09 "Phân quyền theo dự án")."""
    assert bp_id is not None
    row = session.get(ProjectGrant, (bp_id, user.id))
    if row is None:
        session.add(ProjectGrant(business_project_id=bp_id, user_id=user.id, role=role))
    else:
        row.role = role
    session.flush()


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
def client(db_session: Session, settings: Settings, queue: FakeQueue) -> Iterator[TestClient]:
    app.dependency_overrides.update(
        {
            get_session: lambda: db_session,
            get_settings: lambda: settings,
            get_queue: lambda: queue,
            get_secret_box: lambda: BOX,
        }
    )
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def as_user(settings: Settings) -> Any:
    def headers(user: User) -> dict[str, str]:
        return {"Authorization": f"Bearer {issue_token(user.id, settings)}"}

    return headers


@pytest.fixture
def bot(db_session: Session, world: World) -> TelegramBot:
    # The bot serves the world's dự án (renamed), so everyone keeps their grant on it.
    bp = db_session.get(BusinessProject, world.project.business_project_id)
    assert bp is not None
    bp.name = "OmiCRM"
    db_session.flush()
    bot = TelegramBot(
        name="OmiCRM bot",
        bot_username="CodePulseBot",
        token_encrypted=BOX.encrypt(TELEGRAM_TOKEN),
        business_project_id=bp.id,
    )
    db_session.add(bot)
    db_session.flush()
    return bot


@pytest.fixture
def outsider_leads(db_session: Session, world: World) -> User:
    """The outsider as the lead of Mobile: allowed into Luồng làm việc (lead and above), and
    still not leading anyone of Backend, so their names stay hidden."""
    from sqlalchemy import update as sa_update

    db_session.execute(
        sa_update(TeamMember)
        .where(TeamMember.team_id == world.mobile.id, TeamMember.user_id == world.outsider.id)
        .values(role="lead")
    )
    db_session.flush()
    return world.outsider
