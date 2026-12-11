"""The same properties for every limiter backend (roadmap B5), with a controlled clock,
plus real multi-process runs on the shared backends.

The Redis backend runs on a real server when ``GALLICA_TEST_REDIS_URL`` is set (the
``redis-backend`` CI job), otherwise on fakeredis with its Lua engine when installed.
"""

from __future__ import annotations

import itertools
import multiprocessing
import os
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from gallica.limiting import (
    BYTE_WINDOW_SECONDS,
    LimiterBackend,
    MemoryLimiterBackend,
    RedisLimiterBackend,
    Reservation,
    SQLiteLimiterBackend,
)
from gallica.transport import RateLimiter


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


REDIS_URL = os.environ.get("GALLICA_TEST_REDIS_URL")


def _redis_client() -> object:
    if REDIS_URL:
        import redis

        return redis.Redis.from_url(REDIS_URL)
    fakeredis = pytest.importorskip("fakeredis")
    pytest.importorskip("lupa")
    return fakeredis.FakeRedis(server=fakeredis.FakeServer())


def _redis_prefix() -> str:
    # A fresh prefix per backend keeps runs apart on a shared server.
    return "{gallica-test-" + uuid.uuid4().hex + "}"


BACKENDS: dict[str, Callable[[Clock, Path], LimiterBackend]] = {
    "memory": lambda clock, _: MemoryLimiterBackend(clock=clock),
    "sqlite": lambda clock, directory: SQLiteLimiterBackend(
        directory / "limiter.sqlite", clock=clock
    ),
    "redis": lambda clock, _: RedisLimiterBackend(
        _redis_client(),  # type: ignore[arg-type]
        prefix=_redis_prefix(),
        clock=clock,
    ),
}
INTERVALS = {"global": 0.5, "sru": 6.0, "iiif_image": 0.6}
BUDGET = 15_000_000

operation = st.one_of(
    st.tuples(
        st.just("request"), st.sampled_from(["sru", "iiif_image", "document"]), st.floats(0, 3)
    ),
    st.tuples(st.just("pause"), st.floats(0, 20), st.floats(0, 3)),
    st.tuples(st.just("bytes"), st.integers(1, 9_000_000), st.floats(0, 3)),
)


def _with_backend(name: str, check: Callable[[LimiterBackend, Clock], None]) -> None:
    clock = Clock()
    with tempfile.TemporaryDirectory() as directory:
        backend = BACKENDS[name](clock, Path(directory))
        try:
            check(backend, clock)
        finally:
            if isinstance(backend, SQLiteLimiterBackend):
                backend.close()


def _admitted_at(backend: LimiterBackend, clock: Clock, moment: float, epoch: int) -> bool:
    saved = clock.now
    clock.now = moment
    try:
        return backend.admitted(epoch)
    finally:
        clock.now = saved


