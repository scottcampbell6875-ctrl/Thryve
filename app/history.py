"""One athlete's observations, indexed for reading.

A log never changes once built. Adding rows gives a new log, so a reader on another thread
always sees a complete one.
"""
from __future__ import annotations

from bisect import bisect_right
from datetime import datetime
from typing import Any, Iterable, Iterator

from .models import Observation


class ObservationLog:
    def __init__(self, rows: Iterable[Observation] = ()):
        self.rows: list[Observation] = []  # arrival order
        self.memo: dict[Any, Any] = {}     # results that depend on this exact log; dropped with it
        self._index: dict[tuple[str, bool], list[Observation]] = {}  # (metric, is baseline) -> by observation time
        self._add(rows)

    def _add(self, rows: Iterable[Observation]) -> None:
        copied = set()
        for row in rows:
            self.rows.append(row)
            key = (row.metric, row.baseline)
            if key not in copied:  # never change a list an older log still uses
                self._index[key] = list(self._index.get(key, ()))
                copied.add(key)
            bucket = self._index[key]
            # After rows with the same time, so a later arrival wins a tie.
            bucket.insert(bisect_right(bucket, row.observed_at, key=lambda o: o.observed_at), row)

    def plus(self, rows: Iterable[Observation]) -> "ObservationLog":
        new = ObservationLog()
        new.rows, new._index = list(self.rows), dict(self._index)
        new._add(rows)
        return new

    def newest_first(self, metric: str, until: datetime, baseline: bool = False) -> Iterator[Observation]:
        bucket = self._index.get((metric, baseline), [])
        for i in range(bisect_right(bucket, until, key=lambda o: o.observed_at) - 1, -1, -1):
            yield bucket[i]

    def __iter__(self) -> Iterator[Observation]:
        return iter(self.rows)

    def __len__(self) -> int:
        return len(self.rows)
