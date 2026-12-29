import hmac
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from redis import Redis
from sqlalchemy import Engine
from starlette.routing import Route

from app import dblabel, health
from app.admin_settings import monthly_budget_usd
from app.api import auth
from app.api.routers import (
    activity,
    admin,
    assistant,
    assistant_docs,
    audit_log,
    claude_repo,
    closures,
    commands,
    commits,
    criteria,
    criteria_rescore,
    disputes,
    doc_drafts,
    docstudio,
    docstudio_assist,
    docstudio_changes,
    docstudio_library,
    docstudio_overview,
    docstudio_preview,
    docstudio_review,
    docstudio_sources,
    docstudio_trash,
    dpi,
    evaluation,
    evidence,
    feedback,
    inbox,
    insights,
    jira,
    jira_tasks,
    knowledge,
    knowledge_stats,
    llm,
    mcp_report,
    member_report,
    members,
    metrics,
    notifications,
    overview,
    permissions,
    presence,
    project_docs,
    project_permissions,
    purge,
    review_reports,
    reviews,
    risks,
    rule_files,
    settings,
    stetho_history,
    task_automation,
    task_criteria,
    task_dod_gaps,
    task_health,
    task_live,
    task_nlfilter,
    task_planning,
    task_search,
    task_switchover,
    task_templates,
    task_timeline,
    tasks,
    team_report,
    telegram,
    test_ai,
    test_approval,
    test_audit,
    test_baselines,
    test_bdd,
    test_board,
    test_bugs,
    test_bulk,
    test_ci,
    test_fields,
    test_imports,
    test_links,
    test_reports,
    test_runs,
    test_status,
    testcase_api_docs,
    testcases,
    tokens,
    usage,
)
from app.collector.gitlab.client import GitLabError
from app.config import get_settings
from app.db import get_engine, get_redis, get_sessionmaker
from app.logging import configure_logging, request_id_var
from app.mcp.server import mcp_http
from app.monitoring import CodePulseCollector
from app.usage import UsageContext
from app.webhook.github import router as github_webhook_router
from app.webhook.router import router as webhook_router


def _settings_ok() -> bool:
    try:
        get_settings()
    except Exception:  # missing env at import time (tooling); requests will fail loudly later
        return False
    return True


configure_logging()
# Replaced by the access line below, which is written while request_id is still set.
logging.getLogger("uvicorn.access").disabled = True
access_log = logging.getLogger("codepulse.access")

_HTTPS = _settings_ok() and get_settings().app_base_url.startswith("https://")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # docs/specs/26: the MCP server's session manager (its task group) lives with the app.
    async with mcp_http.lifespan():
        yield


