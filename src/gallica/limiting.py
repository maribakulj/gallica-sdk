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

import sqlite3
import threading
import time
from collections import deque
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


class LimiterBackend(Protocol):
    def reserve(
        self, keys: tuple[str, ...], intervals: Mapping[str, float], byte_budget: int | None
    ) -> Reservation:
        """Reserve the next slot free for every key (and, with ``byte_budget``, when
        the bytes of the last minute fall under it); advance each key by its interval."""

    def admitted(self, epoch: int) -> bool:
        """Whether a request reserved under ``epoch`` may leave now: no pause started
        since, and none is running."""

    def cooldown(self, seconds: float) -> None:
        """Start or extend a pause of ``seconds`` from now; a longer pause gets a new epoch."""

    def pause_remaining(self) -> float:
        """Seconds left in the current pause, 0 when there is none."""

    def record_transfer(self, size: int) -> None:
        """Count ``size`` transferred bytes against the image budget."""


def byte_budget_ready(transfers: Iterable[tuple[float, int]], now: float, budget: int) -> float:
    """When the bytes transferred during the minute before that moment fall under
    ``budget``, given ``(moment, size)`` transfers of the last minute, oldest first."""
    recent = [(moment, size) for moment, size in transfers if moment > now - BYTE_WINDOW_SECONDS]
    total = sum(size for _, size in recent)
    ready = now
    for moment, size in recent:
        if total < budget:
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
        self._transfers: deque[tuple[float, int]] = deque()

    def reserve(
        self, keys: tuple[str, ...], intervals: Mapping[str, float], byte_budget: int | None
    ) -> Reservation:
        with self._lock:
            now = self._clock()
            slot = _slot(now, self._pause_until, self._next_free, keys)
            if byte_budget is not None:
                while self._transfers and self._transfers[0][0] <= now - BYTE_WINDOW_SECONDS:
                    self._transfers.popleft()
                slot = max(slot, byte_budget_ready(self._transfers, now, byte_budget))
            for key in keys:
                interval = intervals.get(key, 0.0)
                if interval > 0:
                    self._next_free[key] = slot + interval
            return Reservation(slot - now, self._epoch)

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

    def record_transfer(self, size: int) -> None:
        with self._lock:
            self._transfers.append((self._clock(), size))


class SQLiteLimiterBackend:
    """State shared by the processes of one machine through a SQLite file.

    Each operation is one ``BEGIN IMMEDIATE`` transaction, so processes are
    serialized by SQLite's file lock. The clock is the wall clock (``time.time``):
    unlike the monotonic clock it means the same after a restart. Put the file on a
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

    @staticmethod
    def _pause(db: sqlite3.Connection) -> tuple[float, int]:
        until, epoch = db.execute("SELECT until, epoch FROM pause WHERE id = 0").fetchone()
        return float(until), int(epoch)

    def reserve(
        self, keys: tuple[str, ...], intervals: Mapping[str, float], byte_budget: int | None
    ) -> Reservation:
        with self._transaction() as db:
            now = self._clock()
            until, epoch = self._pause(db)
            marks = ",".join("?" * len(keys))
            next_free = dict(
                db.execute(f"SELECT key, next_free FROM slots WHERE key IN ({marks})", keys)
            )
            slot = _slot(now, until, next_free, keys)
            if byte_budget is not None:
                db.execute("DELETE FROM transfers WHERE moment <= ?", (now - BYTE_WINDOW_SECONDS,))
                transfers = db.execute("SELECT moment, size FROM transfers ORDER BY moment")
                slot = max(slot, byte_budget_ready(transfers.fetchall(), now, byte_budget))
            db.executemany(
                "INSERT OR REPLACE INTO slots VALUES (?, ?)",
                [(key, slot + intervals[key]) for key in keys if intervals.get(key, 0.0) > 0],
            )
            return Reservation(slot - now, epoch)

    def admitted(self, epoch: int) -> bool:
        with self._transaction() as db:
            until, current = self._pause(db)
            return current == epoch and self._clock() >= until

    def cooldown(self, seconds: float) -> None:
        with self._transaction() as db:
            until, epoch = self._pause(db)
            new_until = self._clock() + seconds
            if new_until > until:
                db.execute(
                    "UPDATE pause SET until = ?, epoch = ? WHERE id = 0", (new_until, epoch + 1)
                )

    def pause_remaining(self) -> float:
        with self._transaction() as db:
            until, _ = self._pause(db)
            return max(0.0, until - self._clock())

    def record_transfer(self, size: int) -> None:
        with self._transaction() as db:
            db.execute("INSERT INTO transfers VALUES (?, ?)", (self._clock(), size))

    def close(self) -> None:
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
# ARGV: moment, byte budget or '', window, then one interval per bucket.
_LUA_RESERVE = """
local t = now()
local until_, epoch = pause()
local slot = math.max(t, until_)
for i = 3, #KEYS do
  local v = tonumber(redis.call('GET', KEYS[i]))
  if v then slot = math.max(slot, v) end
end
if ARGV[2] ~= '' then
  local budget, window = tonumber(ARGV[2]), tonumber(ARGV[3])
  redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', num(t - window))
  local rows = redis.call('ZRANGE', KEYS[2], 0, -1, 'WITHSCORES')
  local sizes, total = {}, 0
  for i = 1, #rows, 2 do
    sizes[i] = tonumber(string.match(rows[i], ':(%d+)$'))
    total = total + sizes[i]
  end
  local ready = t
  for i = 1, #rows, 2 do
    if total < budget then break end
    total = total - sizes[i]
    ready = tonumber(rows[i + 1]) + window
  end
  slot = math.max(slot, ready)
end
for i = 3, #KEYS do
  local interval = tonumber(ARGV[i + 1])
  if interval > 0 then
    local ttl = math.ceil(slot + interval - t) + 3600
    redis.call('SET', KEYS[i], num(slot + interval), 'EX', string.format('%d', ttl))
  end
end
return {num(slot - t), epoch}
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

# ARGV: moment, size, window. Members are "<sequence>:<size>", unique per transfer.
_LUA_RECORD = """
local t = now()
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
        self, keys: tuple[str, ...], intervals: Mapping[str, float], byte_budget: int | None
    ) -> Reservation:
        args = [
            "" if byte_budget is None else str(byte_budget),
            repr(BYTE_WINDOW_SECONDS),
            *(repr(float(intervals.get(key, 0.0))) for key in keys),
        ]
        wait, epoch = self._call(self._reserve, args, keys)
        return Reservation(float(wait), int(epoch))

    def admitted(self, epoch: int) -> bool:
        return int(self._call(self._admitted, [str(epoch)])) == 1

    def cooldown(self, seconds: float) -> None:
        self._call(self._cooldown, [repr(float(seconds))])

    def pause_remaining(self) -> float:
        return float(self._call(self._pause_remaining, []))

    def record_transfer(self, size: int) -> None:
        self._call(self._record, [str(int(size)), repr(BYTE_WINDOW_SECONDS)])
