"""Application settings, read from environment variables (see docs/specs/13_DEPLOYMENT_OPS.md)."""

import os
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, Field, PostgresDsn, RedisDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

CommaList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    # CODEPULSE_ENV_FILE="" disables the file (tests); environment variables always win.
    model_config = SettingsConfigDict(
        env_file=os.environ.get("CODEPULSE_ENV_FILE", ".env") or None, extra="ignore"
    )

    database_url: PostgresDsn
    redis_url: RedisDsn
    app_encryption_key: SecretStr
    app_base_url: str = "http://localhost:8000"

    llm_provider: Literal["claude_code", "anthropic", "openai", "ollama"] = "claude_code"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    # Claude subscription session for LLM_PROVIDER=claude_code (`claude setup-token`); wins over
    # LLM_API_KEY, which stays for an Anthropic API key.
    claude_code_oauth_token: SecretStr = SecretStr("")
    claude_code_bin: str = "claude"
    monthly_llm_budget_usd: float = Field(default=200, ge=0)
    # Closing critical/high findings a later change fixed (app/review/resolve.py): off unless
    # turned on; each review then checks the repo's open ones of the last AUTO_CLOSE_DAYS days
    # (0 = not set; turning it on needs a value). Both editable on the Admin screen.
    auto_close_findings: bool = False
    auto_close_days: int = Field(default=0, ge=0, le=90)
    # Close requests (web and MCP) one person may send in 24 hours, unless an admin set their
    # own (users.close_requests_per_day); Admin > Cấu hình overrides it.
    close_requests_per_day: int = Field(default=20, ge=1, le=1000)
    # docs/specs/26 §22: reviews one person may ask for through MCP in 24 hours (each one
    # spends LLM budget); Admin > Cấu hình overrides it.
    mcp_reviews_per_day: int = Field(default=30, ge=1, le=1000)
    max_review_loc: int = Field(default=1500, gt=0)
    max_tokens_per_chunk: int = Field(default=12000, gt=0)
    # How much of the .claude configuration (rules, skills, agents, CLAUDE.md, review commands)
    # reaches the model: per file, and in total for the first pass and the deep pass. Also
    # editable on Admin > Cài đặt review (app/admin_settings.py).
    claude_file_chars: int = Field(default=60_000, ge=2_000, le=500_000)
    fast_guidance_chars: int = Field(default=120_000, ge=5_000, le=1_000_000)
    deep_instructions_chars: int = Field(default=300_000, ge=10_000, le=2_000_000)
    # 0.4 since rubric v3, which asks for honest confidence instead of hedged severity.
    min_confidence: float = Field(default=0.4, ge=0, le=1)
    # JSON, e.g. {"critical": 25, "high": 10, "medium": 4, "low": 1, "info": 0}; empty = rubric's.
    scoring_weights: dict[str, float] | None = None
    min_sample: int = Field(default=3, ge=1)

    backfill_days: int = Field(default=90, ge=0)
    sync_interval_min: int = Field(default=30, gt=0)
    # app/dbwatch.py: a database transaction open longer than this many seconds rings the
    # admins' bell (0 = off); editable on Admin > Hệ thống.
    long_tx_alert_s: int = Field(default=120, ge=0, le=86_400)
    ignore_paths: CommaList = [
        "*.lock",
        "dist/**",
        "vendor/**",
        "*.min.js",
        "**/generated/**",
        # docs/specs/25 §4.3: generated code and lockfiles are no one's output.
        "**/openapi/**",
        "*.generated.*",
        "package-lock.json",
        "go.sum",
    ]
    sensitive_paths: CommaList = ["**/secrets/**", ".env*", "*.pem", "*.key"]
    allowed_email_domains: CommaList = []

    report_tz: str = "Asia/Ho_Chi_Minh"

    # Dashboard sign-in: GitLab as OAuth/OIDC provider (Phase 0 decision).
    dashboard_url: str = "http://localhost:3000"
    gitlab_oauth_url: str = ""  # e.g. https://gitlab.company.vn
    gitlab_oauth_client_id: str = ""
    gitlab_oauth_client_secret: SecretStr = SecretStr("")
    session_secret: SecretStr = SecretStr("")  # signs session tokens; required for the API
    session_ttl_hours: int = Field(default=12, gt=0)
    admin_emails: CommaList = []
    # Optional allowlist for the webhook source (GitLab's IPs / CIDRs); empty = any address.
    webhook_allowed_ips: CommaList = []
    # Bearer token Prometheus must send to /metrics; empty = open (keep it on the internal network).
    metrics_token: SecretStr = SecretStr("")
    smtp_url: SecretStr = SecretStr("")  # smtp[s]://user:password@host:port
    smtp_from: str = "codepulse@company.vn"
    slack_webhook_url: SecretStr = SecretStr("")  # default team channel when none is configured
    # Per team (by name): {"Backend": {"slack": "https://hooks...", "teams": "https://...",
    # "emails": ["x@company.vn"]}}. Leads and managers are emailed automatically.
    report_channels: dict[str, dict[str, Any]] = {}
    retention_days: int = Field(default=365, gt=0)
    # Evidence packs (docs/specs/20 §11): notes and items go after this many months.
    evidence_retention_months: int = Field(default=24, ge=3, le=120)

    # Telegram bots (configured per dự án in Admin; tokens live in the DB, encrypted).
    telegram_api_base: str = "https://api.telegram.org"
    telegram_poll_interval_s: int = Field(default=5, ge=2, le=120)
    # Review/sync commands one person may send per 10 minutes (a guard, not a quota).
    telegram_commands_per_10min: int = Field(default=20, ge=1)
    # Commits one "today" / "open" command may queue (LLM budget guard).
    telegram_max_targets: int = Field(default=20, ge=1, le=200)
    # How long the download link of an MR's analysis (Telegram result message) stays valid;
    # anyone holding the link may download it until then (app/telegram/mr_report.py).
    telegram_report_link_hours: int = Field(default=24, ge=1, le=168)

    # Review flow v2 (docs/specs/19 §4, §8): the main pass runs with read-only tools inside a
    # copy of the repository (REVIEW_AGENT); below REVIEW_AGENT_MIN_LOC only the no-tool pass
    # runs. The DEEP_REVIEW* names of docs/specs/18 still work as aliases.
    # docs/specs/07 (user 2026-11-12): Gitleaks / Semgrep on the changed lines as review
    # hints, when installed on the worker. SEMGREP_CONFIG: a registry ruleset (needs the
    # worker to reach semgrep.dev) or a path to local rules.
    static_analysis: bool = True
    semgrep_config: str = "p/default"
    static_timeout_s: int = Field(default=120, ge=10, le=900)
    # Static runs at once over every worker of this Redis (app/static_analysis/slots.py): each
    # is ~0.5 GB and up; twelve workers starting ten at once ran a 7.5 GB host out of memory
    # (2026-12-01). 0: no limit.
    static_max_parallel: int = Field(default=2, ge=0, le=64)
    # docs/specs/30 §9: the GỢI Ý KIỂM THỬ block when source changes come without tests.
    review_test_hint: bool = True
    review_agent: bool = Field(
        default=True, validation_alias=AliasChoices("REVIEW_AGENT", "DEEP_REVIEW")
    )
    review_agent_min_loc: int = Field(
        default=20,
        ge=0,
        validation_alias=AliasChoices("REVIEW_AGENT_MIN_LOC", "DEEP_REVIEW_MIN_LOC"),
    )
    review_max_turns: int = Field(
        default=40,
        ge=5,
        le=200,
        validation_alias=AliasChoices("REVIEW_MAX_TURNS", "DEEP_REVIEW_MAX_TURNS"),
    )
    review_timeout_s: int = Field(
        default=480,
        ge=60,
        le=3600,
        validation_alias=AliasChoices("REVIEW_TIMEOUT_S", "DEEP_REVIEW_TIMEOUT_S"),
    )
    review_chunk_tokens: int = Field(default=60_000, ge=4_000)  # chunk only above this
    deep_review_max_archive_mb: int = Field(default=300, ge=10, le=5000)
    # [2] Independent verification of findings (docs/specs/19 §4.3).
    verify: bool = True
    verify_max_findings: int = Field(default=12, ge=0, le=100)
    verify_max_turns: int = Field(default=15, ge=1, le=100)
    # An unverified finding is scored only from this confidence (docs/specs/19 §4.4).
    verify_min_confidence_unverified: float = Field(default=0.7, ge=0, le=1)
    profile_ttl_days: int = Field(default=7, ge=1, le=90)

    # Review knowledge (docs/specs/19 §8): the code probe's turns and timeout, the cost cap of
    # one build, and how many tokens of the compiled premises one review prompt may hold.
    knowledge_max_turns: int = Field(default=40, ge=5, le=200)
    knowledge_timeout_s: int = Field(default=300, ge=30, le=3600)
    # One compile call reads up to 400k chars and writes a large JSON: far longer than a
    # review call. Retried once (a compile is paid work).
    knowledge_compile_timeout_s: int = Field(default=900, ge=60, le=3600)
    knowledge_max_cost_usd: float = Field(default=5.0, ge=0)
    knowledge_tokens: int = Field(default=12000, ge=1000, le=100_000)

    # Running a repo's `.claude/commands` from the dashboard (outside the spec, requested by the
    # user 2026-10-30; app/commands). The run folders live under COMMAND_RUNS_DIR, a volume the
    # api and the command worker share. The limits are also editable on Admin > Chạy command.
    # The off switch: False hides the tab, answers 404 on every /admin/command(-run)s route and
    # fails runs still queued: an .env change and a restart of api + command-worker, no new code.
    command_runs_enabled: bool = True
    command_runs_dir: str = "/tmp/codepulse-runs"  # noqa: S108 - a mounted volume, see compose
    git_bin: str = "git"
    # Where the CLI runs a command: "docker" = a throwaway container per run, created by the
    # command gate (app/commands/container.py, gate.py); "local" = in
    # the worker itself, only where nothing secret lives next to it (a laptop, tests).
    command_sandbox: Literal["docker", "local"] = "docker"
    # The command gate's unix socket (app/commands/gate.py; the image, network and limits of
    # the containers are the gate's own settings), and what one container may write.
    command_gate_socket: str = "/run/codepulse-gate/gate.sock"
    command_disk_mb: int = Field(default=5120, ge=100, le=1_000_000)
    command_timeout_min: int = Field(default=30, ge=1, le=720)
    command_max_turns: int = Field(default=100, ge=1, le=1000)
    command_max_budget_usd: int = Field(default=5, ge=1, le=1000)
    command_clone_depth: int = Field(default=50, ge=0, le=1_000_000)  # 0 = whole history
    command_max_output_mb: int = Field(default=200, ge=1, le=4096)
    command_file_ttl_hours: int = Field(default=24, ge=1, le=720)

    # Dashboard "Yêu cầu review": commits listed per request, and queued per request.
    review_commits_list_max: int = Field(default=200, ge=20, le=2000)
    review_batch_max: int = Field(default=50, ge=1, le=200)
    # Review lanes per tier (app/workers/queues.py): one per dự án while there are no more dự án
    # than this; workers take the lanes in turn so one dự án's bulk run never holds up another.
    # The API and every worker must use the same value.
    review_lanes: int = Field(default=16, ge=1, le=256)

    # Avatars uploaded in Admin > Người & Team: one file per person in this folder (a volume in
    # Docker), at most this many KB, PNG / JPEG / WebP only.
    avatar_dir: str = "data/avatars"
    avatar_max_kb: int = Field(default=1024, ge=16, le=10_240)

    # Engineering Insights (docs/specs/20 §4, §7): fewer merged MRs than this hide medians;
    # a repo synced longer ago than this makes the numbers "low" confidence.
    insights_min_sample: int = Field(default=5, ge=1, le=1000)
    insights_stale_sync_hours: int = Field(default=48, ge=1, le=24 * 30)
    # Knowledge risk (§4.9): trailing window, module = first N directories, the churn share
    # the fewest authors must reach, and the commits a module needs before it is flagged.
    knowledge_window_days: int = Field(default=180, ge=7, le=730)
    knowledge_module_depth: int = Field(default=2, ge=1, le=6)
    knowledge_bus_threshold: float = Field(default=0.5, gt=0, le=1)
    knowledge_min_commits: int = Field(default=10, ge=1, le=10_000)
    # §4.9b: knowledge fades (half-life) and bulk commits (imports, renames, formatting)
    # past knowledge_bulk_files files weigh less the larger they are (bulk^2/n touches).
    knowledge_half_life_days: int = Field(default=90, ge=7, le=3650)
    knowledge_bulk_files: int = Field(default=100, ge=5, le=100_000)
    # Incidents (docs/specs/20 §5.3, D3): GitLab issues of type incident, or with one of
    # these labels.
    incident_labels: CommaList = ["incident"]
    # Jira Data Center as the DPI task source (docs/specs/27 §2); no base URL: off. The token is
    # a read-only service account's PAT, or its password with JIRA_AUTH_TYPE=basic (Jira older
    # than 8.14 has no PAT) and JIRA_USERNAME.
    jira_base_url: str = ""
    jira_token: SecretStr = SecretStr("")
    jira_auth_type: Literal["pat", "basic"] = "pat"
    jira_username: str = ""
    jira_ca_bundle: str = ""  # an internal CA's PEM file; empty: the system's
    jira_sync_interval_min: int = Field(default=15, ge=1, le=1440)
    jira_backfill_days: int = Field(default=180, ge=1, le=3650)
    jira_timeout_s: float = Field(default=20.0, gt=0, le=300)
    # docs/specs/30 §15 G3: the only Jira writes allowed besides transitions are creating a bug
    # from a failed test result; off by default (the token then needs "Create issues"). The
    # value saved on Admin > Jira > Kết nối (`write_enabled`) wins.
    jira_write_enabled: bool = False
    # DPI (docs/specs/25 §4.3): accounts matching this are bots, never counted.
    bot_account_pattern: str = r"(^|[-_.])bot([-_.@]|$)|renovate|dependabot|codepulse|gitlab-ci"
    # Review again once the LLM works again (app/review/llm_recovery.py): the switch, and how
    # often a down LLM is probed.
    llm_auto_resume: bool = False
    llm_probe_interval_min: int = Field(default=30, ge=5, le=240)

    # The nightly re-scan of open critical/high findings (docs/specs/36 §4): how many findings
    # one night looks at (GitLab only, free), how many of those may go to the model (0: the free
    # step only), and after how many days a finding is looked at again.
    rescan_enabled: bool = True
    # docs/specs/37 §2: apply the exposure ladder to what the model declared (false: the model
    # still declares it, the severity stays as the model judged).
    exposure_rules: bool = True
    rescan_max_findings: int = Field(default=200, ge=0, le=5000)
    rescan_max_ai: int = Field(default=10, ge=0, le=500)
    rescan_every_days: int = Field(default=7, ge=1, le=90)

    # Deadlines of open findings on the Critical Board (docs/specs/36 §4, user 2026-12-24):
    # days from the change, per severity (a dự án may set its own), and how many days before
    # the deadline the author is reminded.
    finding_due_days_critical: int = Field(default=7, ge=1, le=365)
    finding_due_days_high: int = Field(default=30, ge=1, le=365)
    finding_due_soon_days: int = Field(default=2, ge=0, le=30)
    finding_due_reminders: bool = True
    # Several Claude accounts (app/review/llm_accounts.py): an account that hit its usage limit
    # without saying when it resets is tried again after this many minutes, doubling on every
    # further failure up to 8x; a failed login waits 8x.
    llm_account_retry_min: int = Field(default=15, ge=5, le=240)
    # Tri thức Stetho (docs/specs/28 §2): intranet hosts (comma separated, subdomains included)
    # whose private addresses a "Thêm từ link" may fetch from; other private addresses refused.
    assistant_url_hosts: str = ""
    # DocStudio (docs/specs/35 §10): a Figma personal access token (read only, file content),
    # of an account that sees only designs anyone using DocStudio may read. Empty: no Figma links.
    figma_token: SecretStr = SecretStr("")
    # Use the LLM to label review comments for D1 (§4.5); off: the keyword rule only.
    dpi_classify_comments: bool = True

    @field_validator(
        "ignore_paths",
        "sensitive_paths",
        "allowed_email_domains",
        "admin_emails",
        "webhook_allowed_ips",
        "incident_labels",
        mode="before",
    )
    @classmethod
    def _split_commas(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
