"""A small thread-safe cache whose entries expire.

It only spares repeated requests for facts that rarely change (the issues of a year,
the size of an image). In a long-lived process such as a server, an entry must still be
read again: a periodical being digitized gains issues.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Generic, TypeVar

K = TypeVar("K")
V = TypeVar("V")


class ExpiringCache(Generic[K, V]):
    def __init__(
        self, size: int, lifetime: float, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._size = size
        self._lifetime = lifetime
        self._clock = clock
        self._entries: dict[K, tuple[float, V]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, key: K) -> V | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if self._clock() - entry[0] >= self._lifetime:
                del self._entries[key]
                return None
            return entry[1]

    def set(self, key: K, value: V) -> None:
        with self._lock:
            self._entries.pop(key, None)
            while len(self._entries) >= self._size:
                self._entries.pop(next(iter(self._entries)))  # the oldest
            self._entries[key] = (self._clock(), value)
