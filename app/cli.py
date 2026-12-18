"""`codepulse` command line (docs/specs/13 "Cài đặt lần đầu", task 2.7)."""

import argparse
import json
import secrets
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TextIO
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.github.client import web_url as github_web_url
from app.collector.gitlab.client import GitLabError
from app.collector.gitlab.convert import backfill_commit_files
from app.collector.sync import ClientFactory, client_factory, register_webhook, sync_project
from app.config import get_settings
from app.crypto import SecretBox, secret_box
from app.identity.autolink import unmapped_accounts
from app.identity.csv_import import CsvImportError, import_identity
from app.identity.platform import other_github_host
from app.models import Connection, Project, ReviewFinding
from app.permissions import snapshot as permission_snapshot
from app.reporting import review_metrics
from app.review.status import CARRIED, carry_all
from app.scoring.aggregate import recompute
from app.scoring.rescore import rescore_copies


class CliError(Exception):
    pass


class _Rollback(Exception):
    pass


def _connection(session: Session, connection_id: int | None) -> Connection:
    if connection_id is not None:
        connection = session.get(Connection, connection_id)
        if connection is None:
            raise CliError(f"connection {connection_id} not found")
        return connection
    connections = session.scalars(select(Connection)).all()
    if len(connections) != 1:
        raise CliError("several connections exist; pass --connection <id>")
    return connections[0]


def _project(session: Session, project_id: int) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise CliError(f"project {project_id} not found (see `codepulse projects list`)")
    return project


def connections_add(
    session: Session,
    box: SecretBox,
    out: TextIO,
    name: str,
    url: str,
    token: str,
    secret: str | None,
    kind: str = "gitlab",
) -> Connection:
    base_url = url.rstrip("/")
    if kind == "github":
        base_url = github_web_url(base_url)  # docs/specs/34: the web address, not the API
        if other := other_github_host(session, base_url):
            raise CliError(f"a GitHub connection to {other} exists: one GitHub host only")
    connection = Connection(
        name=name,
        kind=kind,
        base_url=base_url,
        token_encrypted=box.encrypt(token),
        webhook_secret_encrypted=box.encrypt(secret or secrets.token_urlsafe(32)),
    )
    session.add(connection)
    session.flush()
    out.write(f"connection {connection.id} added: {connection.name} {connection.base_url}\n")
    return connection


def connections_rotate(
    session: Session,
    box: SecretBox,
    out: TextIO,
    connection_id: int,
    token: str | None,
    webhook_secret: str | None,
) -> None:
    """docs/RUNBOOK.md "Xoay token": new values are encrypted with APP_ENCRYPTION_KEY."""
    connection = _connection(session, connection_id)
    if token is None and webhook_secret is None:
        raise CliError("pass --token and/or --webhook-secret")
    if token is not None:
        connection.token_encrypted = box.encrypt(token)
        out.write(f"connection {connection.id}: token replaced; revoke the old one in GitLab\n")
    if webhook_secret is not None:
        new_secret = webhook_secret or secrets.token_urlsafe(32)
        connection.webhook_secret_encrypted = box.encrypt(new_secret)
        out.write(
            f"connection {connection.id}: webhook secret replaced; delete the old hooks and run "
            "`codepulse projects register-webhook <id>` for each project\n"
        )


def connections_list(session: Session, out: TextIO) -> None:
    for c in session.scalars(select(Connection).order_by(Connection.id)):
        out.write(f"{c.id}\t{c.name}\t{c.base_url}\n")  # never print tokens or secrets


def projects_add(
    session: Session,
    make_client: ClientFactory,
    out: TextIO,
    gitlab_id: int,
    connection_id: int | None,
) -> Project:
    connection = _connection(session, connection_id)
    existing = session.scalars(
        select(Project).where(
            Project.connection_id == connection.id, Project.external_id == gitlab_id
        )
    ).first()
    if existing:
        out.write(f"project {existing.id} already registered: {existing.path_with_namespace}\n")
        return existing
    with make_client(connection) as client:
        info = client.project(gitlab_id)
    project = Project(
        connection_id=connection.id,
        external_id=gitlab_id,
        path_with_namespace=info["path_with_namespace"],
        default_branch=info.get("default_branch"),
    )
    session.add(project)
    session.flush()
    out.write(f"project {project.id} added: {project.path_with_namespace}\n")
    return project


