"""Shared state of the rate limiter (roadmap B5).

:class:`~gallica.RateLimiter` decides *when* a request may leave; a backend keeps
the state that every client sharing the limit must see: the next free slot of each
bucket, the pause asked by the gateway (with an epoch that invalidates waiting
reservations), and the bytes recently transferred for the image budget.

- :class:`MemoryLimiterBackend` (default): the threads of one process.
- :class:`SQLiteLimiterBackend`: the processes of one machine, through a SQLite
  file locked for each operation; no dependency beyond the standard library.
- :class:`RedisLimiterBackend`: several machines (behind one public address), through
  a Redis server; each operation is one Lua script, timed by the server's clock.

Every operation is atomic, so the same properties hold for all three
(tests/test_limiter_backends.py).
"""

from __future__ import annotations

import itertools
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

#: The image byte budget counts the bytes of the last minute (sliding window).
BYTE_WINDOW_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class Reservation:
    #: Seconds to wait before the reserved slot.
    wait: float
    #: Pause epoch when the slot was reserved; a later pause invalidates the slot.
    epoch: int
    #: Name of the transfer whose expected bytes were counted, for ``record_transfer``.
    transfer: str | None = None


class LimiterBackend(Protocol):
    def reserve(
        self,
        keys: tuple[str, ...],
        intervals: Mapping[str, float],
        byte_budget: int | None,
        expected: int = 0,
    ) -> Reservation:
        """Reserve the next slot free for every key and advance each key by its interval.

        With ``byte_budget``, the slot also waits until ``expected`` more bytes fit in
        the budget of the minute before it; they are counted at once, so transfers under
        way are known to the other threads or processes, and
        :meth:`record_transfer` puts the real size in their place."""

    def admitted(self, epoch: int) -> bool:
        """Whether a request reserved under ``epoch`` may leave now: no pause started
        since, and none is running."""

    def cooldown(self, seconds: float) -> None:
        """Start or extend a pause of ``seconds`` from now; a longer pause gets a new epoch."""

    def pause_remaining(self) -> float:
        """Seconds left in the current pause, 0 when there is none."""

    def record_transfer(self, size: int, transfer: str | None = None) -> None:
        """Count ``size`` transferred bytes against the image budget, now, in place of the
        bytes expected by the reservation of that ``transfer``."""


def byte_budget_ready(
    transfers: Iterable[tuple[float, int]], slot: float, budget: int, expected: int = 0
) -> float:
    """The first moment from ``slot`` on when ``expected`` more bytes (at least one) fit
    in ``budget`` with the ``(moment, size)`` transfers of the minute before it. A
    transfer larger than the whole budget waits for an empty minute."""
    recent = sorted(item for item in transfers if item[0] > slot - BYTE_WINDOW_SECONDS)
    total = sum(size for _, size in recent)
    ready = slot
    for moment, size in recent:
        if total + max(1, expected) <= budget:
            break
        total -= size
        ready = moment + BYTE_WINDOW_SECONDS
    return ready


def _slot(
    now: float, pause_until: float, next_free: Mapping[str, float], keys: tuple[str, ...]
) -> float:
    slot = max(now, pause_until)
    for key in keys:
        slot = max(slot, next_free.get(key, now))
    return slot


