"""Response and request bodies of the REST API (docs/specs/09). OpenAPI is generated from these."""

import base64
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    computed_field,
    field_validator,
    model_validator,
)

from app.avatars import avatar_url
from app.models.source import ALL_BRANCHES
from app.review.facts import MAX_FACTS, Fact
from app.review.severity_rules import MAX_RULES, PathRule

# Git ref characters GitLab accepts in practice; no spaces, no "..", no leading "-".
BRANCH_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./+@-]{0,254}")


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None


def encode_cursor(last_id: int) -> str:
    return base64.urlsafe_b64encode(str(last_id).encode()).decode()


def decode_cursor(cursor: str | None) -> int | None:
    if not cursor:
        return None
    try:
        return int(base64.urlsafe_b64decode(cursor.encode()).decode())
    except (ValueError, UnicodeDecodeError):
        return None


def encode_cursor_text(value: str) -> str:
    """A cursor that is not a bare id (e.g. a sort key and an id)."""
    return base64.urlsafe_b64encode(value.encode()).decode()


def decode_cursor_text(cursor: str | None) -> str | None:
    if not cursor:
        return None
    try:
        return base64.urlsafe_b64decode(cursor.encode()).decode()
    except (ValueError, UnicodeDecodeError):
        return None


def clean_branch(value: str) -> str:
    """A git branch name as GitLab accepts it, "" (default branch) or "*" (every branch)."""
    value = value.strip()
    if value in ("", ALL_BRANCHES):
        return value
    parts = value.split("/")
    if (
        not BRANCH_RE.fullmatch(value)
        or ".." in value
        or "@{" in value
        or value == "@"
        or any(not p or p.startswith(".") or p.endswith(".lock") for p in parts)
        or value.endswith(".")
    ):
        raise ValueError("not a valid branch name")
    return value


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# -- admin ----------------------------------------------------------------------------------------


class ConnectionOut(ORM):
    id: int
    name: str
    kind: str
    base_url: str  # tokens and webhook secrets are never returned
    repos: int = 0  # repos registered through it (tracked or not); a connection with repos stays


class ConnectionIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    # docs/specs/34: the source; fixed once made (its repos and accounts belong to it).
    kind: Literal["gitlab", "github"] = "gitlab"
    base_url: HttpUrl
    token: str = Field(min_length=8)
    webhook_secret: str | None = Field(default=None, min_length=16)


class ConnectionPatch(BaseModel):
    # base_url is fixed: projects, MRs and accounts belong to that GitLab instance, and the
    # stored token must never be sent to another host. Register a new connection instead.
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    token: str | None = Field(default=None, min_length=8)  # rotation: revoke the old one in GitLab


class ProjectOut(ORM):
    id: int
    connection_id: int | None
    external_id: int
    path_with_namespace: str
    default_branch: str | None
    review_enabled: bool | None
    post_mr_comment: bool | None
    post_mr_inline: bool = False
    allow_external_llm: bool | None
    last_synced_at: datetime | None
    business_project_id: int | None
    tracked: bool
    untracked_at: datetime | None
    review_rules: str | None = None
    review_rules_paths: str | None = None
    deep_review: bool = True
    static_analysis: bool = True  # docs/specs/07
    knowledge_auto_refresh: bool = False  # docs/specs/19 §3.4
    production_environment: str | None = None  # docs/specs/20 D2
    review_branch: str | None = None  # NULL: default branch; "*": every branch
    profile_at: datetime | None = None


RULES_MAX = 12_000  # markdown that goes into every review prompt of the scope (docs/specs/17)


class BusinessProjectIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    description: str | None = Field(default=None, max_length=500)
    # Omitted = keep the current rules; "" or null when present = clear them.
    review_rules: str | None = Field(default=None, max_length=RULES_MAX)
    # Days an open critical / high finding may stay open (docs/specs/36 §4). Omitted = keep;
    # null when present = back to the settings' default.
    due_days_critical: int | None = Field(default=None, ge=1, le=365)
    due_days_high: int | None = Field(default=None, ge=1, le=365)
    # The dự án's severity rules enforced in code (app/review/severity_rules.py). Omitted =
    # keep; null or [] when present = none.
    severity_rules: list[PathRule] | None = Field(default=None, max_length=MAX_RULES)
    # docs/specs/37 §6: declared system facts (app/review/facts.py). Omitted = keep; null or
    # [] when present = none.
    review_facts: list[Fact] | None = Field(default=None, max_length=MAX_FACTS)
    # docs/specs/37 §5: the repo of this dự án holding its documents / ADRs. Omitted = keep;
    # null when present = none.
    docs_project_id: int | None = None


class BusinessProjectOut(ORM):
    id: int
    name: str
    description: str | None
    review_rules: str | None = None
    due_days_critical: int | None = None
    due_days_high: int | None = None
    severity_rules: list[dict[str, Any]] | None = None
    review_facts: list[dict[str, Any]] | None = None
    docs_project_id: int | None = None
    repos: int = 0  # tracked repos assigned to it
    grants: int = 0  # people granted it (docs/specs/09 "Phân quyền theo dự án")
    # Optional shared .claude repo (see app/review/claude_repo.py).
    claude_repo_connection_id: int | None = None
    claude_repo_path: str | None = None
    claude_repo_ref: str | None = None
    claude_repo_include: str | None = None


class ProjectGrantIn(BaseModel):
    user_id: int
    role: Literal["view", "manage"]
    # docs/specs/21 §10: the dự án's Lead or Manager; a "manage" grant only.
    admin_role: Literal["lead", "manager"] | None = None

    @model_validator(mode="after")
    def _admin_manages(self) -> "ProjectGrantIn":
        if self.admin_role is not None and self.role != "manage":
            raise ValueError("Lead / Manager dự án cần quyền manage")
        return self