def projects_list(session: Session, out: TextIO) -> None:
    for p in session.scalars(select(Project).order_by(Project.id)):
        synced = p.last_synced_at.isoformat() if p.last_synced_at else "never"
        out.write(
            f"{p.id}\tgitlab:{p.external_id}\t{p.path_with_namespace}\t"
            f"review={'on' if p.review_enabled else 'off'}\t"
            f"tracked={'on' if p.tracked else 'off'}\tsynced={synced}\n"
        )


def projects_register_webhook(
    session: Session,
    make_client: ClientFactory,
    box: SecretBox,
    out: TextIO,
    project_id: int,
    base_url: str,
) -> None:
    project = _project(session, project_id)
    connection = _connection(session, project.connection_id)
    url, created = register_webhook(make_client, box, connection, project, base_url)
    if created:
        out.write(f"webhook registered for project {project.id}: {url}\n")
    else:
        out.write(f"webhook already registered for project {project.id}: {url}\n")


def identity_import(
    session: Session, out: TextIO, teams: Path | None, users: Path | None, accounts: Path | None
) -> bool:
    try:
        result = import_identity(session, teams=teams, users=users, accounts=accounts)
    except CsvImportError as exc:
        raise CliError(str(exc)) from exc
    if result.errors:
        for error in result.errors:
            out.write(f"error: {error}\n")
        out.write("nothing imported; fix the errors above and run again\n")
        return False
    out.write(
        f"imported: {result.teams} teams, {result.users} users, "
        f"{result.memberships} memberships, {result.accounts} accounts\n"
    )
    return True


def identity_unmapped(session: Session, out: TextIO) -> None:
    for account in unmapped_accounts(session):
        out.write(
            f"{account.id}\t{account.kind}\t{account.external_key}\t{account.display_name or ''}\n"
        )


def review_metrics_collect(
    session: Session,
    out: TextIO,
    since: date,
    until: date | None,
    project_id: int | None,
    out_file: Path | None,
    markdown: bool,
) -> None:
    """docs/specs/19 §5 "Số liệu trước/sau": numbers per mode/rubric for a window of days."""
    start = datetime.combine(since, datetime.min.time(), tzinfo=UTC)
    end = datetime.combine(until or date.today(), datetime.min.time(), tzinfo=UTC)
    if until is None:
        end += timedelta(days=1)  # today included
    if end <= start:
        raise CliError("--until must be after --since")
    if project_id is not None:
        _project(session, project_id)
    report = review_metrics.collect(session, start, end, project_id)
    if out_file is not None:
        out_file.write_text(review_metrics.dumps(report), encoding="utf-8")
        out.write(f"{report['reviews']} reviews, {len(report['groups'])} group(s) -> {out_file}\n")
    if markdown:
        out.write(review_metrics.render_markdown(report))
    elif out_file is None:
        out.write(review_metrics.dumps(report) + "\n")


