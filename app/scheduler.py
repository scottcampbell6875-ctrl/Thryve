"""Runs the engine when time passes and nobody is asking.

One background thread. With real athletes it checks the clock once a minute. In the demo, time only moves
while Play is on. This suits a single process; docs/OPERATIONS.md describes the multi-worker version.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Callable

from .demo import Demo
from .engine import Engine

log = logging.getLogger("thryve.scheduler")

EVERY_SECONDS = 60.0
PLAY_SECONDS = 2.0   # one step while the demo plays
PLAY_STEPS = 72      # then it stops by itself, so a forgotten demo does not run on


class Scheduler:
    def __init__(self, engine: Engine, demo: Demo | None = None, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        """`demo` is given when time is simulated."""
        self.engine = engine
        self.demo = demo
        self._now = now
        self._left = 0
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._wanted = False        # start() was called and stop() was not
        self.last_beat: float | None = None  # monotonic time of the last finished pass

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def late(self) -> bool:
        """True when the thread should be working and is not: it died, or a pass has run for three periods.
        Reported by the health check.
        """
        if not self._wanted:
            return False
        if not self.running:
            return True
        period = PLAY_SECONDS if self.demo else EVERY_SECONDS
        idle_demo = self.demo is not None and not self.playing  # nothing to do, so no beat is expected
        return not idle_demo and self.last_beat is not None and time.monotonic() - self.last_beat > 3 * period

    @property
    def playing(self) -> bool:
        return self._left > 0

    def start(self) -> None:
        self._wanted = True
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="thryve-scheduler", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._wanted = False
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None

    def play(self, on: bool) -> None:
        self._left = PLAY_STEPS if on else 0
        self._wake.set()

    def step(self) -> None:
        """One pass. Never raises: the next pass must still happen."""
        try:
            if self.demo is None:
                if changed := self.engine.tick(self._now()):
                    log.info("re-planned %d", len(changed))
            elif self.playing:
                self._left -= 1
                if not self.demo.hour_passes():
                    self._left = 0
        except Exception as exc:
            self._left = 0
            log.error("scheduler step failed: %s", type(exc).__name__)
        finally:
            self.last_beat = time.monotonic()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.step()
            wait = None if self.demo and not self.playing else PLAY_SECONDS if self.demo else EVERY_SECONDS
            self._wake.wait(wait)
            self._wake.clear()