@pytest.mark.parametrize("name", sorted(BACKENDS))
@settings(max_examples=150, deadline=None)
@given(operations=st.lists(operation, max_size=40))
def test_slots_respect_intervals_pauses_and_byte_budget(
    name: str, operations: list[tuple[str, object, float]]
) -> None:
    def check(backend: LimiterBackend, clock: Clock) -> None:
        sent: list[tuple[str, float]] = []  # (bucket, departure)
        pauses: list[tuple[float, float]] = []
        transfers: list[tuple[float, int]] = []
        for kind, value, advance in operations:
            if kind == "request":
                bucket = str(value)
                image = bucket == "iiif_image"
                reservation = backend.reserve(
                    ("global", bucket), INTERVALS, BUDGET if image else None
                )
                departure = clock.now + reservation.wait
                # A slot reserved during a pause starts after it: no busy waiting.
                running = [end for start, end in pauses if start <= clock.now]
                assert departure >= max(running, default=clock.now) - 1e-9
                if any(start <= departure < end for start, end in pauses):
                    # A slot inside a pause is never admitted (the limiter reserves again).
                    assert not _admitted_at(backend, clock, departure, reservation.epoch)
                    continue
                sent.append((bucket, departure))
                if image:
                    # The reservation knows the transfers recorded before it was made.
                    # departure = now + wait is recomputed here in floating point: 1 µs
                    # of tolerance on the window edge absorbs the rounding.
                    window = sum(
                        size
                        for moment, size in transfers
                        if departure - BYTE_WINDOW_SECONDS + 1e-6 < moment
                    )
                    assert window < BUDGET
            elif kind == "pause":
                before = backend.pause_remaining()
                backend.cooldown(float(str(value)))
                assert backend.pause_remaining() == pytest.approx(max(before, float(str(value))))
                pauses.append((clock.now, clock.now + float(str(value))))
            else:
                backend.record_transfer(int(str(value)))
                transfers.append((clock.now, int(str(value))))
            clock.now += advance

        for bucket in {bucket for bucket, _ in sent} | {"global"}:
            times = sorted(moment for name, moment in sent if bucket in (name, "global"))
            interval = INTERVALS.get(bucket, 0.0)
            gaps = [b - a for a, b in itertools.pairwise(times)]
            assert all(gap >= interval - 1e-9 for gap in gaps), bucket

    _with_backend(name, check)


@pytest.mark.parametrize("name", sorted(BACKENDS))
def test_a_pause_invalidates_waiting_reservations(name: str) -> None:
    def check(backend: LimiterBackend, clock: Clock) -> None:
        reservation = backend.reserve(("global",), {"global": 1.0}, None)
        assert backend.admitted(reservation.epoch)
        backend.cooldown(5)
        clock.now += 10
        assert not backend.admitted(reservation.epoch)  # reserved before the pause
        again = backend.reserve(("global",), {"global": 1.0}, None)
        assert backend.admitted(again.epoch)
        backend.cooldown(1)
        assert not backend.admitted(again.epoch)
        assert backend.pause_remaining() == pytest.approx(1)
        within = backend.reserve(("global",), {"global": 1.0}, None)
        backend.cooldown(0.5)  # inside the running pause: no new epoch
        clock.now += within.wait
        assert backend.admitted(within.epoch)
        assert backend.pause_remaining() == 0

    _with_backend(name, check)


@pytest.mark.parametrize("name", sorted(BACKENDS))
def test_byte_budget_waits_for_the_window(name: str) -> None:
    def check(backend: LimiterBackend, clock: Clock) -> None:
        backend.record_transfer(600)
        clock.now += 10
        backend.record_transfer(500)
        wait = backend.reserve(("global", "iiif_image"), {}, 1000).wait
        assert wait == pytest.approx(50)  # the first transfer leaves the window
        assert backend.reserve(("global", "iiif_image"), {}, 2000).wait == 0

    _with_backend(name, check)


SIZES = st.lists(st.integers(1_000_000, 5_000_000), min_size=1, max_size=40)


@pytest.mark.parametrize("name", sorted(BACKENDS))
@settings(max_examples=60, deadline=None)
@given(sizes=SIZES, threads=st.integers(1, 12), duration=st.floats(0.1, 20))
def test_transfers_under_way_count_against_the_byte_budget(
    name: str, sizes: list[int], threads: int, duration: float
) -> None:
    """With the size known in advance, no minute exceeds the budget, however many
    transfers run at once: they are counted when reserved, not when finished."""

    def check(backend: LimiterBackend, clock: Clock) -> None:
        running: list[tuple[float, str, int]] = []  # (end, transfer, size)
        starts: list[tuple[float, int]] = []
        for size in sizes:
            if len(running) == threads:
                end, transfer, done = running.pop(0)
                clock.now = max(clock.now, end)
                backend.record_transfer(done, transfer)
            reservation = backend.reserve(("global", "iiif_image"), INTERVALS, BUDGET, size)
            start = clock.now + reservation.wait
            assert reservation.transfer is not None
            starts.append((start, size))
            running.append((start + duration, reservation.transfer, size))
            running.sort()
        for start, _ in starts:
            window = [size for moment, size in starts if start - 60 + 1e-5 < moment <= start]
            assert sum(window) <= BUDGET

    _with_backend(name, check)