class ProjectGrantsIn(BaseModel):
    """The whole list of people granted a dự án; whoever is left out loses access."""

    grants: list[ProjectGrantIn] = Field(max_length=2000)


class ProjectGrantOut(BaseModel):
    user_id: int
    full_name: str | None
    email: str | None
    active: bool
    role: Literal["view", "manage"]
    admin_role: Literal["lead", "manager"] | None = None


class RepoAssignment(BaseModel):
    project_ids: list[int] = Field(min_length=1, max_length=1000)
    business_project_id: int | None  # null removes the repos from their dự án


class RepoRemoval(BaseModel):
    project_ids: list[int] = Field(min_length=1, max_length=1000)
    # Typed by the admin: the repo path for one repo, "xoa <n> repo" for several.
    confirm: str = Field(min_length=1, max_length=300)


class RepoRemovalOut(BaseModel):
    removed: list[str]
    reviews_deleted: int
    # False when the clean-up jobs could not be queued (Redis down); see not_queued.
    cleanup_queued: bool
    not_queued: list[str]


class ProjectIn(BaseModel):
    # Optional when the link names the GitLab host, or when there is a single connection.
    connection_id: int | None = None
    external_id: int | None = Field(default=None, gt=0)
    # A GitLab link, clone URL, group/repo path or project ID (docs/specs/09, "thêm repo").
    repo: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    business_project_id: int | None = None  # put the repo straight into this dự án

    @model_validator(mode="after")
    def _one_ref(self) -> "ProjectIn":
        if (self.external_id is None) == (not self.repo):
            raise ValueError("give either repo (link, path or ID) or external_id")
        return self


class ProjectAddOut(ProjectOut):
    existed: bool = False  # already registered: only moved into the dự án / tracked again


class GroupImportIn(BaseModel):
    connection_id: int
    # Numeric id or full path, e.g. "vihat/backend".
    group: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    register_webhooks: bool = True
    business_project_id: int | None = None  # assign the newly added repos to this dự án


class GroupImportOut(BaseModel):
    added: list[str]  # path_with_namespace of each new project
    skipped: int  # already registered
    not_queued: list[str]  # webhook/sync jobs could not be queued (synced later by the scheduler)


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_enabled: bool | None = None
    post_mr_comment: bool | None = None
    post_mr_inline: bool | None = None  # docs/specs/06: inline discussions for critical/high
    allow_external_llm: bool | None = None
    review_rules: str | None = Field(default=None, max_length=RULES_MAX)
    # Comma/newline separated paths inside the repo, read on the default branch (max 10).
    review_rules_paths: str | None = Field(default=None, max_length=2000)
    deep_review: bool | None = None  # docs/specs/18
    static_analysis: bool | None = None  # docs/specs/07: Gitleaks / Semgrep hints
    knowledge_auto_refresh: bool | None = None  # docs/specs/19 §3.4
    # docs/specs/17 §Nhánh review: "" clears (default branch), "*" every branch.
    review_branch: str | None = Field(default=None, max_length=255)
    # docs/specs/20 D2: the environment DORA treats as production; "" = detect (tier, name).
    production_environment: str | None = Field(default=None, max_length=255)

    @field_validator("review_branch")
    @classmethod
    def _branch_name(cls, value: str | None) -> str | None:
        return None if value is None else clean_branch(value)


class BranchBulkIn(BaseModel):
    """One review branch for many repos (docs/specs/17 §Nhánh review)."""

    model_config = ConfigDict(extra="forbid")

    project_ids: list[int] = Field(min_length=1, max_length=500)
    review_branch: str = Field(max_length=255)  # "" = default branch, "*" = every branch

    @field_validator("review_branch")
    @classmethod
    def _branch_name(cls, value: str) -> str:
        return clean_branch(value)


class BranchBulkOut(BaseModel):
    updated: int
    # Repos where GitLab has no branch of that name (checked for small batches only).
    missing: list[str] = []
    checked: bool = False


class UserOut(ORM):
    id: int
    full_name: str | None
    primary_email: str | None
    active: bool | None
    # Only to build avatar_url (Admin > Người & Team uploads, app/avatars.py).
    avatar_file: str | None = Field(default=None, exclude=True)
    updated_at: datetime | None = Field(default=None, exclude=True)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def avatar_url(self) -> str | None:
        return avatar_url(self.id, self.avatar_file, self.updated_at)


# -- notification webhooks (docs/specs/16) --------------------------------------------------------

WebhookEvent = Literal[
    "review.done",
    "review.failed",
    "review.severe",
    # docs/specs/30 §15 (G11): testcase events (app/testcases/events.py).
    "run.closed",
    "result.failed",
    "case.status_changed",
    "plan.closed",
]
WebhookFormat = Literal["json", "slack", "teams"]


def _no_userinfo(url: HttpUrl) -> HttpUrl:
    # user:password@host would be sent as Basic auth and stored/returned in clear; use a secret.
    if url.username or url.password:
        raise ValueError("credentials in the URL are not allowed; use the secret field")
    return url


WebhookUrl = Annotated[HttpUrl, AfterValidator(_no_userinfo)]  # http(s), no userinfo
WebhookSecret = Annotated[str, StringConstraints(min_length=16, max_length=200)]


class NotificationWebhookOut(BaseModel):
    id: int
    name: str
    url: str
    format: str
    has_secret: bool  # the secret itself is never returned
    events: list[str]
    business_project_id: int | None
    project_id: int | None
    enabled: bool
    last_delivery_at: datetime | None
    last_status_code: int | None
    last_error: str | None
    failures: int
    deliveries: int
    created_at: datetime


class NotificationWebhookIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    url: WebhookUrl
    format: WebhookFormat = "json"
    secret: WebhookSecret | None = None
    events: list[WebhookEvent] = Field(min_length=1, max_length=7)
    business_project_id: int | None = None
    project_id: int | None = None  # pinned repo; with business_project_id it must belong to it
    enabled: bool = True


class NotificationWebhookPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    url: WebhookUrl | None = None
    format: WebhookFormat | None = None
    secret: WebhookSecret | Literal[""] | None = None  # "" (or null) removes it
    events: list[WebhookEvent] | None = Field(default=None, min_length=1, max_length=7)
    business_project_id: int | None = None
    project_id: int | None = None
    enabled: bool | None = None


class UserIn(BaseModel):
    full_name: str = Field(min_length=1)
    primary_email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$")
    active: bool = True


class UserPatch(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    # Changing it changes how sign-in by email and ADMIN_EMAILS find the person.
    primary_email: str | None = Field(default=None, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    active: bool | None = None
    manage_all: bool | None = None  # manages every dự án without a grant (below admin)
    is_tester: bool | None = None  # a role (docs/specs/31 §21.0); gives no set since 21 §16
    is_bot: bool | None = None  # docs/specs/21 §18.5: a bot / service account, not a person


class AdminUserOut(UserOut):
    """A person as Admin > Người & Team lists them."""

    manage_all: bool = False
    is_tester: bool = False
    is_bot: bool = False
    is_admin: bool = False  # ADMIN_EMAILS: has every right already, manage_all does nothing


class TeamOut(ORM):
    id: int
    name: str
    parent_id: int | None
    # docs/specs/31 §20.7 (R2): the GitLab group the team follows, its last sync and error.
    gitlab_group_path: str | None = None
    gitlab_sync_at: datetime | None = None
    gitlab_sync_error: str | None = None
    # docs/specs/31 §21.0 (R2): a QA team; its current members hold the "tester" set.
    is_qa: bool = False


class TeamIn(BaseModel):
    name: str = Field(min_length=1)
    parent_id: int | None = None


class TeamPatch(BaseModel):
    is_qa: bool | None = None


class MemberOut(BaseModel):
    user_id: int
    full_name: str | None
    primary_email: str | None
    role: str | None
    joined_at: date
    left_at: date | None
    source: str = "manual"  # "gitlab": added by the GitLab group sync (docs/specs/31 §20.7)


class MemberIn(BaseModel):
    user_id: int
    role: Literal["member", "lead", "manager"] = "member"
    joined_at: date
    left_at: date | None = None


class TeamGitlabIn(BaseModel):
    """docs/specs/31 §20.7: the GitLab group (full path or URL) the team follows; null unlinks."""

    group_path: str | None = Field(default=None, max_length=500)


class TeamSyncPerson(BaseModel):
    user_id: int
    full_name: str | None


class TeamSyncUnmapped(BaseModel):
    gitlab_id: int
    username: str
    name: str | None


class TeamGitlabSyncOut(BaseModel):
    team: TeamOut
    added: list[TeamSyncPerson]
    ended: list[TeamSyncPerson]
    unmapped: list[TeamSyncUnmapped]
    skipped: int
    error: str | None


class AccountOut(ORM):
    id: int
    kind: str
    external_key: str
    display_name: str | None
    user_id: int | None


class AccountLink(BaseModel):
    user_id: int | None  # None unlinks
    # Also give this account's earlier reviews (those without a person) to the person, and
    # rebuild the stored metrics of their periods (app/identity/attribution.py).
    backfill: bool = True


class AccountLinked(AccountOut):
    reviews_attributed: int = 0  # reviews that took the account's (new) person
    periods_queued: int = 0  # stored weeks / months queued for a rebuild


# -- telegram -------------------------------------------------------------------------------------


class TelegramBotOut(ORM):
    id: int
    name: str
    bot_username: str | None
    business_project_id: int
    project_id: int | None
    enabled: bool
    allowed_chat_ids: list[int] | None
    last_update_id: int | None
    last_polled_at: datetime | None
    last_error: str | None  # the token is never returned
    created_at: datetime


class TelegramBotIn(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    token: Annotated[
        str, StringConstraints(strip_whitespace=True, pattern=r"^\d+:[A-Za-z0-9_-]{20,}$")
    ]
    business_project_id: int
    project_id: int | None = None  # pin the bot to one repo of the dự án
    enabled: bool = True
    allowed_chat_ids: list[int] | None = Field(default=None, max_length=50)


class TelegramBotPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    token: (
        Annotated[
            str, StringConstraints(strip_whitespace=True, pattern=r"^\d+:[A-Za-z0-9_-]{20,}$")
        ]
        | None
    ) = None
    project_id: int | None = None
    enabled: bool | None = None
    allowed_chat_ids: list[int] | None = Field(default=None, max_length=50)


class TelegramRequestOut(BaseModel):
    id: int
    chat_id: int
    user_id: int | None
    user_name: str | None
    command: str
    targets: list[dict[str, object]]
    status: str
    created_at: datetime
    notified_at: datetime | None


class TelegramAccountOut(ORM):
    id: int
    external_key: str  # telegram user id
    display_name: str | None


class TelegramLinkCodeOut(BaseModel):
    code: str
    expires_in_s: int


# -- reviews --------------------------------------------------------------------------------------


class FindingOut(ORM):
    id: int
    review_id: int | None
    severity: str
    # Reported critical / high, lowered by a dispute: a close request is still open to it.
    lowered_from_severe: bool = False
    category: str
    rule_id: str | None = None
    file_path: str | None
    line_start: int | None
    line_end: int | None
    title: str | None
    message: str | None
    suggestion: str | None
    code_excerpt: str | None
    confidence: Decimal | None
    status: str | None
    # docs/specs/19 §4.3: the independent verification's verdict on this finding.
    verified: str | None = None
    verification: dict[str, Any] | None = None
    # docs/specs/37 §2: the reach the review declared for it (None before rubric v5).
    exposure: dict[str, Any] | None = None
    # docs/specs/37 §3: the open finding of another review this one repeats.
    duplicate_of: int | None = None
    # docs/specs/22 §4: the component the model placed it in, per criteria set.
    criteria: dict[str, str] | None = None


class BoardFindingOut(FindingOut):
    project: str
    author: str | None
    author_user_id: int | None
    target: str  # "MR !12" or "commit abc12345"
    web_url: str | None
    age_days: int
    # When the change was made (Review.counted_at: the commit's time, an MR's opening): what
    # found_from/found_to filter on (user 2026-11-06: a date column and a date filter).
    committed_at: datetime | None = None
    # docs/specs/36 §4: where the finding stands (open | disputed | close_pending |
    # awaiting_merge | proposed, else its status), its deadline by severity, how many days
    # past it, and whether closing it takes rotating a secret.
    process: str = "open"
    due_at: datetime | None = None
    overdue_days: int = 0
    needs_rotation: bool = False


class ReviewOut(ORM):
    id: int
    target_type: str
    mr_id: int | None
    commit_sha: str | None
    reviewed_sha: str
    author_user_id: int | None
    status: str
    score: Decimal | None
    loc_reviewed: int | None
    summary: str | None
    model: str | None
    # The Claude account that answered (app/review/llm_accounts.py); null before 2026-11-09.
    llm_account: str | None = None
    rubric_version: str | None
    cost_usd: Decimal | None
    error: str | None
    started_at: datetime | None
    finished_at: datetime | None
    # Queued: since when it waits; running: since when it runs; else null (Review.waiting_since).
    waiting_since: datetime | None = None
    # docs/specs/17
    verdict: str | None = None
    risk_score: int | None = None
    intent: dict[str, Any] | None = None
    trigger: str = "webhook"
    requested_by_user_id: int | None = None
    mode: str = "fast"  # docs/specs/18: fast | deep
    deep: dict[str, Any] | None = None
    round: int = 1
    superseded_by: int | None = None
    basis: dict[str, Any] | None = None  # docs/specs/17 §Căn cứ review


class ReviewAuthorAccount(BaseModel):
    """The git / GitLab identity behind a review that has no person yet."""

    id: int  # accounts.id
    kind: str  # git_email (commit) | gitlab_user (MR)
    name: str | None  # git author name / GitLab username
    email: str | None  # the git email (git_email accounts only)
    # The account got a person after this review ran: syncing moves the review to them.
    user: "UserOut | None" = None
    can_link: bool = False  # admin, or a manager of the review's dự án


class ReviewAuthorOut(BaseModel):
    """GET /reviews/{id}/author: what the "Gắn" form needs."""

    account: ReviewAuthorAccount
    candidates: list["UserOut"]  # people this viewer may link the author to
    can_create: bool  # admin, git email known: may create the person from it
    reviews: int  # reviews of this author with no person yet (what a sync moves)


class ReviewAuthorLink(BaseModel):
    user_id: int | None = None
    create: bool = False  # admin: a new person from the author's name and git email
    # Give every review of this author the person and re-score their weeks / months
    # (app/identity/attribution.py); False links only what comes next.
    sync: bool


class ReviewListItem(ReviewOut):
    target: str  # "MR !12" or "commit abc12345"
    project: str | None
    web_url: str | None
    author: "UserOut | None" = None  # whose change was reviewed
    author_account: ReviewAuthorAccount | None = None  # no person: the git / GitLab identity
    # When the change was made (commit time; MR creation for an MR); the list sorts by it.
    changed_at: datetime | None = None
    can_rerun: bool = False  # the viewer manages it and a new run is possible (as ReviewDetail)


class ReviewRound(BaseModel):
    """One earlier/later review of the same target (docs/specs/17 §Lịch sử)."""

    id: int
    round: int
    reviewed_sha: str
    status: str
    score: Decimal | None
    verdict: str | None
    mode: str
    trigger: str
    finished_at: datetime | None
    basis: dict[str, Any] | None = None


class CriteriaScoreOut(BaseModel):
    set_id: int
    set_name: str
    version: int
    is_primary: bool
    score: Decimal
    breakdown: dict[str, Any]


class JiraIssueRef(BaseModel):
    """A Jira issue an MR names (docs/specs/27 §17)."""

    key: str
    title: str | None
    state: str | None  # opened|closed
    type: str | None
    story_points: float | None
    url: str | None
    link: Literal["closes", "mention"]  # closes: key in MR title/branch; mention: description


class MrJiraOut(BaseModel):
    issues: list[JiraIssueRef]
    # Linked issues of another dự án (or a repo without one): key only, no title (§17).
    other_keys: list[str] = []
    missing_keys: list[str]  # keys of registered Jira projects not synced (yet)
    expected: bool  # the task source is Jira: an MR should name its issue


class StaticFindingOut(BaseModel):
    """What Gitleaks / Semgrep found on the change's added lines (docs/specs/07): a hint, not
    counted in the score."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    tool: str
    rule_id: str
    severity: str
    category: str
    file_path: str
    line_start: int
    line_end: int
    title: str
    message: str | None
    code_excerpt: str | None
    confirmed_by_ai: bool


class ReviewDetail(ReviewOut):
    # Whose change it is (user 2026-11-13: shown small beside the commit id): the person, or
    # with none yet the git / GitLab identity of the commit or MR, as in the list.
    author: "UserOut | None" = None
    author_account: ReviewAuthorAccount | None = None
    findings: list[FindingOut]
    # {disputed, closing}: counted findings awaiting a decision; the score is provisional.
    pending_decisions: dict[str, int] | None = None
    static_findings: list[StaticFindingOut] = []
    project: str | None
    # The dự án of the review's repo (None: a repo outside every dự án), for canIn(bp).
    business_project_id: int | None = None
    web_url: str | None
    history: list[ReviewRound] = []  # every review of this MR / commit, oldest first
    can_rerun: bool = False  # a deliberate new round is possible (commit, or MR still open)
    can_oversize: bool = False  # docs/specs/21 §18 review.oversize: past the line limit
    # docs/specs/22 §6: the score under each criteria set, the dự án's primary first.
    criteria_scores: list[CriteriaScoreOut] = []
    # docs/specs/27 §17: an MR review's Jira issues; None for a commit review.
    jira: MrJiraOut | None = None


class RerunIn(BaseModel):
    # force: review a finished head again as a new round (the old one is kept, superseded)
    force: bool = False
    # Review even when the diff is over MAX_REVIEW_LOC ("MR quá lớn"), for this run only.
    ignore_loc_limit: bool = False


class RerunManyIn(BaseModel):
    """Review several results again: done ones as a new round, failed/skipped ones in place."""

    ids: list[int] = Field(min_length=1, max_length=100)


class RerunFailure(BaseModel):
    id: int
    error: str


class RerunManyOut(BaseModel):
    queued: list[int]
    failed: list[RerunFailure]


class RerunnableOut(BaseModel):
    """Reviews matching a filter that the viewer may run again ("chọn tất cả")."""

    ids: list[int]
    done: int  # how many of them are finished (they get a new round)
    truncated: bool  # more matched than one batch takes


# -- review on request (docs/specs/17) ------------------------------------------------------------


class RepoOut(BaseModel):
    id: int
    path_with_namespace: str
    default_branch: str | None
    review_branch: str | None = None
    business_project_id: int | None
    business_project: str | None
    review_enabled: bool


class BranchOut(BaseModel):
    name: str
    default: bool
    last_commit_at: str | None


class CommitRowOut(BaseModel):
    sha: str
    short_sha: str
    web_url: str | None = None  # the commit on GitLab
    title: str
    authored_at: str | None
    author_name: str | None
    author_email: str | None = None  # admins only: to link an unmapped author
    user_id: int | None
    user_name: str | None
    is_merge: bool
    additions: int | None
    deletions: int | None
    review_id: int | None
    review_status: str | None
    review_error: str | None = None  # why it failed or was skipped (whoever may see it)
    score: float | None
    verdict: str | None
    reviewable: bool
    reason: str | None  # why not reviewable
    # Reviewed already (done) and still pickable: picking it runs a new round (a manager's call).
    again: bool = False


class CommitListOut(BaseModel):
    ref: str
    commits: list[CommitRowOut]
    hidden: int  # commits by people outside the caller's scope
    # More commits lie behind this list (it is full, or the read ran out of budget): the
    # same as `next_skip` being set.
    truncated: bool
    batch_max: int  # REVIEW_BATCH_MAX: how many may be queued in one request
    limit: int = 200  # commits listed per repo at most (Admin > Cấu hình review)
    reviewed_hidden: int = 0  # left out by `exclude_reviewed` (reviewed or being reviewed)
    scanned: int = 0  # commits read from GitLab to build the list
    # Set when a filtered read ran out of budget before the window ended: the commit date it
    # got back to. Ending the window there reads the rest.
    read_until: datetime | None = None
    # The commit date of the oldest commit this read looked at (how far back it got).
    read_to: datetime | None = None
    # Set when more commits lie behind this list: `skip` for the request that reads on.
    next_skip: int | None = None


class CommitStatesIn(BaseModel):
    shas: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{40}$")]] = Field(
        min_length=1, max_length=500
    )


class CommitStateOut(BaseModel):
    """The part of a listed commit that changes while its review runs (see CommitRowOut)."""

    sha: str
    review_id: int | None
    review_status: str | None
    review_error: str | None = None
    score: float | None
    verdict: str | None
    reviewable: bool
    reason: str | None
    again: bool = False


class ReviewCommitsIn(BaseModel):
    ref: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    shas: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{7,40}$")]] = Field(
        min_length=1, max_length=200
    )
    # Review commits that have a finished review again, as a new round (managers and admins).
    again: bool = False


class ReviewCommitsOut(BaseModel):
    queued: list[str]
    skipped: list[dict[str, str]]  # {sha, reason}


class RepoProfileOut(BaseModel):
    id: int
    path_with_namespace: str
    business_project_id: int | None
    deep_review: bool
    profile: dict[str, Any] | None
    profile_at: datetime | None
    profile_sha: str | None


# -- metrics --------------------------------------------------------------------------------------


class MetricsOut(ORM):
    period_type: str
    period_start: date
    reviews_count: int | None
    avg_score: Decimal | None
    loc_changed: int | None
    critical: int | None
    high: int | None
    medium: int | None
    low: int | None
    info: int | None
    defect_density: Decimal | None
    mr_count: int | None
    avg_review_time_h: Decimal | None
    avg_mr_size: int | None
    avg_review_rounds: Decimal | None
    build_success_rate: Decimal | None
    fix_rate: Decimal | None
    quality_index: Decimal | None


class MetricsSeries(BaseModel):
    owner: str  # "user:3" / "team:2"
    series: list[MetricsOut]
    delta: dict[str, float | None]  # latest period vs the one before (docs/specs/08 §3)
    team_quality_index: float | None = None
    # [from, to) instants of the latest period, for links to the findings it counts.
    period_range: tuple[datetime, datetime] | None = None
    # docs/specs/10, period=range (e.g. "Hôm nay"): the team over those days, computed now.
    current: MetricsOut | None = None


class LeaderboardRow(MetricsOut):
    user: UserOut
    trend: list[Decimal | None]  # quality index of the last 8 weeks, oldest first (sparkline)
    viewable: bool = True  # the viewer may list this person's findings (not someone who left)


class Hotspots(BaseModel):
    categories: list[dict[str, str | int]]  # [{"category": "testing", "count": 12}]
    files: list[dict[str, str | int]]  # [{"file_path": "app/x.py", "count": 5}]


class CategoryWeek(BaseModel):
    week: date
    category: str
    count: int


class Leaderboard(BaseModel):
    team: TeamOut
    period_type: str
    period_start: date
    team_metrics: MetricsOut | None
    members: list[LeaderboardRow] | None  # None for managers: aggregates only (Phase 0)


# -- per-member evaluation (Thành viên page; app/scoring/evaluation.py) --------------------------


class EvaluationBucket(BaseModel):
    """Reviews of one person / repo / everyone over the range, counted like the score counts."""

    reviews: int = 0
    mrs: int = 0
    commits: int = 0
    loc: int = 0
    repos: int = 0
    avg_score: float | None = None  # LOC-weighted (docs/specs/08 §2)
    min_score: float | None = None
    last_review_at: datetime | None = None
    verdicts: dict[str, int] = {}  # approve / needs_human / fix_required / block
    pass_rate: float | None = None  # % approve among judged reviews
    critical: int = 0
    high: int = 0
    medium: int = 0
    low: int = 0
    info: int = 0
    findings: int = 0
    findings_per_100_loc: float | None = None
    critical_reviews: int = 0  # reviews with at least one counted critical
    high_reviews: int = 0
    critical_rate: float | None = None  # % of the reviews with a critical
    high_rate: float | None = None
    disputed: int = 0  # findings a lead accepted as false positive
    rejected: int = 0  # findings the verification refuted
    needs_attention: bool = False  # any critical, or average below 65


class MemberEvaluationRow(EvaluationBucket):
    user_id: int
    user: UserOut
    teams: list[str] = []  # current teams, by name
    trend: list[float | None]  # LOC-weighted average per week of `weeks`


class EvaluationTotals(EvaluationBucket):
    members: int = 0  # people with at least one review in the range


class MembersEvaluation(BaseModel):
    from_: date = Field(alias="from")
    to: date
    range: tuple[datetime, datetime]  # [lo, hi) instants of `Review.counted_at`, for list links
    weeks: list[date]
    totals: EvaluationTotals
    members: list[MemberEvaluationRow]
    model_config = ConfigDict(populate_by_name=True)


class RepoEvaluationRow(EvaluationBucket):
    project_id: int | None
    path: str | None


class MemberEvaluationDetail(BaseModel):
    user: UserOut
    from_: date = Field(alias="from")
    to: date
    range: tuple[datetime, datetime]
    summary: EvaluationBucket
    by_repo: list[RepoEvaluationRow]
    categories: list[dict[str, str | int]]  # [{"category": "testing", "count": 12}], most first
    weeks: list[date]
    trend: list[float | None]
    trend_reviews: list[int]
    model_config = ConfigDict(populate_by_name=True)


# -- reviews in progress (docs/specs/17 §Tiến trình) ---------------------------------------------


class ActivityItem(BaseModel):
    state: Literal["running", "queued", "ended"]
    review_id: int | None = None  # running only; the page exists once the review ends
    # "knowledge": a review-knowledge build of the repo (docs/specs/19), shown in the same panel
    kind: Literal["mr", "commit", "knowledge"]
    project_id: int
    project: str
    ref: str  # MR iid, commit sha, or the branch the knowledge was built from
    sha: str
    title: str
    author: str | None = None
    author_user_id: int | None = None
    requested_by: str | None = None
    trigger: str
    round: int = 1
    started_at: datetime | None = None
    enqueued_at: datetime | None = None
    # review: start | diff | checkout | llm | agent | verify | save
    # knowledge build: docs | compile | probe | save
    stage: str | None = None
    detail: str = ""
    stage_at: datetime | None = None
    loc: int | None = None
    files: int | None = None
    web_url: str | None = None
    status: str | None = None  # ended: done | failed | skipped; None = the job crashed
    error: str | None = None  # ended: why it failed or was skipped, one line
    ended_at: datetime | None = None


class ActivityOut(BaseModel):
    running: list[ActivityItem]
    queued: list[ActivityItem]  # the first ones you may see
    queued_total: int  # all waiting review jobs you may see
    recent: list[ActivityItem] = []  # ended in the last 15 minutes, newest first
    hidden: int  # running or waiting reviews of people outside your scope (count only)


# -- Claude subscription token set from the Admin screen (outside the spec; see PROGRESS.md) ----


class LlmTokenIn(BaseModel):
    # Only a subscription token (`claude setup-token`); an API key stays in LLM_API_KEY.
    token: Annotated[
        str, StringConstraints(strip_whitespace=True, pattern=r"^sk-ant-oat\d*-[A-Za-z0-9_-]{20,}$")
    ]


class LlmTokenOut(BaseModel):
    # What reviews use now: stored (dashboard) > env_oauth > env_api_key > none.
    active: Literal["stored", "env_oauth", "env_api_key", "none"]
    token_hint: str | None  # masked, never the token
    stored: bool
    stored_source: str | None = None  # login | paste
    stored_by: str | None = None  # the admin's name
    stored_at: datetime | None = None
    login_supported: bool  # whether "Đăng nhập Claude" can run on this host


class LlmLoginOut(BaseModel):
    login_id: str
    url: str
    expires_in_s: int


class LlmLoginCodeIn(BaseModel):
    # The code claude.ai shows after sign-in ("<code>#<state>").
    code: Annotated[
        str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_#.\-]{8,512}$")
    ]
    # Several accounts (app/review/llm_accounts.py): the account this login renews, or the
    # name of a new one; neither renews the default (or creates it when there is none).
    account_id: int | None = None
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] | None = None


# A subscription token (`claude setup-token`) or, as a backup, an API key.
ClaudeToken = Annotated[
    str,
    StringConstraints(strip_whitespace=True, pattern=r"^sk-ant-(?:oat|api)\d*-[A-Za-z0-9_-]{20,}$"),
]
AccountLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class LlmAccountIn(BaseModel):
    label: AccountLabel
    token: ClaudeToken


class LlmAccountTokenIn(BaseModel):
    token: ClaudeToken


class LlmAccountPatch(BaseModel):
    label: AccountLabel | None = None
    enabled: bool | None = None
    # Only true: the default is moved, never removed (removing it promotes the next one).
    is_default: Literal[True] | None = None


class LlmAccountOrderIn(BaseModel):
    ids: list[int] = Field(max_length=50)


class LlmAccountOut(BaseModel):
    id: int
    label: str
    token_hint: str | None
    source: str
    set_by: int | None
    set_by_name: str | None = None
    is_default: bool
    position: int
    enabled: bool
    # ok | quota (usage limit) | auth (login failed) | model (plan lacks the review model)
    state: str
    usable: bool  # a call now would try it
    retry_at: datetime | None
    failures: int
    last_error: str | None
    blocked_model: str | None
    last_used_at: datetime | None
    last_ok_at: datetime | None
    last_failed_at: datetime | None
    updated_at: datetime | None


class LlmAccountsOut(BaseModel):
    accounts: list[LlmAccountOut]
    # The account the next call uses: a stored one (id), the environment's token (env) or the
    # CLI's own login (cli); null when every account waits.
    active_id: int | None
    active_label: str | None
    model: str  # pinned on every call, whichever account answers
    retry_min: int  # Admin > Cấu hình llm_account_retry_min
    env_token_hint: str | None  # the environment's token, the last backup
    login_supported: bool


# -- review settings edited on the Admin screen (outside the spec; see PROGRESS.md) --------------


class ReviewSettingOut(BaseModel):
    key: str
    env: str  # the environment variable it overrides
    kind: str  # int | model | url | bool
    value: bool | int | float | str  # what reviews use now
    default: bool | int | float | str  # from the environment (or the built-in default)
    overridden: bool
    minimum: int | None = None  # int settings only
    maximum: int | None = None


class ReviewSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None = back to the environment default; app/admin_settings.clean checks the values.
    max_review_loc: Annotated[int, Field(ge=1, le=1_000_000, strict=True)] | None = None
    review_agent_min_loc: Annotated[int, Field(strict=True)] | None = None
    llm_model: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    public_url: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    claude_file_chars: Annotated[int, Field(strict=True)] | None = None
    fast_guidance_chars: Annotated[int, Field(strict=True)] | None = None
    deep_instructions_chars: Annotated[int, Field(strict=True)] | None = None
    command_timeout_min: Annotated[int, Field(strict=True)] | None = None
    command_max_turns: Annotated[int, Field(strict=True)] | None = None
    command_max_budget_usd: Annotated[int, Field(strict=True)] | None = None
    command_clone_depth: Annotated[int, Field(strict=True)] | None = None
    command_max_output_mb: Annotated[int, Field(strict=True)] | None = None
    command_file_ttl_hours: Annotated[int, Field(strict=True)] | None = None
    monthly_llm_budget_usd: Annotated[int, Field(strict=True)] | None = None
    auto_close_findings: Annotated[bool, Field(strict=True)] | None = None
    auto_close_days: Annotated[int, Field(strict=True)] | None = None
    review_commits_list_max: Annotated[int, Field(strict=True)] | None = None
    llm_auto_resume: Annotated[bool, Field(strict=True)] | None = None
    llm_probe_interval_min: Annotated[int, Field(strict=True)] | None = None
    close_requests_per_day: Annotated[int, Field(strict=True)] | None = None
    mcp_reviews_per_day: Annotated[int, Field(strict=True)] | None = None
    llm_account_retry_min: Annotated[int, Field(strict=True)] | None = None
    long_tx_alert_s: Annotated[int, Field(strict=True)] | None = None


class CloseQuotaOut(BaseModel):
    """A person's close-request limit (user 2026-11-06): their own number (None: the default),
    the default, the one that applies, and what they sent in the last 24 hours."""

    user_id: int
    own: int | None
    default: int
    limit: int
    used_24h: int


class CloseQuotaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None: back to the default of Admin > Cấu hình; 0: this person may send none.
    own: Annotated[int, Field(ge=0, le=1000, strict=True)] | None


class LiveEvent(BaseModel):
    """One action of the deep pass (app/review/live.py): no file contents, no model prose."""

    kind: str  # start | thinking | tool | answer | end
    turn: int = 0
    at: float | None = None  # unix seconds
    tool: str | None = None
    target: str | None = None  # Read: path; Grep/Glob: pattern
    path: str | None = None
    glob: str | None = None
    lines: int | None = None
    model: str | None = None
    ok: bool | None = None
    turns: int | None = None


class LiveReviewOut(BaseModel):
    review_id: int
    running: bool
    events: list[LiveEvent]


# -- the dự án's shared .claude repo (outside the spec; see PROGRESS.md) --------------------------


class ClaudeRepoIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    connection_id: int
    # GitLab full path, e.g. "omicrm/claude-config"; a pasted repo link or clone URL is accepted
    # and reduced to the path.
    path: Annotated[str, StringConstraints(strip_whitespace=True, max_length=512)]
    ref: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
    # Extra globs relative to the .claude folder (comma or newline separated).
    include: str | None = Field(default=None, max_length=2000)
    # From a pasted folder link (…/-/tree/dev/.claude): the words after /-/tree/, which hold
    # the branch and the folder; the router tells them apart by asking GitLab.
    tree: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode="before")
    @classmethod
    def _tree_of_link(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("path"), str):
            return {**data, "tree": gitlab_tree_words(data["path"])}
        return data

    @field_validator("path")
    @classmethod
    def _repo_path(cls, value: str) -> str:
        return gitlab_repo_path(value)


GITLAB_PATH_RE = re.compile(r"[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)+")


def gitlab_repo_path(value: str) -> str:
    """ "group/sub/repo" from what an admin pastes: the path itself, the repo's web link (also a
    deeper one such as …/-/tree/main), or an https / ssh clone URL."""
    text = value.strip()
    text = re.sub(r"^[a-z][a-z0-9+.-]*://[^/]+", "", text, flags=re.IGNORECASE)  # https://host
    text = re.sub(r"^[^@/\s]+@[^:/\s]+:", "", text)  # git@host:
    text = text.split("/-/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    text = text.strip("/").removesuffix(".git")
    if not GITLAB_PATH_RE.fullmatch(text):
        raise ValueError("cần dạng nhóm/repo hoặc link repo GitLab, ví dụ omicrm/claude-config")
    return text


def gitlab_tree_words(value: str) -> list[str]:
    """["dev", ".claude"] from a link like …/-/tree/dev/.claude?ref_type=heads (also /-/blob/);
    [] for anything else. A branch may itself contain "/", so the split is left to GitLab."""
    match = re.search(r"/-/(?:tree|blob)/([^?#\s]+)", value)
    if not match:
        return []
    return [unquote(w) for w in match.group(1).strip("/").split("/") if w]


class ClaudeRepoPreviewOut(BaseModel):
    info: dict[str, Any]  # repo, ref, sha, files, status (used | error | other_connection)
    # path (relative to .claude), kind, name, description, chars, clipped, procedure, why
    loaded: list[dict[str, Any]]  # quoted in every deep review
    not_loaded: list[dict[str, Any]]  # same + reason (by_commit | paths): chosen per commit


# -- wiping this server's data from the Admin screen (outside the spec; see PROGRESS.md) --------


class PurgeScopeOut(BaseModel):
    scope: Literal["reviews", "collected", "all", "people"]
    confirm: str  # what the admin must type
    tables: list[str]  # deleted, in order


class PurgeInfoOut(BaseModel):
    scopes: list[PurgeScopeOut]
    counts: dict[str, int]  # rows per table now


class PurgeIn(BaseModel):
    scope: Literal["reviews", "collected", "all", "people"]
    confirm: str = Field(min_length=1, max_length=100)


class PurgeOut(BaseModel):
    scope: Literal["reviews", "collected", "all", "people"]
    rows: dict[str, int]  # deleted rows per table
    # False when the metrics re-aggregation could not be queued (Redis down).
    recompute_queued: bool


# -- GitLab members -> CodePulse people (outside the spec; see PROGRESS.md) ------------------------


class GitLabMemberOut(BaseModel):
    gitlab_id: int
    username: str
    name: str | None
    state: str
    access: str  # guest | reporter | developer | maintainer | owner
    email: str | None  # public (or visible to the token); used to suggest a match
    web_url: str | None = None  # the GitLab profile page: to check it is the right member
    repos: list[str]
    connection_id: int  # sent back on import: the GitLab the user is read back from
    # linked: already a person's; link: firm match; review: weak hint (same name), not
    # preselected; create: no match; skip: bot, blocked or deactivated
    action: Literal["linked", "link", "review", "create", "skip"]
    user_id: int | None  # the linked or suggested person
    # same_email | username_domain | commit_noreply | commit_email | same_name | bot | <state>
    reason: str | None


class GitLabMembersOut(BaseModel):
    repos: int  # repos listed
    truncated: bool  # more than 200 repos or 1000 members: the list is not complete
    members: list[GitLabMemberOut]
    # Repos GitLab did not list (the others are): {repo, reason, message}
    failed: list[dict[str, str]] = []
    emails_skipped: bool = False  # public emails not all looked up (time budget)


class GitLabMemberChoice(BaseModel):
    """What the admin confirmed; the username and state are read back from GitLab."""

    gitlab_id: int = Field(gt=0)
    connection_id: int
    action: Literal["link", "create", "skip"]
    user_id: int | None = None  # link
    full_name: str | None = Field(default=None, max_length=255)  # create
    email: str | None = Field(default=None, pattern=r"^$|^[^@\s]+@[^@\s]+$", max_length=255)
    move: bool = False  # take the account from the person it is linked to
    # Repos the listing saw them in: asked for the member when GET /users/:id is closed.
    repos: list[str] = Field(default_factory=list, max_length=200)


class GitLabMembersImport(BaseModel):
    members: list[GitLabMemberChoice] = Field(min_length=1, max_length=1000)
    # Also give this account's earlier reviews (those without a person) to the person, and
    # rebuild the stored metrics of their periods (app/identity/attribution.py).
    backfill: bool = True

    @model_validator(mode="after")
    def _once_each(self) -> "GitLabMembersImport":
        ids = [m.gitlab_id for m in self.members]
        if len(ids) != len(set(ids)):
            raise ValueError("each GitLab member may appear once")
        return self


class GitLabMembersImported(BaseModel):
    created: int
    linked: int
    skipped: int
    emails_linked: int  # commit emails tied to the people afterwards
    reviews_attributed: int = 0
    periods_queued: int = 0


class AuthorLinkIn(BaseModel):
    """A commit author (git email) to an existing person, or to a new one."""

    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+$", max_length=255)
    name: str | None = Field(default=None, max_length=255)
    user_id: int | None = None
    create: bool = False  # True: a new person named `name`, with `email` as primary email
    # Also give this account's earlier reviews (those without a person) to the person, and
    # rebuild the stored metrics of their periods (app/identity/attribution.py).
    backfill: bool = True
