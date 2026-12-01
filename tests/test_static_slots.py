"""The slots that bound how many static-analysis runs go at once (docs/specs/07 "Giới hạn chạy
đồng thời"): the 2026-12-01 OOM was ten Semgrep runs started in the same second."""

from typing import Any

from app.static_analysis.slots import KEY, static_slot


class FakeRedis:
    """SET NX EX and the compare-and-delete script, as the slots use them."""

    def __init__(self) -> None:
        self.keys: dict[str, str] = {}
        self.ttl: dict[str, int] = {}

    def set(self, key: str, value: str, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.keys:
            return False
        self.keys[key] = value
        self.ttl[key] = ex or 0
        return True

    def eval(self, script: str, numkeys: int, key: str, token: str) -> int:
        if self.keys.get(key) == token:
            del self.keys[key]
            return 1
        return 0


class BrokenRedis:
    def set(self, *args: Any, **kw: Any) -> bool:
        raise ConnectionError("redis is down")


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_only_limit_runs_hold_a_slot_at_once_and_a_slot_is_freed_on_the_way_out() -> None:
    redis, clock = FakeRedis(), Clock()

    def slot() -> Any:
        return static_slot(redis, 2, ttl_s=270.9, wait_until=0.0, clock=clock, sleep=clock.sleep)

    with slot() as first, slot() as second:
        assert first and second
        assert set(redis.keys) == {KEY.format(0), KEY.format(1)}
        assert set(redis.ttl.values()) == {270}  # a killed worker's slot frees itself
        with slot() as third:
            assert not third  # the third run of the same second does not start
        assert len(redis.keys) == 2  # ... and frees nobody else's slot
    assert redis.keys == {}
    with slot() as again:
        assert again


def test_a_run_waits_for_a_slot_until_its_deadline() -> None:
    redis, clock = FakeRedis(), Clock()
    redis.set(KEY.format(0), "someone else")

    def free_after_three(seconds: float) -> None:
        clock.sleep(seconds)
        if clock.now >= 3:
            redis.keys.pop(KEY.format(0), None)

    with static_slot(
        redis, 1, ttl_s=60, wait_until=10.0, clock=clock, sleep=free_after_three
    ) as got:
        assert got
    assert clock.slept == [1.0, 1.0, 1.0]

    # Never freed: gives up at the deadline, without sleeping past it.
    redis.set(KEY.format(0), "someone else")
    clock.now, clock.slept = 0.0, []
    with static_slot(redis, 1, ttl_s=60, wait_until=2.5, clock=clock, sleep=clock.sleep) as got:
        assert not got
    assert clock.now <= 2.5
    assert redis.keys == {KEY.format(0): "someone else"}


def test_a_slot_that_outlived_its_ttl_is_not_freed_by_its_old_holder() -> None:
    redis, clock = FakeRedis(), Clock()
    with static_slot(redis, 1, ttl_s=60, wait_until=0.0, clock=clock, sleep=clock.sleep) as got:
        assert got
        redis.keys[KEY.format(0)] = "the next run"  # the TTL passed, another run took it
    assert redis.keys == {KEY.format(0): "the next run"}


def test_redis_down_means_no_slot_rather_than_unbounded_runs() -> None:
    clock = Clock()
    with static_slot(
        BrokenRedis(), 2, ttl_s=60, wait_until=5.0, clock=clock, sleep=clock.sleep
    ) as got:
        assert not got
