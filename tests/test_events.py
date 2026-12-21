"""Domain events: envelope, outbox, ordered idempotent delivery, dead letters and optimistic concurrency."""
import json
import sqlite3
from datetime import timedelta

import pytest
from conftest import ATHLETE
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, settings

from app.events import MAX_ATTEMPTS
from app.main import create_app
from app.models import SourceEvent
from app.narrator import Narrator
from app.services import build_services

FAST = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


def signed_in(app, who):
    client = TestClient(app)
    assert client.post("/api/session", json={"person_id": f"person-{who}"}).status_code == 200
    return client


def send(s, source, payload, minutes=0, device=None, event_id=None):
    _, clock = s.store.athlete(ATHLETE)
    event = SourceEvent(event_id=event_id or f"t:{source}:{clock.isoformat()}:{minutes}:{json.dumps(payload, sort_keys=True)}",
                        source=source, observed_at=clock - timedelta(minutes=minutes), payload=payload, device=device or {})
    return s.engine.ingest(ATHLETE, [event])


# ---- Events ------------------------------------------------------------------------------------------------------

def test_every_change_is_an_event_in_its_envelope(s):
    s.demo.apply("changing_conditions")
    events = [e for _, e in s.store.domain_events(ATHLETE, limit=1000)]
    kinds = {e["event_type"] for e in events}
    assert {"ObservationReceived", "RecommendationGenerated", "RecommendationInvalidated", "ReadinessChanged", "RiskDetected",
            "HumanReviewRequired", "AthleteStateUpdated", "ConsentGranted"} <= kinds
    assert [e["sequence"] for e in events] == list(range(1, len(events) + 1))
    last = events[-1]
    assert {"event_id", "athlete_id", "event_type", "source_id", "source_type", "observed_at", "received_at", "schema_version",
            "correlation_id", "causation_id", "idempotency_key", "sequence", "payload"} <= set(last)
    batch = [e for e in events if e["correlation_id"] == last["correlation_id"]]
    assert len(batch) > 3  # one transaction, one correlation id


def test_a_resent_event_writes_no_second_domain_event(s):
    first = send(s, "daily_checkin", {"sleep_hours": 7}, event_id="t:same")
    count = len(s.store.domain_events(ATHLETE, limit=5000))
    again = send(s, "daily_checkin", {"sleep_hours": 7}, event_id="t:same")
    assert first.events[0].status == "accepted" and again.events[0].status == "duplicate"
    assert len(s.store.domain_events(ATHLETE, limit=5000)) == count


def test_a_rolled_back_change_leaves_no_event(s, monkeypatch):
    before = (len(s.store.domain_events(ATHLETE, limit=5000)), s.store.version(ATHLETE))
    monkeypatch.setattr(s.store, "add_plan", lambda plan: (_ for _ in ()).throw(sqlite3.OperationalError("disk I/O error")))
    with pytest.raises(sqlite3.OperationalError):
        send(s, "daily_checkin", {"sleep_hours": 4, "fatigue_1_to_10": 9})
    assert (len(s.store.domain_events(ATHLETE, limit=5000)), s.store.version(ATHLETE)) == before
    monkeypatch.undo()
    assert send(s, "daily_checkin", {"sleep_hours": 4, "fatigue_1_to_10": 9}).plan_changed  # and it works again


def test_delivery_is_idempotent_ordered_and_dead_letters_after_retries(s):
    clock = [1000.0]
    s.events._clock = lambda: clock[0]
    seen, broken = [], {"on": True}

    def flaky(event, store):
        if broken["on"] and event.event_type == "RiskDetected":
            raise RuntimeError("downstream is down")
        seen.append(event.sequence)

    calls = []
    s.events.subscribe("counter", set(), lambda event, store: calls.append(event.idempotency_key))
    s.events.subscribe("probe", set(), flaky)
    s.demo.apply("changing_conditions")
    report = s.events.dispatch()
    assert report.retried >= 1 and report.held >= 1
    risky = min(e["sequence"] for _, e in s.store.domain_events(ATHLETE, limit=5000) if e["event_type"] == "RiskDetected")
    assert max(seen) < risky  # nothing after the failing event was delivered for this athlete
    for _ in range(MAX_ATTEMPTS):
        clock[0] += 400
        s.events.dispatch()
    health = s.events.health()
    assert health["dead"] >= 1
    broken["on"] = False
    s.store.revive()
    for _ in range(MAX_ATTEMPTS):  # events still waiting out their backoff get their turn
        clock[0] += 400
        s.events.dispatch()
    assert sorted(seen) == sorted(set(seen))  # no event reached the handler twice
    assert len(calls) == len(set(calls))       # nor a handler that had succeeded, when another one made it retry
    assert s.events.health()["pending"] == 0


def test_notifications_rebuild_exactly_from_the_event_history(s):
    s.demo.apply("changing_conditions")
    s.demo.apply("sensors_disagree")
    s.events.dispatch()
    before = s.store.notifications(ATHLETE, "athlete", 500)
    assert any(n["type"] == "DataConflictDetected" for n in before)
    s.events.rebuild("notifications")
    assert s.store.notifications(ATHLETE, "athlete", 500) == before
    guardian = s.store.notifications(ATHLETE, "guardian", 500)
    assert guardian and {n["type"] for n in guardian} <= {"HumanReviewRequired", "ScheduleChanged", "ConsentGranted", "ConsentRevoked"}


def test_erasure_removes_events_and_their_delivery_state(app):
    s = app.state.services
    athlete = signed_in(app, "athlete")
    s.events.dispatch()
    athlete.post(f"/api/athletes/{ATHLETE}/erasure")
    assert signed_in(app, "guardian").post(f"/api/athletes/{ATHLETE}/erasure").json()["erased"]
    leftover = s.store._all("SELECT (SELECT COUNT(*) FROM domain_events) + (SELECT COUNT(*) FROM outbox) + "
                            "(SELECT COUNT(*) FROM handled) + (SELECT COUNT(*) FROM notifications)")[0][0]
    assert leftover == 0


def test_a_write_based_on_an_old_state_is_refused(app):
    athlete = signed_in(app, "athlete")
    revision = athlete.get(f"/api/athletes/{ATHLETE}/state").json()["revision"]
    body = {"events": [{"event_id": "t:v1", "source": "daily_checkin", "observed_at": "2027-07-01T09:00:00-04:00",
                        "payload": {"sleep_hours": 8}}]}
    assert athlete.post(f"/api/athletes/{ATHLETE}/observations", json=body, headers={"If-Match": f'"{revision}"'}).status_code == 200
    body["events"][0]["event_id"] = "t:v2"
    stale = athlete.post(f"/api/athletes/{ATHLETE}/observations", json=body, headers={"If-Match": f'"{revision}"'})
    current = athlete.get(f"/api/athletes/{ATHLETE}/state").headers["etag"]
    assert stale.status_code == 412 and f'"{stale.json()["current_revision"]}"' == stale.headers["etag"] == current
    assert athlete.post(f"/api/athletes/{ATHLETE}/observations", json=body, headers={"If-Match": "x"}).status_code == 412
    assert athlete.post(f"/api/athletes/{ATHLETE}/observations", json=body, headers={"If-Match": current}).status_code == 200