dblabel.set_process("api")
app = FastAPI(title="CodePulse", version="0.1.0", lifespan=lifespan)
# docs/specs/26: MCP for Claude Code (Streamable HTTP, personal access tokens only).
app.router.routes.append(Route("/mcp", endpoint=mcp_http, include_in_schema=False))
app.include_router(webhook_router, prefix="/api/v1")
app.include_router(github_webhook_router, prefix="/api/v1")
for api_router in (
    auth.router,
    admin.router,
    llm.router,
    reviews.router,
    review_reports.router,
    activity.router,
    metrics.router,
    disputes.router,
    telegram.router,
    overview.router,
    notifications.router,
    commits.router,
    settings.router,
    claude_repo.router,
    commands.router,
    purge.router,
    members.router,
    knowledge.router,
    knowledge_stats.router,
    evaluation.router,
    team_report.router,
    member_report.router,
    assistant.router,
    assistant_docs.router,
    stetho_history.router,
    closures.router,
    risks.router,
    insights.router,
    evidence.router,
    criteria.router,
    criteria_rescore.router,
    permissions.router,
    project_permissions.router,
    inbox.router,
    dpi.router,
    jira.router,
    jira_tasks.router,
    tokens.router,
    mcp_report.router,
    rule_files.router,
    # Before project_docs: /docs/drafts must not be read as /docs/{doc_id}.
    doc_drafts.router,
    project_docs.router,
    docstudio.router,
    docstudio_sources.router,
    docstudio_changes.router,
    docstudio_library.router,
    docstudio_assist.router,
    docstudio_preview.router,
    docstudio_overview.router,
    docstudio_trash.router,
    docstudio_review.router,
    test_ai.router,
    # Before testcases: /testcases/runs, /testcases/people... are not a case id.
    testcase_api_docs.router,
    test_ci.router,
    test_links.router,
    test_bugs.router,  # before test_runs and testcases: /testcases/bugs is not a case id
    test_status.router,  # before test_runs and testcases: /testcases/statuses, /attachments
    test_reports.router,  # before test_runs and testcases: /testcases/reports, /report-schedules
    # §15.8-§15.10, before testcases: /testcases/fields, /testcases/bulk..., /testcases/replace
    test_fields.router,
    test_board.router,
    test_bulk.router,
    test_imports.router,
    test_approval.router,
    # §15.12-§15.14, before testcases: /testcases/baselines, /audit, /import/feature...
    test_baselines.router,
    test_audit.router,
    audit_log.router,  # docs/specs/21 §14
    test_bdd.router,
    test_runs.router,
    testcases.router,
    task_health.router,  # docs/specs/31 §19.5, before tasks: /tasks/overview is not a key
    task_templates.router,  # §20.4 /tasks/templates, /tasks/adoption, before tasks
    task_nlfilter.router,  # §19.8 POST /tasks/nl-filter, before tasks
    task_search.router,  # §21.4 /tasks/search*, before tasks: not a task key
    task_automation.router,  # docs/specs/31 §19.7, before tasks: not a task key
    task_timeline.router,  # docs/specs/31 §20.1 /tasks/{key}/timeline
    task_criteria.router,  # docs/specs/31 §20.3 /tasks/{key}/criteria, before tasks
    task_dod_gaps.router,  # docs/specs/31 §21.1 /tasks/spaces/{bp}/dod-gaps, before tasks
    task_planning.router,  # §21.3 /tasks/timeline, sprint plan / capacity / preflight
    task_switchover.router,  # docs/specs/31 §21.6 /tasks/spaces/{id}/switchover, demo
    task_live.router,  # docs/specs/31 §21.7 /tasks/spaces/{bp}/live (SSE), before tasks
    tasks.router,  # docs/specs/31; its static paths come before /tasks/{key} inside
    feedback.router,  # docs/specs/32 Phản ánh & Đề xuất (static paths before /{item_id} inside)
    usage.router,  # docs/specs/31 §21.2: anonymous usage beacon and the admins' summary
    presence.router,  # docs/specs/33: the presence socket, its HTTP stand-in, the monitor's reads
):
    app.include_router(api_router, prefix="/api/v1")
# §21.2: the request's path for the usage events the server records (status changes, creation).
app.add_middleware(UsageContext)
# docs/specs/11: CORS for the dashboard origin only; cookies need credentials.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().dashboard_url] if _settings_ok() else [],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
)


@app.exception_handler(GitLabError)
def gitlab_error(request: Request, exc: GitLabError) -> JSONResponse:
    return JSONResponse({"detail": f"GitLab: {exc}"}, status_code=502)


@app.middleware("http")
async def request_id_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex
    token = request_id_var.set(request_id)
    # pg_stat_activity.application_name of this request's connections (app/dblabel.py).
    db_token = dblabel.set_label(dblabel.route_label(request.method, request.url.path))
    started = time.perf_counter()
    try:
        response = await call_next(request)
        access_log.info(
            "%s %s %s",
            request.method,
            request.url.path,
            response.status_code,
            extra={
                "status": response.status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            },
        )
    finally:
        request_id_var.reset(token)
        dblabel.reset_label(db_token)
    response.headers["X-Request-ID"] = request_id
    # docs/specs/11: HTTPS only (TLS ends at the reverse proxy) and basic browser hardening.
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if _HTTPS:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


@app.get("/healthz")
def healthz(
    engine: Annotated[Engine, Depends(get_engine)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> JSONResponse:
    checks: dict[str, Any] = {
        "database": health.check_database(engine),
        "redis": health.check_redis(redis),
    }
    checks["workers"] = len(health.live_workers(redis)) if checks["redis"] else 0
    # Workers are reported, not required: the API can serve reads while the queue is down.
    ok = checks["database"] and checks["redis"]
    return JSONResponse(
        {"status": "ok" if ok else "degraded", "checks": checks}, status_code=200 if ok else 503
    )


def _budget_usd() -> float:
    """MONTHLY_LLM_BUDGET_USD as the Admin screen may have changed it."""
    with get_sessionmaker()() as session:
        return monthly_budget_usd(session, get_settings())


_registry = CollectorRegistry()
_registry.register(CodePulseCollector(get_engine, get_redis, _budget_usd))


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics(request: Request) -> Response:
    token = get_settings().metrics_token.get_secret_value()
    if token and not hmac.compare_digest(
        request.headers.get("Authorization", ""), f"Bearer {token}"
    ):
        return Response(status_code=401)
    return Response(generate_latest(_registry), media_type=CONTENT_TYPE_LATEST)