class MemoryLimiterBackend:
    """State of one process, shared by its threads."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._next_free: dict[str, float] = {}
        self._pause_until = 0.0
        self._epoch = 0
        self._transfers: dict[str, tuple[float, int]] = {}
        self._names = itertools.count(1)

    def reserve(
        self,
        keys: tuple[str, ...],
        intervals: Mapping[str, float],
        byte_budget: int | None,
        expected: int = 0,
    ) -> Reservation:
        with self._lock:
            now = self._clock()
            slot = _slot(now, self._pause_until, self._next_free, keys)
            transfer = None
            if byte_budget is not None:
                self._forget(now)
                slot = byte_budget_ready(self._transfers.values(), slot, byte_budget, expected)
                if expected > 0:
                    transfer = str(next(self._names))
                    self._transfers[transfer] = (slot, expected)
            for key in keys:
                interval = intervals.get(key, 0.0)
                if interval > 0:
                    self._next_free[key] = slot + interval
            return Reservation(slot - now, self._epoch, transfer)

    def _forget(self, now: float) -> None:
        for name, (moment, _) in list(self._transfers.items()):
            if moment <= now - BYTE_WINDOW_SECONDS:
                del self._transfers[name]

    def admitted(self, epoch: int) -> bool:
        with self._lock:
            return self._epoch == epoch and self._clock() >= self._pause_until

    def cooldown(self, seconds: float) -> None:
        with self._lock:
            until = self._clock() + seconds
            if until > self._pause_until:
                self._pause_until = until
                self._epoch += 1

    def pause_remaining(self) -> float:
        with self._lock:
            return max(0.0, self._pause_until - self._clock())

    def record_transfer(self, size: int, transfer: str | None = None) -> None:
        with self._lock:
            if transfer is not None:
                self._transfers.pop(transfer, None)
            if size > 0:
                self._transfers[str(next(self._names))] = (self._clock(), size)


#: A wall clock that went back by more than this was set back; less is jitter.
_CLOCK_SET_BACK = 5.0


class SQLiteLimiterBackend:
    """State shared by the processes of one machine through a SQLite file.

    Each operation is one ``BEGIN IMMEDIATE`` transaction, so processes are
    serialized by SQLite's file lock. The clock is the wall clock (``time.time``):
    unlike the monotonic clock it means the same after a restart. An error of SQLite
    (a full disk, a file that is not a database) is raised as it is. Put the file on a
    local disk (file locks are unreliable on some network file systems), and open
    the backend in each process rather than inheriting it through ``fork``.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        clock: Callable[[], float] = time.time,
        timeout: float = 30.0,
    ) -> None:
        self.path = Path(path)
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(
            self.path, timeout=timeout, isolation_level=None, check_same_thread=False
        )
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS slots (key TEXT PRIMARY KEY, next_free REAL NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS pause "
                "(id INTEGER PRIMARY KEY CHECK (id = 0), until REAL NOT NULL, epoch INTEGER NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO pause VALUES (0, 0, 0)")
            db.execute(
                "CREATE TABLE IF NOT EXISTS transfers (moment REAL NOT NULL, size INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS seen "
                "(id INTEGER PRIMARY KEY CHECK (id = 0), moment REAL NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO seen VALUES (0, 0)")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _now(self, db: sqlite3.Connection) -> float:
        """The wall clock; when it was set back, what is stored moves back with it, or
        every request would wait until the clock catches up."""
        now = self._clock()
        (seen,) = db.execute("SELECT moment FROM seen WHERE id = 0").fetchone()
        back = seen - now
        if back > _CLOCK_SET_BACK:
            db.execute("UPDATE slots SET next_free = next_free - ?", (back,))
            db.execute("UPDATE pause SET until = until - ?", (back,))
            db.execute("UPDATE transfers SET moment = moment - ?", (back,))
        if now > seen or back > _CLOCK_SET_BACK:
            db.execute("UPDATE seen SET moment = ? WHERE id = 0", (now,))
        return now

    @staticmethod
    def _pause(db: sqlite3.Connection) -> tuple[float, int]:
        until, epoch = db.execute("SELECT until, epoch FROM pause WHERE id = 0").fetchone()
        return float(until), int(epoch)

    @staticmethod
    def _add(db: sqlite3.Connection, moment: float, size: int) -> int:
        """Count a transfer and return its name: drawn at random, because SQLite gives
        the number of a deleted row to the next one, and a transfer longer than the
        window would then erase that of another process."""
        name = secrets.randbits(62)
        db.execute("INSERT INTO transfers (rowid, moment, size) VALUES (?, ?, ?)", (name, moment, size))
        return name

    def reserve(
        self,
        keys: tuple[str, ...],
        intervals: Mapping[str, float],
        byte_budget: int | None,
        expected: int = 0,
    ) -> Reservation:
        with self._transaction() as db:
            now = self._now(db)
            until, epoch = self._pause(db)
            marks = ",".join("?" * len(keys))
            next_free = dict(
                db.execute(f"SELECT key, next_free FROM slots WHERE key IN ({marks})", keys)
            )
            slot = _slot(now, until, next_free, keys)
            transfer = None
            if byte_budget is not None:
                db.execute("DELETE FROM transfers WHERE moment <= ?", (now - BYTE_WINDOW_SECONDS,))
                transfers = db.execute("SELECT moment, size FROM transfers").fetchall()
                slot = byte_budget_ready(transfers, slot, byte_budget, expected)
                if expected > 0:
                    transfer = str(self._add(db, slot, expected))
            db.executemany(
                "INSERT OR REPLACE INTO slots VALUES (?, ?)",
                [(key, slot + intervals[key]) for key in keys if intervals.get(key, 0.0) > 0],
            )
            return Reservation(slot - now, epoch, transfer)

    def admitted(self, epoch: int) -> bool:
        with self._lock:  # one SELECT: no need for the write lock of the file
            until, current = self._pause(self._db)
        return current == epoch and self._clock() >= until

    def cooldown(self, seconds: float) -> None:
        with self._transaction() as db:
            until, epoch = self._pause(db)
            new_until = self._now(db) + seconds
            if new_until > until:
                db.execute(
                    "UPDATE pause SET until = ?, epoch = ? WHERE id = 0", (new_until, epoch + 1)
                )

    def pause_remaining(self) -> float:
        with self._lock:
            until, _ = self._pause(self._db)
        if until <= self._clock():
            return 0.0
        with self._transaction() as db:
            now = self._now(db)
            until, _ = self._pause(db)
            return max(0.0, until - now)

    def record_transfer(self, size: int, transfer: str | None = None) -> None:
        with self._transaction() as db:
            if transfer is not None:
                db.execute("DELETE FROM transfers WHERE rowid = ?", (int(transfer),))
            if size > 0:
                self._add(db, self._now(db), size)

    def close(self) -> None:
        with self._lock:
            self._db.close()


