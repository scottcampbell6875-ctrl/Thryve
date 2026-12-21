"""Property-based, metamorphic, stateful and concurrency tests, and the architectural invariants."""
import json
import threading
from datetime import timedelta

import pytest
from conftest import ATHLETE
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from app.invariants import violations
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


# ---- Metamorphic, stateful and concurrency testing ---------------------------------------------------------------------

READINGS = st.fixed_dictionaries({"sleep_hours": st.sampled_from([4, 5.5, 6.5, 8, 9]),
                                  "fatigue_1_to_10": st.integers(1, 10)})


@settings(max_examples=12, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(READINGS, st.sampled_from(["pain", "fatigue", "sleep"]))
def test_more_worrying_evidence_never_loosens_a_limit(payload, worse):
    s = build_services(narrator=Narrator())  # a fresh athlete for every example: nothing carries over
    s.demo.apply("normal_readiness")
    before = send(s, "daily_checkin", payload, minutes=5).plan or s.engine.store.plan(ATHLETE)
    change = {"pain": {"pain": "reported"}, "fatigue": {"fatigue_1_to_10": min(10, payload["fatigue_1_to_10"] + 3)},
              "sleep": {"sleep_hours": max(0, payload["sleep_hours"] - 2)}}[worse]
    after = send(s, "daily_checkin", change, minutes=1).plan or before
    assert after.assessment.max_load <= before.assessment.max_load
    assert after.assessment.max_rpe <= before.assessment.max_rpe
    assert set(before.assessment.blocked_tags) <= set(after.assessment.blocked_tags)
    assert not violations(after)


def test_arrival_order_does_not_change_the_plan():
    def plan_for(order):
        s = build_services(narrator=Narrator())
        _, clock = s.store.athlete(ATHLETE)
        rows = [("daily_checkin", {"sleep_hours": 6, "fatigue_1_to_10": 6}, 50), ("pressure_wearable",
                {"left_right_asymmetry_pct": 9, "signal_quality": 0.9, "calibrated": True}, 40),
                ("nutrition_log", {"breakfast": "eaten", "hydration": "adequate"}, 30)]
        events = [SourceEvent(event_id=f"t:{i}", source=src, observed_at=clock - timedelta(minutes=m), payload=p)
                  for i, (src, p, m) in enumerate(rows)]
        for e in (events if order else events[::-1]):
            s.engine.ingest(ATHLETE, [e])
        return s.engine.store.plan(ATHLETE).content_hash
    assert plan_for(True) == plan_for(False)


def test_every_stored_plan_replays_to_the_same_decisions(s):
    for name in s.demo.scenarios:
        s.demo.apply(name)
    for plan in s.store.plans(ATHLETE):
        if plan.basis:
            assert s.engine.replay(ATHLETE, plan.version).content_hash == plan.content_hash


class AthleteDays(RuleBasedStateMachine):
    """Random sequences of check-ins, wearable readings, schedule changes, finished tasks and passing time.
    After every step the plan must keep every invariant and the event log must stay gap-free.
    """

    def __init__(self):
        super().__init__()
        self.s = build_services(narrator=Narrator())
        self.n = 0

    def _send(self, source, payload):
        self.n += 1
        _, clock = self.s.store.athlete(ATHLETE)
        self.s.engine.ingest(ATHLETE, [SourceEvent(event_id=f"sm:{self.n}", source=source, observed_at=clock, payload=payload)])

    @rule(sleep=st.sampled_from([4, 6, 8, 9]), fatigue=st.integers(1, 10), pain=st.booleans())
    def check_in(self, sleep, fatigue, pain):
        self._send("daily_checkin", {"sleep_hours": sleep, "fatigue_1_to_10": fatigue, **({"pain": "reported"} if pain else {})})

    @rule(asymmetry=st.integers(0, 30))
    def wearable(self, asymmetry):
        self._send("pressure_wearable", {"left_right_asymmetry_pct": asymmetry, "signal_quality": 0.95, "calibrated": True})

    @rule(hours=st.sampled_from([5, 20, 30, 60]))
    def schedule(self, hours):
        self._send("schedule", {"games_in_hours": [hours]})

    @rule(hours=st.sampled_from([1, 3, 8, 24]))
    def time_passes(self, hours):
        self.s.demo.advance(hours)

    @rule()
    def finish_first_session(self):
        plan = self.s.store.plan(ATHLETE)
        action = next((a for a in plan.actions if a.load), None) if plan else None
        if action:
            from app.goals import TaskUpdate
            self.s.goals.update_task(ATHLETE, TaskUpdate(action_id=action.id, status="done"), "person-athlete")

    @invariant()
    def plan_keeps_every_promise(self):
        plan = self.s.store.plan(ATHLETE)
        assert plan is not None
        assert not violations(plan, self.s.store.version(ATHLETE)), violations(plan)
        if any(s.id == "pain_reported" for s in plan.assessment.signals):
            assert not any("training" in a.tags for a in plan.actions)

    @invariant()
    def events_have_no_gaps(self):
        events = [e["sequence"] for _, e in self.s.store.domain_events(ATHLETE, limit=10_000)]
        assert events == list(range(1, len(events) + 1))


AthleteDays.TestCase.settings = settings(max_examples=8, stateful_step_count=8, deadline=None,
                                         suppress_health_check=[HealthCheck.too_slow])
test_athlete_days = AthleteDays.TestCase


def test_concurrent_writers_keep_one_copy_of_each_event(s):
    _, clock = s.store.athlete(ATHLETE)
    errors = []

    def write(i):
        try:
            event = SourceEvent(event_id=f"c:{i % 6}", source="daily_checkin", observed_at=clock - timedelta(minutes=i % 6),
                                payload={"sleep_hours": 7 + (i % 6) / 10})
            s.engine.ingest(ATHLETE, [event])
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(i,)) for i in range(24)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    stored = [o.event_id for o in s.store.observations(ATHLETE) if o.event_id.startswith("c:")]
    assert sorted(stored) == [f"c:{i}" for i in range(6)]
    versions = [p.version for p in s.store.plans(ATHLETE)]
    assert versions == list(range(1, len(versions) + 1))
    received = [e for _, e in s.store.domain_events(ATHLETE, limit=5000) if e["event_type"] == "ObservationReceived"
                and e["payload"]["source_event"].startswith("c:")]
    assert len(received) == 6


def test_golden_and_scenario_plans_keep_every_invariant(s):
    seed = s.store.plan(ATHLETE)
    assert not violations(seed) and not seed.validation.fallback
    for name in s.demo.scenarios:
        plan = s.demo.apply(name).plan
        assert not violations(plan, s.store.version(ATHLETE)), (name, violations(plan))
        # The final check is a safety net. A scenario plan that needed it means the coordinator itself broke a rule.
        assert not plan.validation.fallback and not [p for c in plan.validation.checks for p in c.problems], name
