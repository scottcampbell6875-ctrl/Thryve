"""SQLite persistence. History is append-only, enforced by database triggers.

Rows can be deleted only while a recorded erasure request exists for that athlete. Because history only
grows, reads cache what they parsed and fetch just the new rows.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable

from .ai import AICall
from .history import ObservationLog
from .models import Athlete, AuditEntry, Observation, Person, Plan, Record, SourceEvent, on_own_clock

SCHEMA_VERSION = 6
CACHED_ATHLETES = 256

SCHEMA = """
CREATE TABLE IF NOT EXISTS athletes (id TEXT PRIMARY KEY, body TEXT NOT NULL, clock TEXT NOT NULL, review_at TEXT);
CREATE INDEX IF NOT EXISTS athletes_due ON athletes (review_at);
CREATE TABLE IF NOT EXISTS events (
    athlete_id TEXT NOT NULL, event_id TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY (athlete_id, event_id));
CREATE TABLE IF NOT EXISTS rejected_events (
    seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, body TEXT NOT NULL, reason TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS observations (seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS observations_by_athlete ON observations (athlete_id, seq);
CREATE TABLE IF NOT EXISTS plans (
    athlete_id TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY (athlete_id, version));
CREATE TABLE IF NOT EXISTS records (
    seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS records_in_order ON records (athlete_id, seq);
CREATE INDEX IF NOT EXISTS rejected_by_athlete ON rejected_events (athlete_id);
CREATE TABLE IF NOT EXISTS audit (seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_by_athlete ON audit (athlete_id, seq);
CREATE TABLE IF NOT EXISTS people (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS erasures (athlete_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS erasure_receipts (receipt TEXT PRIMARY KEY, erased_at TEXT NOT NULL, rows_deleted INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS revoked_sessions (token TEXT PRIMARY KEY, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ai_calls (seq INTEGER PRIMARY KEY, at TEXT NOT NULL, body TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ai_calls_by_time ON ai_calls (at);
CREATE TABLE IF NOT EXISTS rule_sets (id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS domain_events (
    seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, key TEXT NOT NULL, body TEXT NOT NULL, UNIQUE (athlete_id, key));
CREATE INDEX IF NOT EXISTS domain_events_by_athlete ON domain_events (athlete_id, seq);
CREATE TABLE IF NOT EXISTS outbox (
    seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
    next_at REAL NOT NULL DEFAULT 0, error TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS outbox_by_status ON outbox (status, seq);
CREATE TABLE IF NOT EXISTS handled (
    handler TEXT NOT NULL, athlete_id TEXT NOT NULL, event_id TEXT NOT NULL, PRIMARY KEY (handler, athlete_id, event_id));
CREATE TABLE IF NOT EXISTS notifications (
    seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, event_key TEXT NOT NULL, audience TEXT NOT NULL, body TEXT NOT NULL,
    UNIQUE (athlete_id, event_key, audience));
CREATE INDEX IF NOT EXISTS notifications_by_athlete ON notifications (athlete_id, seq);
"""
# Append-only tables, and what makes a row the same row. An insert may not replace one that exists.
SAME_ROW = {
    "events": "athlete_id = NEW.athlete_id AND event_id = NEW.event_id OR rowid = NEW.rowid",
    "observations": "seq = NEW.seq",
    "plans": "athlete_id = NEW.athlete_id AND version = NEW.version OR rowid = NEW.rowid",
    "records": "seq = NEW.seq",
    "audit": "seq = NEW.seq",
    "domain_events": "seq = NEW.seq OR (athlete_id = NEW.athlete_id AND key = NEW.key)",
}
APPEND_ONLY = tuple(SAME_ROW)
NO_ATHLETE = "no such athlete"
ATHLETE_TABLES = (*APPEND_ONLY, "rejected_events", "notifications")
DELIVERY_TABLES = ("outbox", "handled")  # how far each event has been delivered: no content, erased with the athlete
# Record kinds that are domain events of their own, and the event type each becomes.
RECORD_EVENTS = {"consent": "Consent", "goal": "GoalChanged", "block": "TrainingBlockStarted",
                 "learning": "TrainingBlockReviewed", "coach": "CoachSwitched", "dispute": "ReadingDisputed",
                 "season": "SeasonSet", "focus": "FocusChanged", "achievement": "AchievementChanged",
                 "device": "DeviceRegistrationChanged"}


def event_id(athlete_id: str, key: str) -> str:
    """Stable and unique across athletes: the same change always gets the same id, two athletes never share one."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"thryve:{athlete_id}:{key}"))


class VersionConflict(Exception):
    """The caller acted on an older state of the athlete than the one stored now."""

    def __init__(self, expected: str, current: str):
        super().__init__(f"The athlete's state changed since revision {expected}; it is now {current}. Reload and try again.")
        self.expected, self.current = expected, current


class UnknownAthlete(KeyError):
    """Also raised when the athlete was erased while a request was running."""


class Store:
    def __init__(self, path: str = ":memory:"):
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._lock = threading.RLock()
        self._depth = 0
        self.correlation: str | None = None    # shared by every domain event written in one transaction
        self._emitted = False
        self.after_commit: list[Callable[[], None]] = []  # told when a transaction that wrote domain events commits
        self._cache: OrderedDict[str, dict[str, tuple[int, Any]]] = OrderedDict()  # athlete -> table -> (last row, value)
        # Clock provider. None means simulated time, which moves only when the demo moves it. With real
        # athletes it is the wall clock, so requests, tasks and freshness checks all use the present.
        self.now: Callable[[], datetime] | None = None
        if path != ":memory:":
            self._db.execute("PRAGMA locking_mode = EXCLUSIVE")  # a second process would miss this one's cache and order
        self._db.execute("PRAGMA secure_delete = ON")  # erased rows are overwritten, not just unlinked
        try:
            with self.transaction():
                self._migrate()
        except BaseException as exc:
            self._db.close()
            if isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc):
                raise RuntimeError(f"{path} is already open in another process") from None
            raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _migrate(self) -> None:
        """Brings an older file up to date, and refuses one written by a newer version."""
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"This database uses schema {version}, and this version of Thryve knows up to {SCHEMA_VERSION}")
        columns = [row[1] for row in self._db.execute("PRAGMA table_info(athletes)")]
        if columns and "review_at" not in columns:
            self._db.execute("ALTER TABLE athletes ADD COLUMN review_at TEXT")
        moved = self._set_aside_v5() if 0 < version < 6 else []
        if moved:
            self._tables()  # new tables first, without triggers, so the old rows copy across as they are
            self._copy_v5(moved)
        self._create()
        self._guard_rejected()
        self._db.execute("DROP INDEX IF EXISTS records_by_athlete")  # replaced by records_in_order
        self._db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    # Schema 6 made event identity per athlete. Before that, two athletes with the same local key
    # ("plan:1", "observation:<event id>") shared one slot and the second event was dropped.
    V5_TABLES = ("domain_events", "handled", "notifications")

    def _set_aside_v5(self) -> list[str]:
        existing = {r[0] for r in self._db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        moved = [t for t in self.V5_TABLES if t in existing]
        for table in moved:
            self._db.execute(f"ALTER TABLE {table} RENAME TO {table}_v5")
        return moved

    def _copy_v5(self, moved: list[str]) -> None:
        if "domain_events" in moved:
            self._db.execute("INSERT INTO domain_events (seq, athlete_id, key, body) SELECT seq, athlete_id, key, body FROM domain_events_v5")
        if "handled" in moved:  # the old rows named the idempotency key; the new ones name the event id derived from it
            for handler, key, athlete in self._db.execute("SELECT handler, event_key, athlete_id FROM handled_v5").fetchall():
                self._db.execute("INSERT OR IGNORE INTO handled VALUES (?,?,?)", (handler, athlete, event_id(athlete, key)))
        if "notifications" in moved:
            self._db.execute("INSERT INTO notifications SELECT * FROM notifications_v5")
        for table in moved:
            self._db.execute(f"DROP TABLE {table}_v5")

    def _tables(self) -> None:
        for statement in SCHEMA.split(";"):  # not executescript, which would commit an open transaction
            self._db.execute(statement)

    def _create(self) -> None:
        self._tables()
        for table, same in SAME_ROW.items():
            self._db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_replace BEFORE INSERT ON {table} "  # INSERT OR REPLACE skips delete triggers
                             f"WHEN EXISTS (SELECT 1 FROM {table} WHERE {same}) BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")
            if table != "audit":  # the database itself refuses athlete data for an athlete who does not exist (or was erased)
                self._db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_needs_athlete BEFORE INSERT ON {table} "
                                 f"WHEN NOT EXISTS (SELECT 1 FROM athletes WHERE id = NEW.athlete_id) "
                                 f"BEGIN SELECT RAISE(ABORT, '{NO_ATHLETE}'); END")
            for verb, unless in (("UPDATE", ""), ("DELETE", "WHEN NOT EXISTS (SELECT 1 FROM erasures WHERE athlete_id = OLD.athlete_id) ")):
                self._db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_no_{verb.lower()} BEFORE {verb} ON {table} {unless}"
                                 f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END")

    def _guard_rejected(self) -> None:
        for table in ("rejected_events", "notifications", "outbox", "handled"):
            self._db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_needs_athlete BEFORE INSERT ON {table} "
                             f"WHEN NOT EXISTS (SELECT 1 FROM athletes WHERE id = NEW.athlete_id) "
                             f"BEGIN SELECT RAISE(ABORT, '{NO_ATHLETE}'); END")

    @contextmanager
    def transaction(self):
        """One writer at a time; everything commits together or not at all. Nested use joins the outer one."""
        with self._lock:
            if self._depth:
                yield
                return
            self._db.execute("BEGIN IMMEDIATE")
            self._depth = 1
            self.correlation, self._emitted = uuid.uuid4().hex, False
            try:
                yield
            except BaseException as exc:
                self._db.execute("ROLLBACK")
                self._cache.clear()  # it may hold rows that no longer exist
                if isinstance(exc, sqlite3.IntegrityError) and NO_ATHLETE in str(exc):
                    # A write that was allowed before an erasure and arrived after it: nothing is left behind.
                    raise UnknownAthlete("the athlete no longer exists") from exc
                raise
            else:
                self._db.execute("COMMIT")
                if self._emitted:
                    for listener in self.after_commit:
                        listener()
            finally:
                self._depth = 0
                self.correlation = None

    def _all(self, sql: str, *args) -> list[tuple]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _grow(self, table: str, order: str, athlete_id: str, empty: Any, extend: Callable[[Any, list[str]], Any]) -> Any:
        """The athlete's rows as one value, parsing only those added since the last call."""
        with self._lock:
            held = self._cache.setdefault(athlete_id, {})
            self._cache.move_to_end(athlete_id)
            if len(self._cache) > CACHED_ATHLETES:
                self._cache.popitem(last=False)
            last, value = held.get(table, (0, empty))
            rows = self._all(f"SELECT {order}, body FROM {table} WHERE athlete_id=? AND {order}>? ORDER BY {order}", athlete_id, last)
            if rows:
                value = extend(value, [r[1] for r in rows])
                held[table] = (rows[-1][0], value)
            return value

    def wipe(self) -> None:
        """Demo reset only. Drops the tables rather than weakening the append-only rule."""
        with self.transaction():
            self._cache.clear()
            for table in ("athletes", "people", "erasures", "erasure_receipts", *ATHLETE_TABLES, *DELIVERY_TABLES):
                self._db.execute(f"DROP TABLE IF EXISTS {table}")
            self._create()
            self._guard_rejected()

    def add_athlete(self, athlete: Athlete, clock: datetime) -> None:
        self._db.execute("INSERT INTO athletes (id, body, clock) VALUES (?,?,?)", (athlete.id, athlete.model_dump_json(), clock.isoformat()))

    def athlete(self, athlete_id: str) -> tuple[Athlete, datetime]:
        rows = self._all("SELECT body, clock FROM athletes WHERE id=?", athlete_id)
        if not rows:
            raise UnknownAthlete(athlete_id)
        clock = datetime.fromisoformat(rows[0][1])
        if self.now is not None:  # real time never runs backwards, and a stored clock never holds it back
            clock = max(clock, self.now().astimezone(clock.tzinfo))
        athlete = Athlete.model_validate_json(rows[0][0])
        clock = on_own_clock(clock, athlete.timezone, clock.tzinfo)  # today's offset, after a daylight-saving change too
        return athlete.on(clock.date()), clock

    def clock(self, athlete_id: str) -> datetime:
        """The athlete's "now", on their own clock. Raises UnknownAthlete."""
        return self.athlete(athlete_id)[1]

    def athletes(self) -> list[str]:
        return [r[0] for r in self._all("SELECT id FROM athletes ORDER BY id")]

    def set_clock(self, athlete_id: str, clock: datetime) -> None:
        with self.transaction():
            self._db.execute("UPDATE athletes SET clock=? WHERE id=?", (clock.isoformat(), athlete_id))

    def set_review(self, athlete_id: str, at: datetime | None) -> None:
        """When the plan next goes out of date by itself, or None to pause. Stored in UTC so that text order is time order."""
        with self.transaction():
            self._db.execute("UPDATE athletes SET review_at=? WHERE id=?", (_utc(at) if at else None, athlete_id))

    def due(self, now: datetime) -> list[str]:
        return [r[0] for r in self._all("SELECT id FROM athletes WHERE review_at<=? ORDER BY review_at", _utc(now))]

    def event(self, athlete_id: str, event_id: str) -> SourceEvent | None:
        rows = self._all("SELECT body FROM events WHERE athlete_id=? AND event_id=?", athlete_id, event_id)
        return SourceEvent.model_validate_json(rows[0][0]) if rows else None

    def add_event(self, athlete_id: str, event: SourceEvent, observations: list[Observation]) -> None:
        self._db.execute("INSERT INTO events VALUES (?,?,?)", (athlete_id, event.event_id, event.model_dump_json()))
        self._db.executemany("INSERT INTO observations (athlete_id, body) VALUES (?,?)",
                             [(athlete_id, o.model_dump_json()) for o in observations])

    def add_rejected(self, athlete_id: str, event: SourceEvent, reason: str) -> None:
        """Kept once, however many times the sender retries."""
        row = (athlete_id, event.model_dump_json(), reason)
        if not self._all("SELECT 1 FROM rejected_events WHERE athlete_id=? AND body=? AND reason=?", *row):
            self._db.execute("INSERT INTO rejected_events (athlete_id, body, reason) VALUES (?,?,?)", row)

    def observations(self, athlete_id: str) -> ObservationLog:
        return self._grow("observations", "seq", athlete_id, ObservationLog(),
                          lambda log, rows: log.plus(Observation(**json.loads(r)) for r in rows))

    def add_plan(self, plan: Plan) -> None:
        self._db.execute("INSERT INTO plans VALUES (?,?,?)", (plan.athlete_id, plan.version, plan.model_dump_json()))

    def save_rules(self, rules_id: str, body: str) -> None:
        """The full rule and coach files behind a plan. They hold no athlete data, so erasure leaves them."""
        self._db.execute("INSERT OR IGNORE INTO rule_sets VALUES (?,?)", (rules_id, body))

    def rules(self, rules_id: str) -> str | None:
        rows = self._all("SELECT body FROM rule_sets WHERE id=?", rules_id)
        return rows[0][0] if rows else None

    def plan(self, athlete_id: str, version: int | None = None) -> Plan | None:
        """A given version, or the latest."""
        plans = self.plans(athlete_id)
        if version is None:
            return plans[-1] if plans else None
        return plans[version - 1] if 1 <= version <= len(plans) else None  # versions are 1, 2, 3 with no gaps

    def plans(self, athlete_id: str) -> tuple[Plan, ...]:
        return self._grow("plans", "version", athlete_id, (), lambda old, rows: (*old, *map(Plan.model_validate_json, rows)))

    # ---- People, records and audit ----------------------------------------------

    # ---- Domain events and the outbox ---------------------------------------------------

    def emit(self, athlete_id: str, event_type: str, at: datetime, payload: dict, key: str, source_id: str = "thryve",
             source_type: str = "system", observed_at: datetime | None = None, causation: str | None = None) -> dict | None:
        """Writes a domain event and its outbox entry in the caller's transaction: both are stored, or neither.
        A key that was already written is ignored, so a retried request cannot write the same event twice."""
        with self.transaction():
            if self._all("SELECT 1 FROM domain_events WHERE athlete_id=? AND key=?", athlete_id, key):
                return None  # idempotency is per athlete: another athlete's "plan:1" is a different event
            sequence = self._all("SELECT COUNT(*) FROM domain_events WHERE athlete_id=?", athlete_id)[0][0] + 1
            event = {"event_id": event_id(athlete_id, key), "athlete_id": athlete_id,
                     "event_type": event_type, "source_id": source_id, "source_type": source_type,
                     "observed_at": (observed_at or at).isoformat(), "received_at": at.isoformat(), "schema_version": 1,
                     "correlation_id": self.correlation, "causation_id": causation, "idempotency_key": key,
                     "sequence": sequence, "payload": payload}
            seq = self._db.execute("INSERT INTO domain_events (athlete_id, key, body) VALUES (?,?,?)",
                                   (athlete_id, key, json.dumps(event, default=str))).lastrowid
            self._db.execute("INSERT INTO outbox (seq, athlete_id, status) VALUES (?,?,'pending')", (seq, athlete_id))
            self._emitted = True
        return event

    def domain_events(self, athlete_id: str | None = None, after: int = 0, limit: int = 200) -> list[tuple[int, dict]]:
        where, args = ("AND athlete_id=?", (after, athlete_id, limit)) if athlete_id else ("", (after, limit))
        return [(r[0], json.loads(r[1])) for r in self._all(f"SELECT seq, body FROM domain_events WHERE seq>? {where} ORDER BY seq LIMIT ?", *args)]

    def pending(self, limit: int = 500) -> list[tuple[int, str, str, int, float, dict]]:
        """(seq, athlete, status, attempts, next attempt, event) for every event not yet delivered or skipped, oldest
        first. Dead letters are included: they still stand in their athlete's order until someone resolves them."""
        return [(r[0], r[1], r[2], r[3], r[4], json.loads(r[5])) for r in self._all(
            "SELECT o.seq, o.athlete_id, o.status, o.attempts, o.next_at, e.body FROM outbox o JOIN domain_events e ON e.seq = o.seq "
            "WHERE o.status IN ('pending', 'dead') ORDER BY o.seq LIMIT ?", limit)]

    def delivered(self, seq: int) -> None:
        with self.transaction():
            self._db.execute("UPDATE outbox SET status='delivered', error='' WHERE seq=?", (seq,))

    def failed(self, seq: int, attempts: int, next_at: float, error: str, dead: bool) -> None:
        with self.transaction():
            self._db.execute("UPDATE outbox SET status=?, attempts=?, next_at=?, error=? WHERE seq=?",
                             ("dead" if dead else "pending", attempts, next_at, error, seq))

    def outbox(self) -> dict[str, int]:
        return {r[0]: r[1] for r in self._all("SELECT status, COUNT(*) FROM outbox GROUP BY status")}

    def dead_letters(self, limit: int = 100) -> list[tuple[int, int, str, str]]:
        """(seq, attempts, error, event type). No payload: a reviewer sees what failed, not whose data it was."""
        return [(r[0], r[1], r[2], json.loads(r[3])["event_type"]) for r in self._all(
            "SELECT o.seq, o.attempts, o.error, e.body FROM outbox o JOIN domain_events e ON e.seq = o.seq "
            "WHERE o.status='dead' ORDER BY o.seq LIMIT ?", limit)]

    def revive(self, seq: int | None = None) -> int:
        """Put dead letters back in line, in their original place."""
        with self.transaction():
            where, args = ("AND seq=?", (seq,)) if seq is not None else ("", ())
            return self._db.execute(f"UPDATE outbox SET status='pending', attempts=0, next_at=0, error='' WHERE status='dead' {where}",
                                    args).rowcount

    def skip(self, seq: int) -> bool:
        """Marks a dead letter as never to be delivered. Only then may that athlete's later events pass it. The event
        stays in the history.
        """
        with self.transaction():
            return self._db.execute("UPDATE outbox SET status='skipped' WHERE seq=? AND status='dead'", (seq,)).rowcount == 1

    def was_handled(self, handler: str, athlete_id: str, event: str) -> bool:
        return bool(self._all("SELECT 1 FROM handled WHERE handler=? AND athlete_id=? AND event_id=?", handler, athlete_id, event))

    def mark_handled(self, handler: str, athlete_id: str, event: str) -> None:
        self._db.execute("INSERT OR IGNORE INTO handled VALUES (?,?,?)", (handler, athlete_id, event))

    def forget_handler(self, handler: str) -> None:
        """For a replay: the handler will see every event again."""
        with self.transaction():
            self._db.execute("DELETE FROM handled WHERE handler=?", (handler,))

    def add_notification(self, athlete_id: str, key: str, audience: str, body: dict) -> None:
        self._db.execute("INSERT OR IGNORE INTO notifications (athlete_id, event_key, audience, body) VALUES (?,?,?,?)",
                         (athlete_id, key, audience, json.dumps(body, default=str)))

    def notifications(self, athlete_id: str, audience: str, limit: int = 50) -> list[dict]:
        return [json.loads(r[0]) for r in self._all("SELECT body FROM notifications WHERE athlete_id=? AND audience=? "
                                                    "ORDER BY seq DESC LIMIT ?", athlete_id, audience, limit)]

    def clear_notifications(self) -> None:
        with self.transaction():
            self._db.execute("DROP TABLE IF EXISTS notifications")
            self._create()
            self._guard_rejected()

    def version(self, athlete_id: str) -> int:
        """How much history the athlete's state rests on (the data revision). It only grows. It is not the state's
        identity, which also changes with time: see AthleteState.revision."""
        return self._all("SELECT (SELECT COUNT(*) FROM observations WHERE athlete_id=?) + "
                         "(SELECT COUNT(*) FROM records WHERE athlete_id=?)", athlete_id, athlete_id)[0][0]

    def last_event(self, athlete_id: str) -> int:
        return self._all("SELECT COUNT(*) FROM domain_events WHERE athlete_id=?", athlete_id)[0][0]

    def save_person(self, person: Person) -> None:
        self._db.execute("INSERT OR REPLACE INTO people VALUES (?,?)", (person.id, person.model_dump_json()))

    def people(self) -> list[Person]:
        return [Person.model_validate_json(r[0]) for r in self._all("SELECT body FROM people ORDER BY rowid")]

    def person(self, person_id: str) -> Person | None:
        rows = self._all("SELECT body FROM people WHERE id=?", person_id)
        return Person.model_validate_json(rows[0][0]) if rows else None

    def revoke(self, token: str, expires: int, now: int) -> None:
        with self.transaction():
            self._db.execute("DELETE FROM revoked_sessions WHERE expires<?", (now,))
            self._db.execute("INSERT OR IGNORE INTO revoked_sessions VALUES (?,?)", (token, expires))

    def revoked(self, token: str) -> bool:
        return bool(self._all("SELECT 1 FROM revoked_sessions WHERE token=?", token))

    def add_record(self, athlete_id: str, kind: str, at: datetime, actor: str, body: dict) -> Record:
        """One thing that happened to a goal, task, training block, consent or achievement."""
        record = Record(kind=kind, at=at, actor=actor, body=body)
        with self.transaction():
            seq = self._db.execute("INSERT INTO records (athlete_id, kind, body) VALUES (?,?,?)",
                                   (athlete_id, kind, record.model_dump_json())).lastrowid
            if kind == "task":
                kind_name = "TrainingCompleted" if body.get("status") == "done" else "TaskUpdated"
            elif kind == "consent":
                kind_name = "ConsentGranted" if body.get("granted") else "ConsentRevoked"
            else:
                kind_name = RECORD_EVENTS.get(kind)
            if kind_name:
                self.emit(athlete_id, kind_name, at, {k: v for k, v in body.items() if k != "text"}, f"record:{seq}",
                          source_id=actor, source_type="person" if ":" not in actor else "system")
        return record

    def device_owners(self, source: str, device_id: str) -> set[str]:
        """Athletes with an active registration of this device."""
        latest: dict[str, bool] = {}
        for athlete_id, body in self._all("SELECT athlete_id, body FROM records WHERE kind='device' ORDER BY seq"):
            r = json.loads(body)["body"]
            if r["source"] == source and r["device_id"] == device_id:
                latest[athlete_id] = r["active"]
        return {a for a, active in latest.items() if active}

    def records(self, athlete_id: str, kind: str | None = None) -> list[Record]:
        every = self._grow("records", "seq", athlete_id, (), lambda old, rows: (*old, *map(Record.model_validate_json, rows)))
        return [r for r in every if kind is None or r.kind == kind]

    def add_audit(self, athlete_id: str, actor: str, role: str, action: str, allowed: bool, detail: str = "") -> None:
        with self.transaction():
            last = self._all("SELECT body FROM audit WHERE athlete_id=? ORDER BY seq DESC LIMIT 1", athlete_id)
            prev = json.loads(last[0][0]).get("hash", "") if last else ""
            entry = AuditEntry(at=datetime.now(timezone.utc), actor=actor, role=role, action=action, allowed=allowed,
                               detail=detail, prev=prev)
            entry.hash = _chain(athlete_id, entry)
            self._db.execute("INSERT INTO audit (athlete_id, body) VALUES (?,?)", (athlete_id, entry.model_dump_json()))

    def verify_audit(self) -> tuple[int, list[str]]:
        """Walks every athlete's audit chain. Returns the number of entries checked and the athletes whose chain is
        broken. Triggers already block such edits through the app; this catches edits made directly in the file.
        """
        checked, broken, last = 0, [], {}
        for athlete_id, body in self._all("SELECT athlete_id, body FROM audit ORDER BY seq"):
            entry = AuditEntry.model_validate_json(body)
            checked += 1
            if entry.prev != last.get(athlete_id, "") or entry.hash != _chain(athlete_id, entry):
                if athlete_id not in broken:
                    broken.append(athlete_id)
            last[athlete_id] = entry.hash
        return checked, broken

    def audit(self, athlete_id: str | None = None, limit: int = 200) -> list[tuple[str, AuditEntry]]:
        """Newest first, with the athlete each entry is about."""
        where, args = ("WHERE athlete_id=?", (athlete_id, limit)) if athlete_id else ("", (limit,))
        return [(r[0], AuditEntry.model_validate_json(r[1])) for r in
                self._all(f"SELECT athlete_id, body FROM audit {where} ORDER BY seq DESC LIMIT ?", *args)]

    def add_ai_call(self, call: AICall) -> None:
        """Which prompt and model ran and what happened. Holds no content and no athlete."""
        with self.transaction():
            self._db.execute("INSERT INTO ai_calls (at, body) VALUES (?,?)", (_utc(call.at), call.model_dump_json()))

    def ai_calls(self, limit: int = 200) -> list[AICall]:
        return [AICall.model_validate_json(r[0]) for r in self._all("SELECT body FROM ai_calls ORDER BY seq DESC LIMIT ?", limit)]

    def ai_sent_since(self, athlete_id: str, moment: datetime) -> int:
        """Counted from this athlete's audit log, because the model trace does not say whose call it was."""
        return self._all("SELECT COUNT(*) FROM audit WHERE athlete_id=? AND json_extract(body, '$.action') LIKE 'ai.%' "
                         "AND json_extract(body, '$.at') > ?", athlete_id, moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"))[0][0]

    def ai_cost_since(self, moment: datetime) -> float:
        return self._all("SELECT COALESCE(SUM(json_extract(body, '$.cost_usd')), 0) FROM ai_calls WHERE at>?", _utc(moment))[0][0]

    def ai_calls_since(self, moment: datetime) -> int:
        return self._all("SELECT COUNT(*) FROM ai_calls WHERE at>?", _utc(moment))[0][0]

    def raw_rows(self, athlete_id: str) -> dict[str, list[dict]]:
        """Everything stored about one athlete, for export."""
        return {t: [json.loads(r[0]) for r in self._all(f"SELECT body FROM {t} WHERE athlete_id=? ORDER BY rowid", athlete_id)]
                for t in ATHLETE_TABLES}

    def erase(self, athlete_id: str, receipt: str) -> int:
        """Deletes every row about one athlete and leaves a receipt that does not identify them."""
        with self.transaction():
            self._db.execute("INSERT INTO erasures VALUES (?)", (athlete_id,))
            count = sum(self._db.execute(f"DELETE FROM {t} WHERE athlete_id=?", (athlete_id,)).rowcount for t in ATHLETE_TABLES)
            for t in DELIVERY_TABLES:
                self._db.execute(f"DELETE FROM {t} WHERE athlete_id=?", (athlete_id,))
            count += self._db.execute("DELETE FROM athletes WHERE id=?", (athlete_id,)).rowcount
            for person in self.people():
                if athlete_id in person.athletes:
                    rest = [a for a in person.athletes if a != athlete_id]
                    if rest:
                        self.save_person(person.model_copy(update={"athletes": rest}))
                    else:
                        count += self._db.execute("DELETE FROM people WHERE id=?", (person.id,)).rowcount
            self._db.execute("DELETE FROM erasures WHERE athlete_id=?", (athlete_id,))
            self._db.execute("INSERT INTO erasure_receipts VALUES (?,?,?)",
                             (receipt, datetime.now(timezone.utc).isoformat(), count))
            self._cache.pop(athlete_id, None)
        return count

    def ever_used(self) -> bool:
        """False only for a new database. An erased athlete must not come back after a restart."""
        return bool(self._all("SELECT 1 FROM athletes UNION ALL SELECT 1 FROM erasure_receipts LIMIT 1"))


def _chain(athlete_id: str, entry: AuditEntry) -> str:
    body = entry.model_dump(mode="json", exclude={"hash"})
    return hashlib.sha256(json.dumps([athlete_id, body], sort_keys=True).encode()).hexdigest()


def _utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")
