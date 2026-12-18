"""Convert step: GitLab records -> source-independent domain tables. Upserts only, so re-runs
never duplicate rows."""

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import Select, case, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.collector.gitlab import collect as ep
from app.collector.gitlab.diffstat import is_ignored
from app.collector.gitlab.extract import (
    Extracted,
    GlCommit,
    GlFileStat,
    GlUser,
    _files,
    branch_issue,
    first_review_at,
    review_rounds,
)
from app.dpi.labels import label_fields
from app.identity.platform import project_platform_kind
from app.jira.commit_links import commit_keys, link_commits
from app.jira.links import link_merge_requests
from app.jira.settings import JIRA_ID_OFFSET
from app.models import (
    Account,
    Commit,
    CommitFile,
    Deployment,
    Incident,
    Issue,
    IssueMrLink,
    MergeRequest,
    MrCommit,
    MrNote,
    Pipeline,
    ProdDefect,
    Project,
    RawGitlab,
)

LINK_RANK = {"mention": 1, "branch": 2, "closes": 3}


log = logging.getLogger(__name__)


@dataclass
class ConvertResult:
    counts: dict[str, int] = field(default_factory=dict)


def _loc(files: list[GlFileStat], ignore: list[str]) -> tuple[int, int, int]:
    kept = [f for f in files if not is_ignored(f.path, ignore)]
    return sum(f.additions for f in kept), sum(f.deletions for f in kept), len(kept)


