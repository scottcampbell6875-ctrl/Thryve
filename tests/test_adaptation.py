"""Training blocks that adapt to their own results, inside their bounds."""
import json
from datetime import timedelta

import pytest
from conftest import ATHLETE
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, settings

from app.development import BlockParams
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


# ---- Adaptation -------------------------------------------------------------------------------------------------

def test_a_decline_adapts_the_next_round_inside_its_bounds(demo):
    dev = demo.development
    spec = dev.policy.intervention("vertical_power_1")
    params, notes, stuck = dev._adapt(spec, spec.params(), "apparent_decline")
    assert (params.minutes, params.rpe, params.sessions_per_week, params.min_hours_between) == (35, 6, 1, 72)
    assert not stuck and notes[0].startswith("The result went the wrong way")
    floor = BlockParams(minutes=30, rpe=5, sessions_per_week=1, min_hours_between=96)
    again, notes, stuck = dev._adapt(spec, floor, "apparent_decline")
    assert again == floor and stuck and any("approved minimum" in n for n in notes)


def test_no_clear_change_changes_the_exercises(demo):
    spec = demo.development.policy.intervention("vertical_power_1")
    params, notes, _ = demo.development._adapt(spec, spec.params(), "within_measurement_error")
    assert params.variation == 1 and params.rpe == 8
    assert spec.with_params(params).exercises != spec.exercises


def test_modifying_after_a_review_changes_the_session_the_engine_plans(demo):
    for name in list(demo.scenarios)[:4]:
        demo.apply(name)
    dev = demo.development
    block = next(b for b in dev.blocks(ATHLETE) if b.status == "ready_for_review")
    assert block.response.kind == "apparent_response" and 0.5 < block.response.probability_real <= 1
    assert block.advice.next_params and block.advice.adjustments
    entry = dev.decide(ATHLETE, block.id, "modify", "t")
    assert entry.next_block == "vertical_power_1" and entry.next_params.minutes == 40
    demo.engine.store.set_clock(ATHLETE, demo.engine.store.athlete(ATHLETE)[1] + timedelta(days=30))
    demo.engine.record(ATHLETE, SourceEvent(event_id="t:schedule-off", source="schedule",
                                            observed_at=demo.engine.store.athlete(ATHLETE)[1], payload={"games": [], "all_cancelled": True}))
    new = dev.start(ATHLETE, "vertical_power_1", "t")
    assert (new.spec.minutes, new.spec.rpe) == (40, 6) and new.adjustments
    plan = demo.engine.store.plan(ATHLETE)
    session = next((a for a in plan.actions if a.option_id == "planned_power_speed"), None)
    if session:
        assert session.load == 40 * 6


def test_results_say_what_kind_of_evidence_they_are(demo):
    for name in list(demo.scenarios)[:2]:
        demo.apply(name)
    block = next(b for b in demo.development.blocks(ATHLETE))
    assert block.response.kind in ("insufficient_evidence", "poor_adherence", "within_measurement_error",
                                   "apparent_response", "apparent_decline")
