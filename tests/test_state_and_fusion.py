"""The athlete state (Kalman, EWMA, CUSUM) and sources that disagree."""
import json
from datetime import datetime, timedelta

import pytest
from conftest import ATHLETE
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, settings

from app.invariants import violations
from app.main import create_app
from app.models import SourceEvent
from app.narrator import Narrator
from app.services import build_services
from app.state import cusum, ewma, kalman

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


# ---- Athlete state ----------------------------------------------------------------------------------------

def test_kalman_estimate_weighs_tests_by_their_error():
    day = datetime(2027, 6, 1)
    mean, sd = kalman([(day, 30.0)], 1.0)
    assert (mean, sd) == (30.0, 1.0)
    mean, sd2 = kalman([(day, 30.0), (day + timedelta(days=7), 32.0), (day + timedelta(days=14), 31.0)], 1.0)
    assert 30.0 < mean < 32.0 and sd2 < sd
    assert abs(mean - 31.0) > 0.05  # the newest result is weighed, not simply taken


def test_one_bad_day_is_not_a_shift_but_a_run_is():
    start = datetime(2027, 6, 1)
    steady = [(start + timedelta(days=i), 8.0 + (0.5 if i % 3 else -0.5)) for i in range(20)]
    assert cusum([*steady, (start + timedelta(days=20), 4.0)]) is None
    shifted = [*steady, *((start + timedelta(days=20 + i), 5.5) for i in range(5))]
    point = cusum(shifted)
    assert point and point.direction == "down" and point.since >= start + timedelta(days=20)
    assert ewma([8, 8, 8, 4]) < 8


def test_the_state_keeps_an_unfair_test_out_of_the_ability_estimate(s):
    s.demo.apply("changing_conditions")
    state = s.athlete_state(ATHLETE)
    jump = next(e for d in state.domains for e in d.estimates if e.metric == "vertical_jump_in")
    assert jump.observed == 28 and jump.estimate > 31 and jump.uncertainty < 1.5 and "Kalman" in jump.method
    assert state.data_revision == s.store.version(ATHLETE) and state.band == "protect"
    assert any(r.kind == "needs_person" for r in state.unresolved_risks)
    assert state.competition.hours_to_next_game == 24.0


def test_state_api_gives_an_etag_and_stays_with_the_athlete(app):
    athlete = signed_in(app, "athlete")
    reply = athlete.get(f"/api/athletes/{ATHLETE}/state")
    assert reply.status_code == 200 and reply.headers["etag"] == f'"{reply.json()["revision"]}"'
    assert signed_in(app, "guardian").get(f"/api/athletes/{ATHLETE}/state").status_code == 403


# ---- Sensor fusion -------------------------------------------------------------------------------------------

def test_disagreeing_sensors_never_average_a_warning_away(s):
    plan = s.demo.apply("sensors_disagree").plan
    conflict = next(c for c in plan.conflicts if c.phenomenon == "lower_limb_loading")
    assert conflict.status == "unresolved" and conflict.safety_critical
    wearable = next(r for r in conflict.readings if r.metric == "loading_asymmetry_pct")
    assert wearable.concern and wearable.reliability > max(r.reliability for r in conflict.readings if not r.concern)
    assert set(wearable.factors) == {"Q", "T", "P", "C", "H", "M"}
    assert not any("jump" in a.tags for a in plan.actions) and plan.assessment.needs_human
    assert not violations(plan)


def test_a_conflict_that_is_not_safety_critical_is_settled_by_reliability(s):
    s.demo.apply("normal_readiness")
    send(s, "camera_biomechanics", {"first_step_accel_change_pct": -8, "tracking_confidence": 0.9})
    plan = send(s, "performance_test", {"test": "vertical_jump", "inches": 32},
                device={"protocol": "vertical-jump-v1"}).plan
    conflict = next((c for c in plan.conflicts if c.phenomenon == "explosiveness"), None)
    assert conflict is not None and conflict.status == "resolved" and "rules still see both" in conflict.outcome


def test_feeling_fine_does_not_clear_a_device_warning(s):
    s.demo.apply("sensors_disagree")
    before = s.engine.store.plan(ATHLETE)
    after = send(s, "daily_checkin", {"legs_feel": "normal"}, minutes=1).plan or before
    assert set(before.assessment.blocked_tags) <= set(after.assessment.blocked_tags)
    assert after.assessment.max_load <= before.assessment.max_load