#: Lua shared by the Redis scripts. ``ARGV[1]`` is the moment given by a test clock,
#: or empty for the server clock. Numbers are stored with 17 significant digits, so
#: a timestamp keeps its microseconds (``tostring`` keeps 14).
_LUA_PRELUDE = """
local function now()
  if ARGV[1] ~= '' then return tonumber(ARGV[1]) end
  local t = redis.call('TIME')
  return tonumber(t[1]) + tonumber(t[2]) / 1000000
end
local function num(x) return string.format('%.17g', x) end
local function pause()
  local p = redis.call('HMGET', KEYS[1], 'until', 'epoch')
  return tonumber(p[1]) or 0, tonumber(p[2]) or 0
end
"""

# KEYS: pause hash, transfers sorted set, then one slot key per bucket.
# ARGV: moment, byte budget or '', window, expected bytes, then one interval per bucket.
_LUA_RESERVE = """
local t = now()
local until_, epoch = pause()
local slot = math.max(t, until_)
for i = 3, #KEYS do
  local v = tonumber(redis.call('GET', KEYS[i]))
  if v then slot = math.max(slot, v) end
end
local transfer = ''
if ARGV[2] ~= '' then
  local budget, window, expected = tonumber(ARGV[2]), tonumber(ARGV[3]), tonumber(ARGV[4])
  redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', num(t - window))
  local rows = redis.call('ZRANGEBYSCORE', KEYS[2], '(' .. num(slot - window), '+inf', 'WITHSCORES')
  local sizes, total = {}, 0
  for i = 1, #rows, 2 do
    sizes[i] = tonumber(string.match(rows[i], ':(%d+)$'))
    total = total + sizes[i]
  end
  for i = 1, #rows, 2 do
    if total + math.max(1, expected) <= budget then break end
    total = total - sizes[i]
    slot = tonumber(rows[i + 1]) + window
  end
  if expected > 0 then
    transfer = redis.call('HINCRBY', KEYS[1], 'seq', 1) .. ':' .. ARGV[4]
    redis.call('ZADD', KEYS[2], num(slot), transfer)
    redis.call('EXPIRE', KEYS[2], string.format('%d', math.ceil(slot - t + window) + 3600))
  end
end
for i = 3, #KEYS do
  local interval = tonumber(ARGV[i + 2])
  if interval > 0 then
    local ttl = math.ceil(slot + interval - t) + 3600
    redis.call('SET', KEYS[i], num(slot + interval), 'EX', string.format('%d', ttl))
  end
end
return {num(slot - t), epoch, transfer}
"""

