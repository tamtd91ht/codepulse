"""Collect step: GitLab API -> raw_gitlab, unchanged except that diff text is reduced to stats."""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.collector.base import CollectResult
from app.collector.gitlab.client import GitLabClient, GitLabError
from app.collector.gitlab.diffstat import file_stat
from app.insights.dora import is_production
from app.models import Incident, MergeRequest, Pipeline, Project, RawGitlab

log = logging.getLogger(__name__)

# raw_gitlab.endpoint values; extract reads them back.
EP_PROJECT = "project"
EP_COMMIT = "commit"  # one row per commit
EP_COMMIT_DIFF = "commit_diff"  # params.sha, payload: list of file stats
EP_MR = "merge_request"  # one row per MR
EP_MR_COMMITS = "mr_commits"  # params.iid, payload: list of commits
EP_MR_NOTES = "mr_notes"  # params.iid, payload: list of notes
EP_MR_DIFFS = "mr_diffs"  # params.iid, payload: list of file stats
EP_PIPELINE = "pipeline"  # one row per pipeline
EP_ENVIRONMENTS = "environments"  # payload: list of environments (name, tier)
EP_DEPLOYMENT = "deployment"  # one row per deployment
EP_DEPLOYMENT_MRS = "deployment_mrs"  # params.id, payload: list of MR iids it shipped
EP_INCIDENT = "incident"  # one row per incident issue (docs/specs/20 §5.3)
EP_INCIDENT_FIXES = "incident_fixes"  # params.iid, payload: MR iids that close it
EP_INCIDENT_GONE = "incidents_gone"  # payload: iids that are no longer incidents
EP_ISSUE = "issue"  # one row per issue (docs/specs/25 §4.1)
EP_ISSUE_CLOSED_BY = "issue_closed_by"  # params.iid, payload: MR iids that close it
EP_PIPELINE_TESTS = "pipeline_tests"  # params.id, payload: test_report_summary.total
FINISHED_PIPELINE = frozenset({"success", "failed"})
TERMINAL_PIPELINE = frozenset({"success", "failed", "canceled", "skipped"})
# GitLab label filter wildcards, never a real incident label.
LABEL_WILDCARDS = frozenset({"any", "none"})

SYNC_OVERLAP = timedelta(hours=1)
# docs/specs/20 §5.2: GitLab links the MRs of a deployment asynchronously.
MR_LINK_DELAY = timedelta(minutes=10)
# Per-item detail calls (one MR's diffs, notes...) retry once: a transient blip passes, a
# diff GitLab can never render (HTTP 500 on huge MRs) is skipped in ~1 s instead of ~30 s.
ITEM_RETRIES = 1


def skippable(exc: GitLabError) -> bool:
    """One item GitLab cannot serve (gone, or a 5xx on a huge/broken diff) must not fail the
    whole sync; auth and rate-limit errors still do (they affect every call)."""
    status = exc.status_code or 0
    return status == 404 or status >= 500


def window_start(project: Project, now: datetime, backfill_days: int) -> datetime:
    """Incremental from last_synced_at with a 1h overlap; first run backfills N days."""
    if project.last_synced_at is None:
        return now - timedelta(days=backfill_days)
    return project.last_synced_at - SYNC_OVERLAP


@dataclass
class Known:
    """What the collect step reads from the domain layer, read once before GitLab is asked, so
    the GitLab calls need no database (and no open transaction): the sync holds the repo's lock
    throughout, so nothing else changes these rows meanwhile."""

    mr_iids: set[int] = field(default_factory=set)
    # Stored pipelines of the repo: id -> tests_total (None: no test summary yet).
    pipelines: dict[int, int | None] = field(default_factory=dict)
    open_incident_iids: list[int] = field(default_factory=list)
    # Stored runs not finished when last read, newest first (docs/specs/34 §2.1): read again by
    # a source whose list is windowed on creation, not on update (GitHub).
    unfinished_pipelines: list[int] = field(default_factory=list)


# A run still unfinished after this long is left as stored (GitHub's own limit is 35 days).
UNFINISHED_PIPELINE_DAYS = 35
UNFINISHED_PIPELINE_MAX = 100