@pytest.mark.parametrize("name", sorted(BACKENDS))
def test_the_real_size_replaces_the_expected_one(name: str) -> None:
    def check(backend: LimiterBackend, clock: Clock) -> None:
        first = backend.reserve(("global",), {}, 1000, 900)
        assert first.wait == 0
        assert backend.reserve(("global",), {}, 1000, 200).wait == pytest.approx(60)
        _with_backend(name, replaced)

    def replaced(backend: LimiterBackend, clock: Clock) -> None:
        for size in (0, 100):  # 0: nothing was received (no connection, or a pause)
            transfer = backend.reserve(("global",), {}, 1000, 900).transfer
            backend.record_transfer(size, transfer)
        assert backend.reserve(("global",), {}, 1000, 900).wait == 0
        assert backend.reserve(("global",), {}, 1000, 1).wait == pytest.approx(60)

    _with_backend(name, check)


def test_one_reader_of_large_images_stays_under_the_published_budget() -> None:
    """Without knowing the sizes: 4 MB images, then smaller and larger ones."""
    clock = Clock()
    backend = MemoryLimiterBackend(clock=clock)

    def sleep(seconds: float) -> None:
        clock.now += seconds

    limiter = RateLimiter(backend=backend, sleeper=sleep)
    sent: list[tuple[float, int]] = []
    for size in [4_000_000] * 12 + [300_000] * 60 + [3_000_000] * 12:
        transfer = limiter.acquire("iiif_image")
        clock.now += 1
        limiter.record_transfer("iiif_image", size, transfer)
        sent.append((clock.now, size))
    for end, _ in sent:
        assert sum(size for moment, size in sent if end - 60 < moment <= end) <= BUDGET


def test_a_request_refused_by_a_pause_gives_its_bytes_back() -> None:
    clock = Clock()
    backend = MemoryLimiterBackend(clock=clock)
    pauses = iter([5.0, 5.0, 5.0])

    def sleep(seconds: float) -> None:
        clock.now += seconds
        for pause in itertools.islice(pauses, 1):
            backend.cooldown(pause)

    limiter = RateLimiter({"global": 1.0}, image_bytes_per_minute=1000, backend=backend)
    limiter._sleep = sleep
    limiter.reserve("global")
    limiter.record_transfer("iiif_image", 400, limiter.acquire("iiif_image"))
    assert [size for _, size in backend._transfers.values()] == [400]


def test_a_wall_clock_set_back_does_not_stop_the_requests(tmp_path: Path) -> None:
    clock = Clock()
    backend = SQLiteLimiterBackend(tmp_path / "limiter.sqlite", clock=clock)
    backend.reserve(("global",), {"global": 2.0}, None)
    backend.cooldown(30)
    clock.now -= 3600
    assert backend.pause_remaining() == pytest.approx(30)
    assert backend.reserve(("global",), {"global": 2.0}, None).wait == pytest.approx(30)
    clock.now += 31
    assert backend.reserve(("global",), {"global": 2.0}, None).wait == pytest.approx(1)
    backend.close()


