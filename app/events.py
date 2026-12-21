"""Domain events and the in-process bus that delivers them.

Each change writes an AthleteEvent plus an outbox entry in the same transaction (transactional outbox), so an
event is never published for a rolled-back change or lost for a saved one. The bus delivers outbox entries to
handlers outside the request:
  - idempotent per (handler, event)
  - ordered per athlete. A failing or dead-lettered event holds back that athlete's later events until it is
    retried or skipped. Types in INDEPENDENT are not ordered.
  - exponential backoff with wall-clock deadlines, then a dead letter
  - replay: a projection can be dropped and rebuilt from the full history

Re-planning after new data stays synchronous so safety never waits on a queue. In production the outbox would
feed a broker partitioned by athlete id; see docs/ARCHITECTURE.md.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from .store import Store, UnknownAthlete

log = logging.getLogger("thryve.events")

MAX_ATTEMPTS = 5
BACKOFF_SECONDS = 2.0   # doubled after each failed attempt
MOST_BACKOFF = 300.0
# Handling does not depend on order: a rejected reading changes no state and no projection reads it in
# order. Everything else is ordered per athlete.
INDEPENDENT = frozenset({"ObservationRejected"})


class AthleteEvent(BaseModel):
    """The canonical envelope. `event_id` is derived from `idempotency_key`, so the same change gets the same id."""
    event_id: str
    athlete_id: str
    event_type: str
    source_id: str
    source_type: str
    observed_at: datetime
    received_at: datetime
    schema_version: int
    correlation_id: str | None
    causation_id: str | None
    idempotency_key: str
    sequence: int          # this athlete's events are numbered 1, 2, 3 with no gaps
    payload: dict[str, Any]


Handler = Callable[[AthleteEvent, Store], None]


class DispatchReport(BaseModel):
    delivered: int = 0
    retried: int = 0
    dead: int = 0
    held: int = 0         # waiting behind an earlier event of the same athlete


class EventBus:
    def __init__(self, store: Store, clock: Callable[[], float] = time.time):
        self.store = store
        self._clock = clock
        self._handlers: dict[str, tuple[set[str], Handler, Callable[[], None] | None]] = {}
        self._lock = threading.Lock()   # one dispatch at a time
        self._kick = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        store.after_commit.append(self._kick.set)

    def subscribe(self, name: str, types: set[str], handler: Handler, reset: Callable[[], None] | None = None) -> None:
        """`reset` drops the handler's projection, for a replay."""
        self._handlers[name] = (types, handler, reset)

    def dispatch(self, limit: int = 500) -> DispatchReport:
        report = DispatchReport()
        with self._lock:
            now = self._clock()
            blocked: set[str] = set()
            for seq, athlete_id, status, attempts, next_at, body in self.store.pending(limit):
                event = AthleteEvent.model_validate(body)
                ordered = event.event_type not in INDEPENDENT
                if status == "dead":
                    if ordered:
                        blocked.add(athlete_id)  # unresolved: nothing after it may overtake it
                    continue
                if (ordered and athlete_id in blocked) or next_at > now:
                    if ordered:
                        blocked.add(athlete_id)
                    report.held += 1
                    continue
                try:
                    self._deliver(event)
                except Exception as exc:  # one handler's failure must not stop the others, or other athletes
                    attempts += 1
                    dead = attempts >= MAX_ATTEMPTS
                    wait = min(MOST_BACKOFF, BACKOFF_SECONDS * 2 ** (attempts - 1))
                    self.store.failed(seq, attempts, now + wait, type(exc).__name__, dead)
                    log.warning("event %s %s: %s", event.event_type, "dead-lettered" if dead else "will be retried",
                                type(exc).__name__)
                    if ordered:
                        blocked.add(athlete_id)
                    report.dead += dead
                    report.retried += not dead
                    continue
                self.store.delivered(seq)
                report.delivered += 1
        return report

    def _deliver(self, event: AthleteEvent) -> None:
        for name, (types, handler, _) in self._handlers.items():
            if types and event.event_type not in types:
                continue
            if self.store.was_handled(name, event.athlete_id, event.event_id):
                continue  # delivered before; a redelivery changes nothing
            try:
                with self.store.transaction():  # the handler's writes and the "handled" mark commit together
                    handler(event, self.store)
                    self.store.mark_handled(name, event.athlete_id, event.event_id)
            except UnknownAthlete:
                continue  # the athlete was erased after the event was read: nothing to do

    def rebuild(self, name: str) -> DispatchReport:
        """Replay: drop one projection and rebuild it from every stored event, in order."""
        types, handler, reset = self._handlers[name]
        with self._lock:
            if reset:
                reset()
            self.store.forget_handler(name)
            report = DispatchReport()
            after = 0
            while batch := self.store.domain_events(after=after, limit=500):
                for seq, body in batch:
                    event = AthleteEvent.model_validate(body)
                    if not types or event.event_type in types:
                        with self.store.transaction():
                            handler(event, self.store)
                            self.store.mark_handled(name, event.athlete_id, event.event_id)
                        report.delivered += 1
                    after = seq
        return report

    def health(self) -> dict[str, Any]:
        counts = self.store.outbox()
        return {"pending": counts.get("pending", 0), "delivered": counts.get("delivered", 0), "dead": counts.get("dead", 0),
                "skipped": counts.get("skipped", 0),
                "handlers": sorted(self._handlers), "running": self.running}

    # The background dispatcher -------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if not self.running:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="thryve-events", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._kick.set()
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.dispatch()
            except Exception as exc:
                log.error("dispatch failed: %s", type(exc).__name__)
            self._kick.wait(BACKOFF_SECONDS)  # woken by a commit that wrote events; otherwise to retry
            self._kick.clear()