class Converter:
    def __init__(
        self,
        session: Session,
        project: Project,
        ignore_paths: list[str],
        account_kind: str | None = None,
    ) -> None:
        self._session = session
        self._project = project
        self._ignore = ignore_paths
        self._accounts: dict[tuple[str, str], int] = {}
        # docs/specs/34 §2.3: the users of a GitHub repo are `github_user` accounts.
        self._account_kind = account_kind or project_platform_kind(session, project)

    # -- accounts ----------------------------------------------------------------------------

    def account_id(self, kind: str, external_key: str, display_name: str | None) -> int:
        """The account's id, made when new. An existing one is written only when its name
        changed: the sync's transaction lasts the whole collection, and a row it writes stays
        locked that long, so linking that author to a person would wait for it (user
        2026-11-12: "Gắn" hung, then failed)."""
        key = (kind, external_key)
        if key not in self._accounts:
            where = (Account.kind == kind, Account.external_key == external_key)
            row = self._session.execute(select(Account.id, Account.display_name).where(*where))
            found = row.first()
            if found is None:
                new = self._session.execute(
                    insert(Account)
                    .values(kind=kind, external_key=external_key, display_name=display_name)
                    .on_conflict_do_nothing(index_elements=["kind", "external_key"])
                    .returning(Account.id)
                ).scalar_one_or_none()
                # Made meanwhile by another sync: read it.
                self._accounts[key] = (
                    new
                    if new is not None
                    else self._session.execute(select(Account.id).where(*where)).scalar_one()
                )
            else:
                self._accounts[key] = found.id
                if display_name and display_name != found.display_name:
                    self._session.execute(
                        update(Account)
                        .where(Account.id == found.id)
                        .values(display_name=display_name, updated_at=func.now())
                    )
        return self._accounts[key]

    def gitlab_account(self, user: GlUser) -> int:
        return self.account_id(self._account_kind, str(user.id), user.username)

    def email_account(self, email: str, name: str | None) -> int | None:
        return self.account_id("git_email", email, name) if email else None

    # -- domain rows -------------------------------------------------------------------------

    def _upsert(self, model: Any, values: dict[str, Any], keys: list[str]) -> Any:
        stmt = insert(model).values(**values)
        updates: dict[str, Any] = {k: stmt.excluded[k] for k in values if k not in keys}
        updates["updated_at"] = func.now()
        return stmt.on_conflict_do_update(index_elements=keys, set_=updates)

    def commit(self, commit: GlCommit, *, only_if_missing: bool = False) -> None:
        additions, deletions, files_changed = commit.additions, commit.deletions, None
        if commit.files is not None:
            additions, deletions, files_changed = _loc(commit.files, self._ignore)
        values = {
            "sha": commit.sha,
            "project_id": self._project.id,
            "author_account_id": self.email_account(commit.author_email, commit.author_name),
            "authored_at": commit.authored_at,
            "message": commit.message,
            # docs/specs/27 §19: the Jira keys of the message, for the links (commit_links.py).
            "jira_keys": commit_keys(commit.message),
            "additions": additions,
            "deletions": deletions,
            "files_changed": files_changed,
            "is_merge": commit.is_merge,
        }
        if only_if_missing:
            # MR commit lists are thinner than the commits API; never overwrite a full row.
            stmt = insert(Commit).values(**values).on_conflict_do_nothing(index_elements=["sha"])
        else:
            stmt = self._upsert(Commit, values, ["sha"])
        self._session.execute(stmt)
        if commit.files is not None and not only_if_missing:
            self.commit_files(commit.sha, commit.files)

    def commit_files(self, sha: str, files: list[GlFileStat]) -> None:
        """docs/specs/20 §5.1: the commit's paths after IGNORE_PATHS, replacing what was stored
        (a later diff of the same commit wins). A path listed twice is summed."""
        kept: dict[str, tuple[int, int]] = {}
        for f in files:
            if f.path and not is_ignored(f.path, self._ignore):
                a, d = kept.get(f.path, (0, 0))
                kept[f.path] = (a + f.additions, d + f.deletions)
        stale = delete(CommitFile).where(CommitFile.sha == sha)
        if kept:
            stale = stale.where(CommitFile.path.not_in(list(kept)))
        self._session.execute(stale)
        if not kept:
            return
        stmt = insert(CommitFile).values(
            [{"sha": sha, "path": p, "additions": a, "deletions": d} for p, (a, d) in kept.items()]
        )
        self._session.execute(
            stmt.on_conflict_do_update(
                index_elements=["sha", "path"],
                set_={
                    "additions": stmt.excluded.additions,
                    "deletions": stmt.excluded.deletions,
                    "updated_at": func.now(),
                },
            )
        )

    def run(self, data: Extracted) -> ConvertResult:
        result = ConvertResult()
        counts = result.counts
        if data.default_branch:
            self._project.default_branch = data.default_branch

        for commit in data.commits.values():
            self.commit(commit)
        counts["commits"] = len(data.commits)

        converted_mrs: list[int] = []
        for mr in data.merge_requests.values():
            additions = deletions = None
            if mr.files is not None:
                additions, deletions, _ = _loc(mr.files, self._ignore)
            values: dict[str, Any] = {
                "project_id": self._project.id,
                "iid": mr.iid,
                "title": mr.title,
                "author_account_id": self.gitlab_account(mr.author),
                "state": mr.state,
                "source_branch": mr.source_branch,
                "target_branch": mr.target_branch,
                "created_at_src": mr.created_at,
                "first_review_at": first_review_at(mr),
                "merged_at": mr.merged_at,
                "closed_at": mr.closed_at,
                "additions": additions,
                "deletions": deletions,
                "review_rounds": review_rounds(mr),
                "head_sha": mr.head_sha,
                "merge_commit_sha": mr.merge_commit_sha,
                "squash_commit_sha": mr.squash_commit_sha,
                "labels": mr.labels,
                "tasks_total": mr.tasks_total,
                "tasks_done": mr.tasks_done,
                "jira_keys": mr.jira_keys,
                "reviewer_account_ids": [self.gitlab_account(r) for r in mr.reviewers],
            }
            stmt = self._upsert(MergeRequest, values, ["project_id", "iid"])
            mr_id = self._session.execute(stmt.returning(MergeRequest.id)).scalar_one()
            converted_mrs.append(mr_id)

            for commit in mr.commits:
                self.commit(data.commits.get(commit.sha, commit), only_if_missing=True)
                self._session.execute(
                    insert(MrCommit)
                    .values(mr_id=mr_id, sha=commit.sha)
                    .on_conflict_do_nothing(index_elements=["mr_id", "sha"])
                )
            for note in mr.notes:
                note_values = {
                    "id": note.id,
                    "mr_id": mr_id,
                    "author_account_id": self.gitlab_account(note.author),
                    "body": note.body,
                    "is_system": note.system,
                    "created_at_src": note.created_at,
                }
                self._session.execute(self._upsert(MrNote, note_values, ["id"]))
        counts["merge_requests"] = len(data.merge_requests)

        for pipeline in data.pipelines.values():
            values = {
                "id": pipeline.id,
                "project_id": self._project.id,
                "sha": pipeline.sha,
                "ref": pipeline.ref,
                "status": pipeline.status,
                "duration_sec": pipeline.duration_sec,
                "created_at_src": pipeline.created_at,
                "finished_at_src": pipeline.finished_at,
                "source": pipeline.source,
                "coverage": pipeline.coverage,
            }
            if pipeline.tests is not None:  # a run that did not ask keeps what was stored
                values["tests_total"] = pipeline.tests["total"]
                values["tests_failed"] = pipeline.tests["failed"]
                values["tests_skipped"] = pipeline.tests["skipped"]
            self._session.execute(self._upsert(Pipeline, values, ["id"]))
        counts["pipelines"] = len(data.pipelines)
        self._deployments(data)
        counts["deployments"] = len(data.deployments)
        for incident in data.incidents.values():
            row: dict[str, Any] = {
                "id": incident.id,
                "project_id": self._project.id,
                "iid": incident.iid,
                "title": incident.title,
                "state": incident.state,
                "labels": incident.labels,
                "web_url": incident.web_url,
                "created_at_src": incident.created_at,
                "closed_at_src": incident.closed_at,
            }
            if incident.state != "closed":
                row["fix_mr_iids"] = None  # reopened: its old fix is not one any more
            elif incident.fix_mr_iids is not None:
                row["fix_mr_iids"] = incident.fix_mr_iids
            self._session.execute(self._upsert(Incident, row, ["id"]))
        if data.incidents_gone:
            # Relabelled, retyped or deleted on GitLab: no longer an incident.
            self._session.execute(
                delete(Incident).where(
                    Incident.project_id == self._project.id,
                    Incident.iid.in_(sorted(data.incidents_gone)),
                )
            )
        counts["incidents"] = len(data.incidents)
        self._issues(data)
        counts["issues"] = len(data.issues)
        # docs/specs/27 §8: after the GitLab links of these MRs were re-derived (that step only
        # touches GitLab issues' links), link them to the Jira issues their keys name.
        counts["jira_links"] = link_merge_requests(self._session, converted_mrs)
        # §19: and the commits written here (their own messages), to the issues they fix / name.
        shas = set(data.commits) | {
            c.sha for mr in data.merge_requests.values() for c in mr.commits
        }
        counts["jira_commit_links"] = link_commits(self._session, shas)
        # docs/specs/31 §6: CodePulse tasks named by these MRs and commits (independent of Jira).
        from app.tasks.git import on_sync

        try:
            with self._session.begin_nested():
                counts["task_links"] = on_sync(self._session, self._project, data)
        except Exception:  # task links never stop a repo's sync
            log.exception("task links failed", extra={"project_id": self._project.id})
        self._session.flush()
        return result

    def _issues(self, data: Extracted) -> None:
        """docs/specs/25 §4.1: issues with their labels read (type, complexity, prod-bug), then
        the issue <-> MR links: GitLab's closed_by, the MR description (closes / mentions), the
        source branch. A link keeps its strongest source (closes)."""
        for issue in data.issues.values():
            fields = label_fields(issue.labels)
            row: dict[str, Any] = {
                "id": issue.id,
                "project_id": self._project.id,
                "iid": issue.iid,
                "title": issue.title,
                "state": issue.state,
                "labels": issue.labels,
                "assignee_account_ids": [self.gitlab_account(a) for a in issue.assignees],
                "milestone": issue.milestone,
                "due_date": date.fromisoformat(issue.due_date[:10]) if issue.due_date else None,
                "web_url": issue.web_url,
                "created_at_src": issue.created_at,
                "closed_at_src": issue.closed_at,
                "time_estimate_s": issue.time_estimate_s,
                "time_spent_s": issue.time_spent_s,
                **fields,
            }
            self._session.execute(self._upsert(Issue, row, ["id"]))
            if not fields["prod_severity"]:
                # The prod-bug label went: an unconfirmed defect goes, a confirmed one is
                # withdrawn (out of B2, kept for the record).
                self._session.execute(
                    delete(ProdDefect).where(
                        ProdDefect.issue_id == issue.id, ProdDefect.rca_status == "pending"
                    )
                )
                self._session.execute(
                    update(ProdDefect)
                    .where(ProdDefect.issue_id == issue.id, ProdDefect.rca_status != "pending")
                    .values(rca_status="withdrawn")
                )
            if fields["prod_severity"]:
                severity = fields["prod_severity"]
                stmt = insert(ProdDefect).values(issue_id=issue.id, severity=severity)
                self._session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["issue_id"],
                        set_={"severity": stmt.excluded.severity, "updated_at": func.now()},
                    )
                )
        wanted: dict[tuple[int, int], str] = {}  # (issue iid, mr iid) -> source

        def want(issue_iid: int, mr_iid: int, source: str) -> None:
            if LINK_RANK[source] > LINK_RANK.get(wanted.get((issue_iid, mr_iid), ""), 0):
                wanted[(issue_iid, mr_iid)] = source

        for issue in data.issues.values():
            for mr_iid in issue.closed_by_iids or []:
                want(issue.iid, mr_iid, "closes")
        for mr in data.merge_requests.values():
            for iid in mr.closes_iids:
                want(iid, mr.iid, "closes")
            for iid in mr.mention_iids:
                want(iid, mr.iid, "mention")
            if (branch := branch_issue(mr.source_branch)) is not None:
                want(branch, mr.iid, "branch")
        described = {mr.iid for mr in data.merge_requests.values()}
        if described:
            # Mentions and branch links of the MRs converted now are re-derived: one whose
            # "#n" was removed from the description goes.
            stale_mrs = select(MergeRequest.id).where(
                MergeRequest.project_id == self._project.id, MergeRequest.iid.in_(described)
            )
            self._session.execute(
                delete(IssueMrLink).where(
                    IssueMrLink.mr_id.in_(stale_mrs),
                    IssueMrLink.source != "closes",
                    IssueMrLink.issue_id < JIRA_ID_OFFSET,  # GitLab issues' links only
                )
            )
        if not wanted:
            return
        issue_ids: dict[int, int] = {
            int(iid): int(row_id)
            for iid, row_id in self._session.execute(
                select(Issue.iid, Issue.id).where(
                    Issue.project_id == self._project.id,
                    Issue.iid.in_(sorted({i for i, _ in wanted})),
                )
            )
        }
        mr_ids: dict[int, int] = {
            int(iid): int(row_id)
            for iid, row_id in self._session.execute(
                select(MergeRequest.iid, MergeRequest.id).where(
                    MergeRequest.project_id == self._project.id,
                    MergeRequest.iid.in_(sorted({m for _, m in wanted})),
                )
            )
        }
        for (issue_iid, mr_iid), source in wanted.items():
            issue_id, mr_id = issue_ids.get(issue_iid), mr_ids.get(mr_iid)
            if issue_id is None or mr_id is None:
                continue  # one of them is not collected (yet)
            stmt = insert(IssueMrLink).values(issue_id=issue_id, mr_id=mr_id, source=source)
            rank = case(LINK_RANK, value=IssueMrLink.source, else_=0)
            self._session.execute(
                stmt.on_conflict_do_update(
                    index_elements=["issue_id", "mr_id"],
                    set_={"source": stmt.excluded.source, "updated_at": func.now()},
                    where=rank < LINK_RANK[source],  # a link never weakens
                )
            )

    def _deployments(self, data: Extracted) -> None:
        """docs/specs/20 §5.2. The tier comes from this run's environment list; a deployment of
        an environment the run did not list keeps the tier stored before."""
        for dep in data.deployments.values():
            values: dict[str, Any] = {
                "id": dep.id,
                "project_id": self._project.id,
                "environment": dep.environment,
                "sha": dep.sha,
                "ref": dep.ref,
                "status": dep.status,
                "created_at_src": dep.created_at,
                "finished_at_src": dep.finished_at,
            }
            if dep.environment in data.environment_tiers:
                values["environment_tier"] = data.environment_tiers[dep.environment]
            if dep.mr_iids is not None:  # a run that did not ask keeps what was stored
                values["mr_iids"] = dep.mr_iids
            self._session.execute(self._upsert(Deployment, values, ["id"]))
        # A tier changed on GitLab applies to the environment's whole history.
        for environment, tier in data.environment_tiers.items():
            self._session.execute(
                update(Deployment)
                .where(
                    Deployment.project_id == self._project.id,
                    Deployment.environment == environment,
                    Deployment.environment_tier.is_distinct_from(tier),
                )
                .values(environment_tier=tier)
            )


