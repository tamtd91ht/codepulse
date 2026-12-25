"""Scheduler service: runs periodic jobs (sync, aggregation, reports)."""

from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.blocking import BlockingScheduler

from app.assistant.history import enqueue_tag_job
from app.collector.sync import enqueue_syncs_job
from app.commands.store import enqueue_cleanup_job
from app.config import get_settings
from app.dbwatch import watch_job as dbwatch_job
from app.docstudio.approval import remind_job as docstudio_remind_job
from app.docstudio.live import SWEEP_MIN as DOCSTUDIO_SWEEP_MIN
from app.docstudio.live import sweep_job as docstudio_sweep_job
from app.dpi.jobs import dpi_lock_job
from app.evidence.jobs import create_drafts_job
from app.insights.backfill import backfill_once_job
from app.logging import configure_logging
from app.presence import SWEEP_S as PRESENCE_SWEEP_S
from app.presence import sweep_job as presence_sweep_job
from app.reporting.jobs import send_reports_job
from app.retention import purge_job
from app.review.due import remind_job as due_remind_job
from app.review.llm_recovery import TICK_MIN
from app.scoring.aggregate import aggregate_job
from app.telegram.poller import telegram_tick_job
from app.workers.closure_merge import TICK_MIN as MERGE_TICK_MIN
from app.workers.closure_merge import watch_merges_job
from app.workers.finding_rescan import enqueue_rescan_job
from app.workers.llm_jobs import llm_watch_job
from app.workers.orphan_jobs import SWEEP_MIN, requeue_orphans_job
from app.workers.task_automation_jobs import TICK_MIN as TASK_TICK_MIN
from app.workers.task_automation_jobs import task_automation_tick_job
from app.workers.task_filter_jobs import TICK_MIN as FILTER_TICK_MIN
from app.workers.task_filter_jobs import filter_digest_job
from app.workers.team_gitlab_jobs import SYNC_INTERVAL_MIN as TEAM_GITLAB_MIN
from app.workers.team_gitlab_jobs import enqueue_team_gitlab_sync_job


def enqueue_dpi_month_job() -> None:
    """The month's scorecards run on a worker (long: every person's facts)."""
    from rq import Queue

    from app.db import get_redis

    Queue("default", connection=get_redis()).enqueue(
        "app.dpi.jobs.dpi_month_job", job_timeout=60 * 60
    )


def enqueue_docstudio_watch_job() -> None:
    """docs/specs/35 §10: the public pages watched as DocStudio sources, each once a day."""
    from rq import Queue

    from app.db import get_redis

    Queue("default", connection=get_redis()).enqueue(
        "app.docstudio.reading.watch_job", job_id="docstudio-watch", job_timeout=50 * 60
    )


def jira_tick_job() -> str:
    """docs/specs/27 §3: every minute, the Jira sync is queued on a worker when Jira is
    configured (on the web or in JIRA_*) and its interval is due (`app.jira.sync.tick`). The
    fixed job id does not stop a second run while one is slow (RQ enqueues it again); the
    per-project advisory lock in `app.jira.sync.sync_project` does."""
    from app.jira.sync import tick_job

    return tick_job()


def testcase_reports_job() -> int:
    """docs/specs/30 §15 G4: send the testcase report schedules that are due."""
    from app.testcases.reports import schedules_job

    return schedules_job()


def enqueue_jira_keys_backfill_job() -> None:
    """docs/specs/27 §8: after the upgrade, the Jira keys of MRs converted before it, once (the
    job itself returns at once when it already ran)."""
    from rq import Queue

    from app.db import get_redis
    from app.jira import commit_links
    from app.jira.backfill import JOB_ID, JOB_TIMEOUT

    queue = Queue("default", connection=get_redis())
    queue.enqueue(
        "app.jira.backfill.backfill_keys_once_job", job_id=JOB_ID, job_timeout=JOB_TIMEOUT
    )
    # §19: the keys and links of commits stored before commit links existed.
    queue.enqueue(
        "app.jira.commit_links.backfill_once_job",
        job_id=commit_links.JOB_ID,
        job_timeout=commit_links.JOB_TIMEOUT,
    )