# ARGV: moment, epoch of the reservation.
_LUA_ADMITTED = """
local until_, epoch = pause()
if epoch == tonumber(ARGV[2]) and now() >= until_ then return 1 end
return 0
"""

# ARGV: moment, seconds.
_LUA_COOLDOWN = """
local until_ = pause()
local new = now() + tonumber(ARGV[2])
if new > until_ then
  redis.call('HSET', KEYS[1], 'until', num(new))
  redis.call('HINCRBY', KEYS[1], 'epoch', 1)
end
return 0
"""

# ARGV: moment.
_LUA_PAUSE_REMAINING = """
local until_ = pause()
return num(math.max(0, until_ - now()))
"""

# ARGV: moment, size, window, reserved transfer or ''. Members are "<sequence>:<size>",
# unique per transfer.
_LUA_RECORD = """
local t = now()
if ARGV[4] ~= '' then redis.call('ZREM', KEYS[2], ARGV[4]) end
if tonumber(ARGV[2]) <= 0 then return 0 end
local seq = redis.call('HINCRBY', KEYS[1], 'seq', 1)
redis.call('ZADD', KEYS[2], num(t), seq .. ':' .. ARGV[2])
redis.call('EXPIRE', KEYS[2], string.format('%d', math.ceil(tonumber(ARGV[3])) + 3600))
return 0
"""


class RedisClient(Protocol):
    """What the backend needs from a Redis client: ``redis.Redis`` (redis-py) and
    clients with the same ``register_script`` (valkey-py) fit."""

    def register_script(self, script: str) -> Any: ...


class RedisLimiterBackend:
    """State shared through a Redis server, for clients on several machines.

    The quotas are counted per public address: share one backend between the
    machines that leave through the same address. Each operation is one Lua script,
    so it is atomic on the server, and its moment is the server's clock (``TIME``):
    the machines' own clocks may disagree. The keys share the hash tag of
    ``prefix``, so they stay on one node of a Redis Cluster. Slot and transfer keys
    expire an hour after they stop mattering; the pause and its epoch stay.

    ``clock`` replaces the server clock, for tests only.
    """

    def __init__(
        self,
        client: RedisClient,
        *,
        prefix: str = "{gallica-limiter}",
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.prefix = prefix
        self._clock = clock
        self._pause_key = f"{prefix}:pause"
        self._transfers_key = f"{prefix}:transfers"
        self._reserve = client.register_script(_LUA_PRELUDE + _LUA_RESERVE)
        self._admitted = client.register_script(_LUA_PRELUDE + _LUA_ADMITTED)
        self._cooldown = client.register_script(_LUA_PRELUDE + _LUA_COOLDOWN)
        self._pause_remaining = client.register_script(_LUA_PRELUDE + _LUA_PAUSE_REMAINING)
        self._record = client.register_script(_LUA_PRELUDE + _LUA_RECORD)

    def _moment(self) -> str:
        return "" if self._clock is None else repr(float(self._clock()))

    def _call(self, script: Any, args: list[str], slots: tuple[str, ...] = ()) -> Any:
        keys = [self._pause_key, self._transfers_key, *(f"{self.prefix}:slot:{k}" for k in slots)]
        return script(keys=keys, args=[self._moment(), *args])

    def reserve(
        self,
        keys: tuple[str, ...],
        intervals: Mapping[str, float],
        byte_budget: int | None,
        expected: int = 0,
    ) -> Reservation:
        args = [
            "" if byte_budget is None else str(byte_budget),
            repr(BYTE_WINDOW_SECONDS),
            str(int(expected)),
            *(repr(float(intervals.get(key, 0.0))) for key in keys),
        ]
        wait, epoch, transfer = self._call(self._reserve, args, keys)
        name = transfer.decode() if isinstance(transfer, bytes) else str(transfer)
        return Reservation(float(wait), int(epoch), name or None)

    def admitted(self, epoch: int) -> bool:
        return int(self._call(self._admitted, [str(epoch)])) == 1

    def cooldown(self, seconds: float) -> None:
        self._call(self._cooldown, [repr(float(seconds))])

    def pause_remaining(self) -> float:
        return float(self._call(self._pause_remaining, []))

    def record_transfer(self, size: int, transfer: str | None = None) -> None:
        self._call(self._record, [str(int(size)), repr(BYTE_WINDOW_SECONDS), transfer or ""])
