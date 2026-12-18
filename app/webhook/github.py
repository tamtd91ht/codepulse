"""POST /api/v1/webhooks/github (docs/specs/34 §3): check the HMAC signature, de-duplicate,
turn the event into the GitLab one it matches and queue it like a GitLab webhook."""

import hashlib
import hmac
import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_queue, get_secret_box, get_session
from app.collector.sync import Enqueuer
from app.config import Settings, get_settings
from app.crypto import SecretBox
from app.db import get_redis
from app.models import Connection, Project
from app.webhook.jobs import NULL_SHA
from app.webhook.router import DEDUPE_TTL_S, source_allowed

log = logging.getLogger(__name__)
router = APIRouter()

SIGNATURE_PREFIX = "sha256="
# pull_request actions -> the GitLab MR action they match; others are ignored.
PR_ACTIONS = {"opened": "open", "reopened": "reopen", "synchronize": "update"}
# GitHub sends at most 25 MB; a bigger body is not GitHub's (or not worth reading).
MAX_BODY_BYTES = 25 * 1024 * 1024


def signature_ok(secret: str, body: bytes, signature: str) -> bool:
    if not signature.startswith(SIGNATURE_PREFIX):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.removeprefix(SIGNATURE_PREFIX))


def matching_projects(
    session: Session, box: SecretBox, repo_id: int, body: bytes, signature: str
) -> list[int]:
    """The repos (on GitHub connections) this delivery is for whose connection's secret signed
    it. Every candidate is checked, so timing does not tell which one matched."""
    rows = session.execute(
        select(Project.id, Connection.webhook_secret_encrypted)
        .join(Connection, Connection.id == Project.connection_id)
        .where(Project.external_id == repo_id, Connection.kind == "github")
    ).all()
    matched: list[int] = []
    for project_id, encrypted in rows:
        if not encrypted:
            continue
        try:
            secret = box.decrypt(encrypted)
        except ValueError:
            log.error("webhook secret cannot be decrypted", extra={"project_id": project_id})
            continue
        if signature_ok(secret, body, signature):
            matched.append(int(project_id))
    return matched


def to_gitlab(event: str, payload: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    """The GitLab event (name, payload) a GitHub event stands for; None: nothing to do."""
    repo = payload.get("repository") or {}
    project = {"id": repo.get("id"), "default_branch": repo.get("default_branch")}
    if event == "push":
        if not str(payload.get("ref") or "").startswith("refs/heads/"):
            return None  # a tag: GitLab sends those as another event, not a branch push
        commits = [
            {
                "id": c.get("id"),
                "message": c.get("message"),
                "timestamp": c.get("timestamp"),
                "url": c.get("url"),
                "author": {
                    "name": (c.get("author") or {}).get("name"),
                    "email": (c.get("author") or {}).get("email"),
                },
                "added": c.get("added") or [],
                "modified": c.get("modified") or [],
                "removed": c.get("removed") or [],
            }
            for c in payload.get("commits") or []
            if isinstance(c, dict)
        ]
        return "Push Hook", {
            "object_kind": "push",
            "ref": payload.get("ref"),
            "before": payload.get("before"),
            "after": NULL_SHA if payload.get("deleted") else payload.get("after"),
            "project": project,
            "commits": commits,
            "user_email": (payload.get("pusher") or {}).get("email"),
        }
    if event == "pull_request":
        pull = payload.get("pull_request") or {}
        head_repo = ((pull.get("head") or {}).get("repo") or {}).get("id")
        if head_repo != repo.get("id"):
            # A PR from a fork (or a deleted one): anyone can open those on a public repo, so
            # it must not start an AI review on its own; the scheduled sync still collects it.
            return None
        action = str(payload.get("action") or "")
        if action == "closed" and pull.get("merged"):
            mapped = "merge"
        else:
            mapped = PR_ACTIONS.get(action, "")
        if not mapped:
            return None
        attrs: dict[str, Any] = {
            "iid": pull.get("number"),
            "action": mapped,
            "last_commit": {"id": (pull.get("head") or {}).get("sha")},
        }
        if mapped == "update" and payload.get("before"):
            attrs["oldrev"] = payload["before"]
        return "Merge Request Hook", {
            "object_kind": "merge_request",
            "project": project,
            "object_attributes": attrs,
        }
    if event == "workflow_run" and payload.get("action") == "completed":
        return "Pipeline Hook", {"object_kind": "pipeline", "project": project}
    return None


def accept(
    session: Session,
    redis: Redis,
    queue: Enqueuer,
    box: SecretBox,
    body: bytes,
    event: str,
    delivery: str | None,
    signature: str,
) -> dict[str, str]:
    if not signature.startswith(SIGNATURE_PREFIX):
        raise HTTPException(401, "invalid webhook signature")  # before any parsing or query
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400, "body is not JSON") from None
    if not isinstance(payload, dict):
        raise HTTPException(400, "body is not a JSON object")
    repo_id = (payload.get("repository") or {}).get("id")
    if event == "ping" and repo_id is None:
        return {"status": "ignored"}  # an org-level hook's ping names no repository
    if repo_id is None:
        raise HTTPException(400, "payload has no repository id")
    project_ids = matching_projects(session, box, int(repo_id), body, signature)
    if not project_ids:
        raise HTTPException(401, "invalid webhook signature")
    translated = to_gitlab(event, payload)
    if translated is None:
        return {"status": "ignored"}
    if delivery and not redis.set(f"webhook:github:{delivery}", 1, nx=True, ex=DEDUPE_TTL_S):
        return {"status": "duplicate"}
    gitlab_event, gitlab_payload = translated
    try:
        queue.enqueue(
            "app.webhook.jobs.process_gitlab_event",
            gitlab_event,
            gitlab_payload,
            project_ids,
            job_id=f"webhook-github-{delivery}" if delivery else None,
        )
    except Exception:
        if delivery:  # GitHub's redelivery of this event must not be taken for a duplicate
            redis.delete(f"webhook:github:{delivery}")
        raise
    log.info(
        "github webhook accepted",
        extra={"event": event, "repo": repo_id, "delivery": delivery, "projects": project_ids},
    )
    return {"status": "queued"}


@router.post("/webhooks/github")
async def github_webhook(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    queue: Annotated[Enqueuer, Depends(get_queue)],
    box: Annotated[SecretBox, Depends(get_secret_box)],
    settings: Annotated[Settings, Depends(get_settings)],
    x_github_event: Annotated[str, Header()] = "",
    x_github_delivery: Annotated[str | None, Header()] = None,
    x_hub_signature_256: Annotated[str, Header()] = "",
) -> dict[str, str]:
    # Async only to read the exact bytes GitHub signed; the database and Redis work is blocking
    # and runs in the threadpool.
    if settings.webhook_allowed_ips and not source_allowed(
        request.client.host if request.client else None, settings.webhook_allowed_ips
    ):
        raise HTTPException(403, "source address not allowed")
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_BODY_BYTES:
        raise HTTPException(413, "body too large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise HTTPException(413, "body too large")
        chunks.append(chunk)
    body = b"".join(chunks)
    return await run_in_threadpool(
        accept,
        session,
        redis,
        queue,
        box,
        body,
        x_github_event,
        x_github_delivery,
        x_hub_signature_256,
    )