def read_known(session: Session, project: Project) -> Known:
    return Known(
        mr_iids=set(
            session.scalars(select(MergeRequest.iid).where(MergeRequest.project_id == project.id))
        ),
        pipelines={
            int(pid): total
            for pid, total in session.execute(
                select(Pipeline.id, Pipeline.tests_total).where(Pipeline.project_id == project.id)
            ).tuples()
        },
        unfinished_pipelines=[
            int(pid)
            for pid in session.scalars(
                select(Pipeline.id)
                .where(
                    Pipeline.project_id == project.id,
                    Pipeline.status.not_in(TERMINAL_PIPELINE),
                    Pipeline.created_at_src
                    >= datetime.now(UTC) - timedelta(days=UNFINISHED_PIPELINE_DAYS),
                )
                .order_by(Pipeline.created_at_src.desc())
                .limit(UNFINISHED_PIPELINE_MAX)
            )
        ],
        open_incident_iids=list(
            session.scalars(
                select(Incident.iid).where(
                    Incident.project_id == project.id, Incident.state == "opened"
                )
            )
        ),
    )


class GitLabCollector:
    def __init__(
        self, client: GitLabClient, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    ) -> None:
        self._client = client
        self._clock = clock

    def collect(
        self,
        session: Session,
        project: Project,
        since: datetime | None,
        deployments_since: datetime | None = None,
        incidents_since: datetime | None = None,
        incident_labels: Sequence[str] = ("incident",),
        issues: bool = True,
    ) -> CollectResult:
        """`deployments_since`: the deployments window when it differs from `since` (a repo
        whose deployment history was never collected backfills it, docs/specs/20 §5.2).
        `issues`: False while Jira is the DPI task source (docs/specs/27 §9): GitLab issues
        (and their closed_by) are not fetched; incidents are, they are not DPI tasks.

        In the caller's transaction: reads what it needs, asks GitLab, adds the raw rows."""
        rows: list[RawGitlab] = []
        result = self.fetch(
            project,
            since,
            read_known(session, project),
            rows,
            deployments_since=deployments_since,
            incidents_since=incidents_since,
            incident_labels=incident_labels,
            issues=issues,
        )
        session.add_all(rows)
        session.flush()
        return result

    def fetch(
        self,
        project: Project,
        since: datetime | None,
        known: Known,
        rows: list[RawGitlab],
        deployments_since: datetime | None = None,
        incidents_since: datetime | None = None,
        incident_labels: Sequence[str] = ("incident",),
        issues: bool = True,
    ) -> CollectResult:
        """The GitLab part of `collect`, with no database: the raw rows are appended to `rows`
        in the order they are to be inserted (a later row of an entity wins in extract), for
        the caller to add in one short transaction (app/collector/sync.py, staged sync)."""
        result = CollectResult(window_start=since, started_at=self._clock())
        pid = project.external_id

        def store(endpoint: str, payload: Any, **params: Any) -> None:
            rows.append(
                RawGitlab(
                    project_id=project.id,
                    endpoint=endpoint,
                    params=params or None,
                    payload=payload,
                    fetched_at=result.started_at,
                )
            )
            result.counts[endpoint] = result.counts.get(endpoint, 0) + 1

        def detail(endpoint: str, fetch: Callable[[], Any], **params: Any) -> Any | None:
            """A per-item call; an item GitLab cannot serve is logged and skipped."""
            try:
                with self._client.retries(ITEM_RETRIES):
                    return fetch()
            except GitLabError as exc:
                if not skippable(exc):
                    raise
                result.counts[f"skipped.{endpoint}"] = (
                    result.counts.get(f"skipped.{endpoint}", 0) + 1
                )
                log.warning(
                    "gitlab item skipped",
                    extra={
                        "project_id": project.id,
                        "endpoint": endpoint,
                        "status": exc.status_code,
                        **params,
                    },
                )
                return None

        store(EP_PROJECT, self._client.project(pid))

        for commit in self._client.commits(pid, since):
            store(EP_COMMIT, commit, sha=commit["id"])
            if len(commit.get("parent_ids") or []) <= 1:  # merge commits carry no own LOC
                sha = commit["id"]
                diff = detail(EP_COMMIT_DIFF, partial(self._client.commit_diff, pid, sha), sha=sha)
                if diff is not None:
                    store(EP_COMMIT_DIFF, [file_stat(e) for e in diff], sha=sha)

        for mr in self._client.merge_requests(pid, since):
            iid = mr["iid"]
            parts: dict[str, Any] = {}
            for endpoint, fetch in (
                (EP_MR_COMMITS, lambda iid=iid: list(self._client.mr_commits(pid, iid))),
                (EP_MR_NOTES, lambda iid=iid: list(self._client.mr_notes(pid, iid))),
                (
                    EP_MR_DIFFS,
                    lambda iid=iid: [file_stat(e) for e in self._client.mr_diffs(pid, iid)],
                ),
            ):
                payload = detail(endpoint, fetch, iid=iid)
                if payload is not None:
                    parts[endpoint] = payload
            if len(parts) < 3 and iid in known.mr_iids:
                # A partial MR would overwrite stored notes/LOC with empty values: keep the
                # stored row as it is until GitLab serves every part again.
                result.counts["skipped.merge_request"] = (
                    result.counts.get("skipped.merge_request", 0) + 1
                )
                continue
            store(EP_MR, mr, iid=iid)
            for endpoint, payload in parts.items():
                store(endpoint, payload, iid=iid)

        listed: set[int] = set()
        for pipeline in self._client.pipelines(pid, since):
            # The list omits duration/finished_at; the detail endpoint has them.
            pipeline_id = pipeline["id"]
            listed.add(int(pipeline_id))
            extra = detail(
                EP_PIPELINE, partial(self._client.pipeline, pid, pipeline_id), id=pipeline_id
            )
            stored = pipeline_id in known.pipelines
            if extra is None and stored:
                continue  # keep the stored duration / finished_at
            store(EP_PIPELINE, {**pipeline, **(extra or {})}, id=pipeline_id)
            if pipeline.get("status") in FINISHED_PIPELINE and (
                not stored or known.pipelines[pipeline_id] is None
            ):
                try:
                    tests = detail(
                        EP_PIPELINE_TESTS,
                        partial(self._client.pipeline_test_summary, pid, pipeline_id),
                        id=pipeline_id,
                    )
                except GitLabError as exc:
                    # CI access restricted for the token (401/403): no test data, the sync
                    # goes on (docs/specs/25 §4.2).
                    if exc.status_code not in (401, 403):
                        raise
                    tests = None
                total = (tests or {}).get("total") if isinstance(tests, dict) else None
                if total and total.get("count"):
                    store(EP_PIPELINE_TESTS, total, id=pipeline_id)
        if self._client.lists_pipelines_by_creation:
            # A run made before the window and finished since is in no list: read it again.
            for pipeline_id in known.unfinished_pipelines:
                if pipeline_id in listed:
                    continue
                run = detail(
                    EP_PIPELINE,
                    partial(self._client.pipeline_run, pid, pipeline_id),
                    id=pipeline_id,
                )
                if run:
                    store(EP_PIPELINE, run, id=pipeline_id)

        self._collect_deployments(project, deployments_since or since, store, detail)
        self._collect_incidents(
            project,
            incidents_since or since,
            incident_labels,
            store,
            detail,
            known.open_incident_iids,
        )
        if issues:
            self._collect_issues(project, since, store, detail)

        log.info(
            "collected gitlab project",
            extra={"project_id": project.id, "since": since, "counts": result.counts},
        )
        return result

    def _collect_deployments(
        self,
        project: Project,
        since: datetime | None,
        store: Callable[..., None],
        detail: Callable[..., Any],
    ) -> None:
        """docs/specs/20 §5.2: environments and deployments, and the MRs each successful
        production deployment shipped (D2). A repo without environments, or one the token may
        not read them in, simply has none."""
        pid = project.external_id
        try:
            environments = list(self._client.environments(pid))
            deployments = list(self._client.deployments(pid, since))
        except GitLabError as exc:
            if exc.status_code not in (403, 404):
                raise
            log.info(
                "deployments not readable, skipped",
                extra={"project_id": project.id, "status": exc.status_code},
            )
            return
        if not environments and not deployments:
            return  # no deployments in this repo: nothing to keep
        store(EP_ENVIRONMENTS, environments)
        tiers = {e.get("name"): e.get("tier") for e in environments}
        for deployment in deployments:
            store(EP_DEPLOYMENT, deployment, id=deployment["id"])
            env = (deployment.get("environment") or {}).get("name")
            if deployment.get("status") != "success" or not is_production(
                env, tiers.get(env), project.production_environment
            ):
                continue
            dep_id = int(deployment["id"])
            iids = detail(
                EP_DEPLOYMENT_MRS,
                lambda dep_id=dep_id: [
                    int(m["iid"]) for m in self._client.deployment_merge_requests(pid, dep_id)
                ],
                id=dep_id,
            )
            finished = deployment.get("finished_at") or deployment.get("updated_at")
            just_now = (
                finished is not None
                and self._clock() - datetime.fromisoformat(finished) < MR_LINK_DELAY
            )
            if iids is not None and (iids or not just_now):
                # GitLab links a deployment's MRs a little after it succeeds: an empty list
                # that early is asked again by the next sync.
                store(EP_DEPLOYMENT_MRS, iids, id=dep_id)

    def _collect_incidents(
        self,
        project: Project,
        since: datetime | None,
        labels: Sequence[str],
        store: Callable[..., None],
        detail: Callable[..., Any],
        open_iids: Sequence[int] = (),
    ) -> None:
        """docs/specs/20 §5.3 (D3): issues of type incident or with an incident label, and the
        MRs that close each closed one. Incidents stored as open and not listed again are read
        back: one relabelled, retyped or deleted on GitLab stops being an incident. A repo with
        issues off (or not readable) has none."""
        pid = project.external_id
        wanted = [label for label in labels if label and label.lower() not in LABEL_WILDCARDS]

        def qualifies(issue: Any) -> bool:
            # Checked here too: an older GitLab may ignore the issue_type filter.
            return issue.get("issue_type") == "incident" or any(
                label in wanted for label in issue.get("labels") or []
            )

        found: dict[int, Any] = {}
        gone: list[int] = []
        try:
            for issue in self._client.issues(pid, since, issue_type="incident"):
                found[int(issue["id"])] = issue
            for label in wanted:
                for issue in self._client.issues(pid, since, labels=label):
                    found[int(issue["id"])] = issue
            seen = {int(i["iid"]) for i in found.values()}
            recheck = sorted(set(open_iids) - seen)
            for start in range(0, len(recheck), 100):
                chunk = recheck[start : start + 100]
                back = {
                    int(i["iid"]): i for i in self._client.issues(pid, None, **{"iids[]": chunk})
                }
                for iid in chunk:
                    issue = back.get(iid)
                    if issue is not None and qualifies(issue):
                        found[int(issue["id"])] = issue
                    else:
                        gone.append(iid)
        except GitLabError as exc:
            if exc.status_code not in (403, 404):
                raise
            log.info(
                "issues not readable, incidents skipped",
                extra={"project_id": project.id, "status": exc.status_code},
            )
            return
        if gone:
            store(EP_INCIDENT_GONE, gone)
        for issue in found.values():
            if not qualifies(issue):
                continue
            iid = int(issue["iid"])
            store(EP_INCIDENT, issue, iid=iid)
            if issue.get("state") != "closed":
                continue
            fixes = detail(
                EP_INCIDENT_FIXES,
                lambda iid=iid: [int(m["iid"]) for m in self._client.issue_closed_by(pid, iid)],
                iid=iid,
            )
            if fixes is not None:
                store(EP_INCIDENT_FIXES, fixes, iid=iid)

    def _collect_issues(
        self,
        project: Project,
        since: datetime | None,
        store: Callable[..., None],
        detail: Callable[..., Any],
    ) -> None:
        """docs/specs/25 §4.1: every issue changed in the window (the task source of the DPI),
        and the MRs that close each closed one. A repo with issues off has none."""
        pid = project.external_id
        try:
            issues = list(self._client.issues(pid, since))
        except GitLabError as exc:
            if exc.status_code not in (403, 404):
                raise
            return
        for issue in issues:
            iid = int(issue["iid"])
            store(EP_ISSUE, issue, iid=iid)
            closed = issue.get("closed_at")
            if issue.get("state") != "closed" or (
                since is not None and closed and datetime.fromisoformat(closed) < since
            ):
                continue
            closers = detail(
                EP_ISSUE_CLOSED_BY,
                lambda iid=iid: [int(m["iid"]) for m in self._client.issue_closed_by(pid, iid)],
                iid=iid,
            )
            if closers is not None:
                store(EP_ISSUE_CLOSED_BY, closers, iid=iid)

    def collect_commit(self, session: Session, project: Project, sha: str) -> list[RawGitlab]:
        """One commit (and its diff stats) into raw_gitlab, for a review of a commit the last
        sync has not seen (another branch, or newer than the sync). Returns the new rows."""
        pid = project.external_id
        fetched = self._clock()
        commit = self._client.commit(pid, sha)
        rows = [
            RawGitlab(
                project_id=project.id,
                endpoint=EP_COMMIT,
                params={"sha": commit["id"]},
                payload=commit,
                fetched_at=fetched,
            )
        ]
        if len(commit.get("parent_ids") or []) <= 1:
            try:
                diff = self._client.commit_diff(pid, commit["id"])
            except GitLabError as exc:
                if not skippable(exc):
                    raise
                diff = None
            if diff is not None:
                rows.append(
                    RawGitlab(
                        project_id=project.id,
                        endpoint=EP_COMMIT_DIFF,
                        params={"sha": commit["id"]},
                        payload=[file_stat(e) for e in diff],
                        fetched_at=fetched,
                    )
                )
        session.add_all(rows)
        session.flush()
        return rows