class _Recording:
    """Backend wrapper that records the slot of every reservation: the moment the
    backend read (its clock) plus the wait it returned. Unlike the time a process
    wakes up, the slot does not depend on how the system schedules the processes."""

    def __init__(self, inner: LimiterBackend, moments: list[float], slots: list[float]) -> None:
        self.inner, self.moments, self.slots = inner, moments, slots

    def reserve(
        self,
        keys: tuple[str, ...],
        intervals: dict[str, float],
        byte_budget: int | None,
        expected: int = 0,
    ) -> Reservation:
        reservation = self.inner.reserve(keys, intervals, byte_budget, expected)
        self.slots.append(self.moments[-1] + reservation.wait)
        return reservation

    def admitted(self, epoch: int) -> bool:
        return self.inner.admitted(epoch)

    def cooldown(self, seconds: float) -> None:
        self.inner.cooldown(seconds)

    def pause_remaining(self) -> float:
        return self.inner.pause_remaining()

    def record_transfer(self, size: int, transfer: str | None = None) -> None:
        self.inner.record_transfer(size, transfer)


def _worker(kind: str, where: str, rounds: int, queue: multiprocessing.Queue) -> None:  # type: ignore[type-arg]
    moments: list[float] = []

    def clock() -> float:
        moments.append(time.time())
        return moments[-1]

    backend: LimiterBackend
    if kind == "sqlite":
        backend = SQLiteLimiterBackend(where, clock=clock)
    else:
        import redis

        # The wall clock of this machine stands for the server clock, so that the
        # slot can be recorded; every process runs on the same machine.
        client = redis.Redis.from_url(str(REDIS_URL))
        backend = RedisLimiterBackend(client, prefix=where, clock=clock)
    slots: list[float] = []
    limiter = RateLimiter(
        {"global": 0.05}, image_bytes_per_minute=None, backend=_Recording(backend, moments, slots)
    )
    for _ in range(rounds):
        limiter.acquire("document")
    for slot in slots:
        queue.put(slot)
    if isinstance(backend, SQLiteLimiterBackend):
        backend.close()


@pytest.mark.parametrize(
    "kind",
    [
        "sqlite",
        pytest.param(
            "redis",
            marks=pytest.mark.skipif(not REDIS_URL, reason="GALLICA_TEST_REDIS_URL is not set"),
        ),
    ],
)
def test_processes_share_the_limit(kind: str, tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    where = str(tmp_path / "limiter.sqlite") if kind == "sqlite" else _redis_prefix()
    workers = [context.Process(target=_worker, args=(kind, where, 8, queue)) for _ in range(4)]
    for worker in workers:
        worker.start()
    slots = sorted(queue.get(timeout=60) for _ in range(32))
    for worker in workers:
        worker.join(timeout=60)
    gaps = [b - a for a, b in itertools.pairwise(slots)]
    # Unshared, the four processes would reserve the same slots; shared, the 32
    # slots are 0.05 s apart, whatever the scheduling of the processes. A wall-clock
    # timestamp (about 1.8e9 s) carries about 2.4e-7 s of rounding: 1e-4 s of tolerance.
    assert min(gaps) >= 0.05 - 1e-4, min(gaps)
    assert slots[-1] - slots[0] >= 31 * 0.05 - 1e-4


def test_rate_limiter_takes_one_clock(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="clock"):
        RateLimiter(backend=MemoryLimiterBackend(), clock=lambda: 0.0)
    backend = SQLiteLimiterBackend(tmp_path / "limiter.sqlite")
    limiter = RateLimiter({"global": 1.0}, backend=backend)
    assert limiter.backend is backend and limiter.reserve("document") == 0
    backend.close()


def test_a_long_transfer_does_not_erase_the_one_of_another_process(tmp_path: Path) -> None:
    """SQLite gives the number of a deleted row to the next one."""
    clock = Clock()
    path = tmp_path / "limiter.sqlite"
    slow, other = (SQLiteLimiterBackend(path, clock=clock) for _ in range(2))
    long = slow.reserve(("global",), {}, 1000, 500).transfer
    clock.now += 61  # out of the window: forgotten, while its transfer goes on
    assert other.reserve(("global",), {}, 1000, 900).transfer != long
    slow.record_transfer(0, long)
    assert other.reserve(("global",), {}, 1000, 200).wait == pytest.approx(60)
    slow.close()
    other.close()