def review_metrics_compare(out: TextIO, before: Path, after: Path, markdown: bool) -> None:
    try:
        before_data = json.loads(before.read_text(encoding="utf-8"))
        after_data = json.loads(after.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CliError(f"cannot read report: {exc}") from exc
    if not isinstance(before_data, dict) or not isinstance(after_data, dict):
        raise CliError("a report file must hold the JSON object written by review-metrics")
    comparison = review_metrics.compare(before_data, after_data)
    if markdown:
        out.write(review_metrics.render_markdown(comparison))
    else:
        out.write(review_metrics.dumps(comparison) + "\n")


def permissions_snapshot(session: Session, out: TextIO, out_file: Path | None) -> None:
    """docs/specs/21 §14: everyone's effective permissions, to compare before / after."""
    text = permission_snapshot.dumps(permission_snapshot.snapshot(session, get_settings()))
    if out_file is None:
        out.write(text + "\n")
    else:
        out_file.write_text(text, encoding="utf-8")
        out.write(f"-> {out_file}\n")


def permissions_snapshot_diff(out: TextIO, before: Path, after: Path) -> bool:
    """Prints what changed; False (exit 1) when someone lost a right."""
    try:
        old = json.loads(before.read_text(encoding="utf-8"))
        new = json.loads(after.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CliError(f"cannot read snapshot: {exc}") from exc
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise CliError("a snapshot file must hold the JSON object written by permissions-snapshot")
    found = permission_snapshot.diff(old, new)
    for line in found["lost"]:
        out.write(f"LOST    {line}\n")
    for line in found["gained"]:
        out.write(f"gained  {line}\n")
    out.write(f"{len(found['lost'])} lost, {len(found['gained'])} gained\n")
    return not found["lost"]


def permissions_role_gaps(session: Session, out: TextIO) -> None:
    """docs/specs/21 §17: who has a role but not the built-in set made for it."""
    gaps = permission_snapshot.role_gaps(session, get_settings())
    for row in gaps:
        out.write(
            f"{row['user_id']}\t{row['email'] or '-'}\tthiếu bộ: {', '.join(row['missing'])}\n"
        )
    out.write(f"{len(gaps)} người có vai trò nhưng chưa được gán bộ quyền tương ứng\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codepulse")
    sub = parser.add_subparsers(dest="group", required=True)

    conn = sub.add_parser("connections").add_subparsers(dest="command", required=True)
    add = conn.add_parser("add", help="register a GitLab instance")
    add.add_argument("--name", default="gitlab")
    add.add_argument("--url", required=True)
    add.add_argument("--kind", choices=["gitlab", "github"], default="gitlab")
    add.add_argument("--token", required=True, help="bot token: read_api (+ api to comment)")
    add.add_argument("--webhook-secret", help="default: a random secret")
    conn.add_parser("list")
    rotate = conn.add_parser("rotate", help="replace a connection's token and/or webhook secret")
    rotate.add_argument("connection_id", type=int)
    rotate.add_argument("--token", help="new GitLab token")
    rotate.add_argument(
        "--webhook-secret",
        nargs="?",
        const="",
        help="new webhook secret (no value: generate one); re-run register-webhook afterwards",
    )

    proj = sub.add_parser("projects").add_subparsers(dest="command", required=True)
    padd = proj.add_parser("add", help="register a GitLab project by its numeric id")
    padd.add_argument("gitlab_project_id", type=int)
    padd.add_argument("--connection", type=int)
    proj.add_parser("list")
    hook = proj.add_parser("register-webhook")
    hook.add_argument("project_id", type=int, help="CodePulse project id (projects list)")
    sync = proj.add_parser("sync", help="collect now (inline), or --enqueue for the worker")
    sync.add_argument("project_id", type=int)
    sync.add_argument("--enqueue", action="store_true")
    resync = proj.add_parser(
        "resync",
        help="queue a full re-collect of the backfill window (every tracked repo, or --project)",
    )
    resync.add_argument("--project", type=int, help="CodePulse project id; default: all tracked")

    ident = sub.add_parser("identity").add_subparsers(dest="command", required=True)
    imp = ident.add_parser("import")
    imp.add_argument("--teams", type=Path)
    imp.add_argument("--users", type=Path)
    imp.add_argument("--accounts", type=Path)
    ident.add_parser("unmapped")

    metrics = sub.add_parser("metrics").add_subparsers(dest="command", required=True)
    recompute = metrics.add_parser(
        "recompute", help="re-score reviews and re-aggregate every week/month in the range"
    )
    recompute.add_argument("--from", dest="date_from", type=date.fromisoformat, required=True)
    recompute.add_argument("--to", dest="date_to", type=date.fromisoformat, required=True)
    recompute.add_argument(
        "--no-rescore",
        action="store_true",
        help="only re-aggregate the periods (keep every review's score as it is)",
    )

    insights = sub.add_parser("insights").add_subparsers(dest="command", required=True)
    backfill = insights.add_parser(
        "backfill-files",
        help="fill commit_files from the commit diffs already collected (docs/specs/20 §5.1)",
    )
    backfill.add_argument("--project", type=int, help="CodePulse project id; default: all tracked")
    rebuild = insights.add_parser(
        "backfill",
        help="fill the Insights data of repos synced before it existed: convert the stored "
        "GitLab rows again (docs/specs/20); run a full sync afterwards for deployments/incidents",
    )
    rebuild.add_argument("--project", type=int, help="CodePulse project id; default: all tracked")

    findings = sub.add_parser("findings").add_subparsers(dest="command", required=True)
    findings.add_parser(
        "carry-decisions",
        help="apply decisions made before 2026-11-04 (accepted disputes, closed as wrong or "
        "accepted risk) to the same finding re-reported by other reviews of the MR / commit",
    )

    rm = sub.add_parser(
        "review-metrics",
        help="cost / duration / turns / disputes / score drift per mode and rubric (spec 19 §5)",
    )
    rm.add_argument("--since", type=date.fromisoformat, required=True, help="YYYY-MM-DD")
    rm.add_argument("--until", type=date.fromisoformat, help="exclusive; default: tomorrow")
    rm.add_argument("--project", type=int, help="CodePulse project id; default: all")
    rm.add_argument("--out", type=Path, help="write the JSON report here (for compare)")
    rm.add_argument("--md", action="store_true", help="print a Markdown table")
    rmc = sub.add_parser(
        "review-metrics-compare", help="deltas between two review-metrics JSON reports"
    )
    rmc.add_argument("before", type=Path)
    rmc.add_argument("after", type=Path)
    rmc.add_argument("--md", action="store_true", help="print a Markdown table")
    snap = sub.add_parser(
        "permissions-snapshot",
        help="everyone's effective permissions as JSON (docs/specs/21 §14)",
    )
    snap.add_argument("--out", type=Path, help="write the snapshot here (for the diff)")
    snap_diff = sub.add_parser(
        "permissions-snapshot-diff",
        help="rights lost / gained between two snapshots; exit 1 when someone lost one",
    )
    snap_diff.add_argument("before", type=Path)
    snap_diff.add_argument("after", type=Path)
    sub.add_parser(
        "permissions-role-gaps",
        help="people with a role (lead, manager, ...) but not the built-in set made for it "
        "(docs/specs/21 §17)",
    )
    return parser


def run(
    args: argparse.Namespace,
    session: Session,
    box: SecretBox,
    make_client: ClientFactory,
    out: TextIO,
    enqueue: Callable[..., None] | None = None,
) -> bool:
    """Execute one command inside the caller's transaction; False means roll back."""
    settings = get_settings()
    match (args.group, getattr(args, "command", None)):
        case ("review-metrics", None):
            review_metrics_collect(
                session, out, args.since, args.until, args.project, args.out, args.md
            )
        case ("review-metrics-compare", None):
            review_metrics_compare(out, args.before, args.after, args.md)
        case ("permissions-snapshot", None):
            permissions_snapshot(session, out, args.out)
        case ("permissions-snapshot-diff", None):
            return permissions_snapshot_diff(out, args.before, args.after)
        case ("permissions-role-gaps", None):
            permissions_role_gaps(session, out)
        case ("connections", "add"):
            connections_add(
                session, box, out, args.name, args.url, args.token, args.webhook_secret, args.kind
            )
        case ("connections", "list"):
            connections_list(session, out)
        case ("connections", "rotate"):
            connections_rotate(
                session, box, out, args.connection_id, args.token, args.webhook_secret
            )
        case ("projects", "add"):
            projects_add(session, make_client, out, args.gitlab_project_id, args.connection)
        case ("projects", "list"):
            projects_list(session, out)
        case ("projects", "register-webhook"):
            projects_register_webhook(
                session, make_client, box, out, args.project_id, settings.app_base_url
            )
        case ("projects", "sync") if args.enqueue:
            _project(session, args.project_id)
            if enqueue is None:
                raise CliError("no queue available")
            enqueue(args.project_id)
            out.write(f"sync of project {args.project_id} queued\n")
        case ("projects", "resync"):
            if enqueue is None:
                raise CliError("no queue available")
            if args.project is not None:
                ids = [_project(session, args.project).id]
            else:
                ids = list(
                    session.scalars(select(Project.id).where(Project.tracked).order_by(Project.id))
                )
            for project_id in ids:
                enqueue(project_id, full=True)
            out.write(f"full re-sync queued for {len(ids)} repo(s)\n")
        case ("projects", "sync"):
            result = sync_project(
                session,
                _project(session, args.project_id),
                make_client,
                backfill_days=settings.backfill_days,
                ignore_paths=settings.ignore_paths,
                allowed_email_domains=settings.allowed_email_domains,
            )
            if result.skipped:
                out.write("another sync of this project is running; skipped\n")
            else:
                for key, value in sorted((result.counts or {}).items()):
                    out.write(f"{key}: {value}\n")
        case ("identity", "import"):
            return identity_import(session, out, args.teams, args.users, args.accounts)
        case ("identity", "unmapped"):
            identity_unmapped(session, out)
        case ("insights", "backfill-files"):
            if args.project is not None:
                repos = [_project(session, args.project)]
            else:
                repos = list(
                    session.scalars(select(Project).where(Project.tracked).order_by(Project.id))
                )
            for repo in repos:
                filled = backfill_commit_files(session, repo, settings.ignore_paths)
                out.write(
                    f"{repo.path_with_namespace}: {filled.commits} commits, "
                    f"{filled.skipped} diffs without a stored commit\n"
                )
        case ("insights", "backfill"):
            from app.insights.backfill import reconvert

            if args.project is not None:
                repos = [_project(session, args.project)]
            else:
                repos = list(
                    session.scalars(select(Project).where(Project.tracked).order_by(Project.id))
                )
            for repo in repos:
                path = repo.path_with_namespace
                done = reconvert(session, repo, settings.ignore_paths)
                if done.skipped:
                    out.write(f"{path}: a sync is running, skipped\n")
                    continue
                files = done.counts.get("commits", 0)
                out.write(f"{path}: {done.runs} sync runs converted again ({files} commits)\n")
            out.write(
                "next: `codepulse projects resync` (or Admin) for deployments and incidents\n"
            )
        case ("findings", "carry-decisions"):
            decided = session.scalars(
                select(ReviewFinding)
                .where(ReviewFinding.status.in_(CARRIED), ReviewFinding.fingerprint.is_not(None))
                .order_by(ReviewFinding.id)
            )
            changed = sorted(carry_all(session, list(decided)))
            rescore_copies(session, changed, settings)
            out.write(f"{len(changed)} review(s) updated\n")
        case ("metrics", "recompute"):
            if args.date_to < args.date_from:
                raise CliError("--to must not be before --from")
            recomputed = recompute(
                session,
                args.date_from,
                args.date_to,
                ZoneInfo(settings.report_tz),
                settings.scoring_weights,
                settings.min_sample,
                rescore=not args.no_rescore,
                min_confidence_unverified=settings.verify_min_confidence_unverified,
            )
            out.write(
                f"rescored {recomputed.reviews_rescored} reviews; "
                f"aggregated {len(recomputed.periods)} periods\n"
            )
    return True


def main(argv: Sequence[str] | None = None) -> int:
    from rq import Queue

    from app.collector.sync import SYNC_JOB_TIMEOUT
    from app.db import get_redis, get_sessionmaker

    args = build_parser().parse_args(argv)

    def enqueue(project_id: int, full: bool = False) -> None:
        Queue("default", connection=get_redis()).enqueue(
            "app.collector.sync.sync_project_job",
            project_id,
            full=full,
            job_id=f"sync-project-{project_id}" + ("-full" if full else ""),
            job_timeout=SYNC_JOB_TIMEOUT,
        )

    box = secret_box()
    with get_sessionmaker()() as session:
        try:
            with session.begin():
                if not run(args, session, box, client_factory(box), sys.stdout, enqueue):
                    raise _Rollback
        except _Rollback:
            return 1
        except (CliError, GitLabError) as exc:
            sys.stderr.write(f"error: {exc}\n")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