def build_scheduler(
    sync_interval_min: int,
    report_tz: str = "UTC",
    telegram_poll_interval_s: int = 5,
) -> BlockingScheduler:
    scheduler = BlockingScheduler(timezone="UTC")
    scheduler.add_job(
        enqueue_syncs_job,
        "interval",
        minutes=sync_interval_min,
        id="enqueue-syncs",
        next_run_time=datetime.now(UTC),  # sync once at start-up, then on the interval
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/08 §5: last week every Monday 00:30, last month on the 1st at 00:30 (REPORT_TZ).
    common = {
        "timezone": report_tz,
        "max_instances": 1,
        "coalesce": True,
        "misfire_grace_time": 3600,
    }
    scheduler.add_job(
        aggregate_job,
        "cron",
        args=["week"],
        day_of_week="mon",
        hour=0,
        minute=30,
        id="aggregate-week",
        **common,
    )
    scheduler.add_job(
        aggregate_job,
        "cron",
        args=["month"],
        day=1,
        hour=0,
        minute=30,
        id="aggregate-month",
        **common,
    )
    # docs/specs/10: weekly report Monday 08:00, monthly report on the 1st (after aggregation).
    scheduler.add_job(
        send_reports_job,
        "cron",
        args=["week"],
        day_of_week="mon",
        hour=8,
        minute=0,
        id="report-week",
        **common,
    )
    scheduler.add_job(
        send_reports_job,
        "cron",
        args=["month"],
        day=1,
        hour=8,
        minute=0,
        id="report-month",
        **common,
    )
    # docs/specs/20 §6.3: last month's evidence-pack drafts on the 1st, after the night's syncs.
    scheduler.add_job(
        create_drafts_job, "cron", day="1-3", hour=1, minute=30, id="evidence-drafts", **common
    )
    # docs/specs/25 §5: last month's DPI scorecards on the 1st (after the syncs and the
    # evidence drafts), and finalized months locking a week later.
    scheduler.add_job(
        enqueue_dpi_month_job, "cron", day=1, hour=2, minute=30, id="dpi-month", **common
    )
    scheduler.add_job(dpi_lock_job, "cron", hour=4, minute=0, id="dpi-lock", **common)
    # A down LLM is probed when its probe is due (LLM_PROBE_INTERVAL_MIN); the tick is cheap.
    scheduler.add_job(
        llm_watch_job,
        "interval",
        minutes=TICK_MIN,
        id="llm-watch",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/28 §9: tag Stetho conversations quiet for 15 minutes, one cheap batch.
    scheduler.add_job(
        enqueue_tag_job,
        "interval",
        minutes=10,
        id="stetho-tag",
        max_instances=1,
        coalesce=True,
    )
    # Reviews left queued/running with no job in Redis (a worker killed mid-review, a Redis
    # restart): queued again in their dự án's lane, or failed after a few losses (user
    # 2026-11-13). Cheap: one indexed query and a read of the review queues.
    scheduler.add_job(
        requeue_orphans_job,
        "interval",
        minutes=SWEEP_MIN,
        id="review-orphans",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/35 §11: DocStudio work whose worker died is ended within a minute or two, so the
    # screen says so and offers to run it again. Cheap: four small queries, Redis only if needed.
    scheduler.add_job(
        docstudio_sweep_job,
        "interval",
        minutes=DOCSTUDIO_SWEEP_MIN,
        id="docstudio-lost",
        max_instances=1,
        coalesce=True,
    )
    # Long database transactions ring the admins' bell (app/dbwatch.py, user 2026-11-19); in
    # this process, so a pile-up on the workers does not silence it.
    scheduler.add_job(
        dbwatch_job,
        "interval",
        minutes=1,
        id="db-long-transactions",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/11: data retention, daily at night.
    scheduler.add_job(purge_job, "cron", hour=3, minute=0, id="retention-purge", **common)
    # Command runs (app/commands): files nobody downloaded, runs whose worker died. Runs on the
    # command worker, the one service besides the api that mounts COMMAND_RUNS_DIR.
    scheduler.add_job(
        enqueue_cleanup_job,
        "interval",
        hours=1,
        id="command-cleanup",
        max_instances=1,
        coalesce=True,
    )
    # Telegram review bots: short polling; the job returns at once when no bot is enabled.
    scheduler.add_job(
        telegram_tick_job,
        "interval",
        seconds=telegram_poll_interval_s,
        id="telegram-tick",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/27 §3: the Jira connection can change on the web at any time, so a cheap tick
    # decides each minute (sync interval due, Jira configured) instead of a fixed interval job.
    scheduler.add_job(
        jira_tick_job,
        "interval",
        minutes=1,
        id="jira-tick",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/30 §15 G4: testcase report schedules due at their hour (REPORT_TZ); each one
    # sends once a day / week (last_sent_at), so a 5-minute tick is enough and cheap.
    scheduler.add_job(
        testcase_reports_job,
        "interval",
        minutes=5,
        id="testcase-reports",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/31 §19.7: scheduled task rules (reminders once a day) and task digests.
    scheduler.add_job(
        task_automation_tick_job,
        "interval",
        minutes=TASK_TICK_MIN,
        id="task-automation",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/31 §21.4: digests of subscribed saved filters (once a day / week each).
    scheduler.add_job(
        filter_digest_job,
        "interval",
        minutes=FILTER_TICK_MIN,
        id="task-filter-digests",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        enqueue_docstudio_watch_job,
        "interval",
        hours=1,
        id="docstudio-watch",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/31 §20.7 (R2): teams linked to a GitLab group follow its members, hourly.
    scheduler.add_job(
        enqueue_team_gitlab_sync_job,
        "interval",
        minutes=TEAM_GITLAB_MIN,
        id="team-gitlab-sync",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/33: tabs that died without a goodbye (a crashed API process, a tab posting
    # instead of holding a socket), the checkpoint of the open stretches. A few Redis reads.
    scheduler.add_job(
        presence_sweep_job,
        "interval",
        seconds=PRESENCE_SWEEP_S,
        id="presence-sweep",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/36 §3: close requests waiting for their commits to reach the default branch.
    scheduler.add_job(
        watch_merges_job,
        "interval",
        minutes=MERGE_TICK_MIN,
        id="closure-merge-watch",
        max_instances=1,
        coalesce=True,
    )
    # docs/specs/36 §4: open critical/high findings looked at again on the default branch,
    # at 00:00 every day (user 2026-12-24).
    scheduler.add_job(enqueue_rescan_job, "cron", hour=0, minute=0, id="finding-rescan", **common)
    # docs/specs/36 §4: deadlines of open critical/high findings; the day's reminders at 08:00.
    scheduler.add_job(due_remind_job, "cron", hour=8, minute=0, id="finding-due", **common)
    # docs/specs/38 §5: documents waiting for their approver longer than the dự án allows.
    scheduler.add_job(
        docstudio_remind_job,
        "cron",
        day_of_week="mon-fri",
        hour="8-17",
        minute=5,
        id="docstudio-remind",
        **common,
    )
    # docs/specs/20 (9.12): after the upgrade, fill the Insights data of existing repos once.
    scheduler.add_job(
        backfill_once_job,
        "date",
        run_date=datetime.now(UTC) + timedelta(minutes=1),
        id="insights-backfill-once",
        misfire_grace_time=3600,
    )
    # docs/specs/27 §8: the Jira keys of MRs converted before the Jira integration, once.
    scheduler.add_job(
        enqueue_jira_keys_backfill_job,
        "date",
        run_date=datetime.now(UTC) + timedelta(minutes=2),
        id="jira-keys-backfill-once",
        misfire_grace_time=3600,
    )
    return scheduler


def main() -> None:
    configure_logging()
    from app import dblabel

    dblabel.set_process("scheduler")
    settings = get_settings()
    build_scheduler(
        settings.sync_interval_min,
        settings.report_tz,
        settings.telegram_poll_interval_s,
    ).start()


if __name__ == "__main__":
    main()