# ---- The notifications projection -------------------------------------------------------------

NOTIFY = {"RecommendationGenerated", "HumanReviewRequired", "ScheduleChanged", "RiskDetected", "TrainingCompleted",
          "ConsentGranted", "ConsentRevoked", "DataConflictDetected", "ObservationRejected", "TrainingBlockStarted",
          "TrainingBlockReviewed"}
FOR_GUARDIAN = {"HumanReviewRequired", "ScheduleChanged", "ConsentGranted", "ConsentRevoked"}  # schedule, safety, consent


def notify(event: AthleteEvent, store: Store) -> None:
    """What the athlete (and, for schedule, safety and consent, a linked guardian) is told. Private signals are never
    described: the event itself does not carry them."""
    p = event.payload
    text = {
        "RecommendationGenerated": lambda: f"Your plan was updated to version {p['version']}.",
        "HumanReviewRequired": lambda: "A qualified person has been asked to look before any high-impact work.",
        "ScheduleChanged": lambda: (f"The game schedule changed: {len(p['games'])} game{'s' if len(p['games']) != 1 else ''} "
                                    "in the plan's view." if p["games"] else "The game schedule changed: no games in the next 12 hours."),
        "RiskDetected": lambda: "A private wellbeing signal was noted." if p.get("private") else f"New today: {p['evidence']}.",
        "TrainingCompleted": lambda: "A planned session was marked done.",
        "ConsentGranted": lambda: f"Consent given: {p.get('purpose', '').replace('_', ' ')}.",
        "ConsentRevoked": lambda: f"Consent withdrawn: {p.get('purpose', '').replace('_', ' ')}.",
        "DataConflictDetected": lambda: f"Your sources disagree about {p['title'].lower()}. The cautious reading is used until a person looks.",
        "ObservationRejected": lambda: f"A reading was not accepted: {p['reason']}.",
        "TrainingBlockStarted": lambda: "A training block started. Its sessions now feed the daily plan.",
        "TrainingBlockReviewed": lambda: "A training block was reviewed and closed.",
    }[event.event_type]()
    body = {"at": event.received_at.isoformat(), "type": event.event_type, "text": text, "sequence": event.sequence}
    store.add_notification(event.athlete_id, event.idempotency_key, "athlete", body)
    if event.event_type in FOR_GUARDIAN:
        store.add_notification(event.athlete_id, event.idempotency_key, "guardian", body)