def raw_rows_query(project: Project, fetched_since: datetime | None = None) -> Select[RawGitlab]:
    """Raw rows of a project in insertion order; `fetched_since` limits them to recent runs."""
    query = select(RawGitlab).where(RawGitlab.project_id == project.id).order_by(RawGitlab.id)
    if fetched_since is not None:
        query = query.where(RawGitlab.fetched_at >= fetched_since)
    return query


@dataclass
class BackfillResult:
    commits: int = 0
    skipped: int = 0  # diffs of commits the domain layer does not hold (purged, other repo)


def backfill_commit_files(
    session: Session, project: Project, ignore_paths: list[str], batch: int = 500
) -> BackfillResult:
    """docs/specs/20 §5.1: fill commit_files from the commit diffs already in raw_gitlab, in
    insertion order so the latest diff of a commit wins. Idempotent; never calls GitLab."""

    result = BackfillResult()
    converter = Converter(session, project, ignore_paths)
    rows = session.execute(
        select(RawGitlab.params, RawGitlab.payload)
        .where(RawGitlab.project_id == project.id, RawGitlab.endpoint == ep.EP_COMMIT_DIFF)
        .order_by(RawGitlab.id)
        .execution_options(yield_per=batch)
    )
    latest: dict[str, list[GlFileStat]] = {}
    for params, payload in rows:
        sha = (params or {}).get("sha")
        if isinstance(sha, str) and isinstance(payload, list):
            latest[sha] = _files(payload)
    known: set[str] = set()
    shas = list(latest)
    for i in range(0, len(shas), batch):
        chunk = shas[i : i + batch]
        known.update(session.scalars(select(Commit.sha).where(Commit.sha.in_(chunk))))
    for sha, files in latest.items():
        if sha not in known:
            result.skipped += 1
            continue
        converter.commit_files(sha, files)
        result.commits += 1
    session.flush()
    return result
