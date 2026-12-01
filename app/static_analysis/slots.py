"""How many static-analysis runs go at once (docs/specs/07 "Giới hạn chạy đồng thời").

Every worker that takes reviews may start Gitleaks / Semgrep, and one Semgrep run is a Python
process of ~200 MB plus its `semgrep-core` children. On 2026-12-01 twelve workers took a batch
of reviews in the same second, ten Semgrep runs held 5.3 GB of a 7.5 GB machine and the kernel
killed the api. So a run first takes one of STATIC_MAX_PARALLEL slots in Redis, shared by every
worker on that Redis; a review that gets none in time goes on without the hints.

Not covered: a worker killed outright (RQ's hard kill after a job timeout, the container's
memory limit) leaves its Semgrep running in a session of its own until Semgrep ends, while the
slot frees by its TTL; for that while one run more than the limit may go.
"""

import contextlib
import logging
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

from redis.exceptions import RedisError

log = logging.getLogger(__name__)

KEY = "codepulse:static:slot:{}"
# Only the holder frees a slot: after its TTL another run may own the key.
_RELEASE = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"
)


def _take(
    redis: Any,
    limit: int,
    token: str,
    ttl_s: int,
    wait_until: float,
    poll_s: float,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> str | None:
    while True:
        for n in range(limit):
            key = KEY.format(n)
            if redis.set(key, token, nx=True, ex=ttl_s):
                return key
        if clock() + poll_s > wait_until:
            return None
        sleep(poll_s)


@contextlib.contextmanager
def static_slot(
    redis: Any,
    limit: int,
    *,
    ttl_s: float,
    wait_until: float,
    poll_s: float = 1.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[bool]:
    """One of `limit` slots for the body, waited for until `wait_until` (`clock()` time). Yields
    whether a slot was taken: on False the caller must not start the tools. A slot is freed on
    the way out, or by its TTL (`ttl_s`: longer than the run may last) when the worker was
    killed. Redis failing counts as no slot: skipping hints is safe, starting unbounded runs is
    not."""
    token = uuid.uuid4().hex
    held: str | None = None
    try:
        held = _take(redis, limit, token, max(1, int(ttl_s)), wait_until, poll_s, clock, sleep)
    except (RedisError, OSError):  # not RQ's job timeout: that one ends the job
        log.warning("static slot: Redis failed, static analysis skipped", exc_info=True)
    try:
        yield held is not None
    finally:
        if held is not None:
            try:
                redis.eval(_RELEASE, 1, held, token)
            except (RedisError, OSError):
                log.warning("static slot not freed, it expires by itself", extra={"slot": held})
