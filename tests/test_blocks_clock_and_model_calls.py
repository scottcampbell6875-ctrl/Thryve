"""Block prescriptions, the one clock, scheduler health, model-call limits, erasure races and personal baselines."""
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from conftest import ATHLETE

from app.engine import _with_session
from app.main import create_app
from app.narrator import Narrator
from app.services import build_services
from app.models import SourceEvent
from app.prescription import Session, StopRule, stops
from app.validator import validate


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


def at(text):
    return datetime.fromisoformat(f"{text}:00-04:00")


def session_of(plan):
    return next(a for a in plan.actions if a.option_id == "planned_power_speed")


def rejected(plan, option_id):
    return next(r.reasons for d in plan.decisions for r in d.rejected if r.option_id == option_id)


# ---- A training block changes the session it prescribes, and how often ---------------------------

def test_every_block_prescribes_its_own_session(demo):
    specs = demo.development.policy.interventions
    prescriptions = [tuple((x.name, x.dose) for x in s.exercises) for s in specs]
    assert len(set(prescriptions)) == len(specs)
    assert all(s.stop_when and s.min_hours_between for s in specs)


def test_open_block_runs_its_own_exercises(demo):
    plan = demo.apply("normal_readiness").plan
    action = session_of(plan)
    spec = demo.development.policy.intervention("vertical_power_1")
    assert action.block_id.startswith("vertical_power_1:")
    assert [x.name for x in action.prescription] == [x.name for x in spec.exercises]
    assert (action.rpe, action.load) == (spec.rpe, spec.minutes * spec.rpe)


def test_block_frequency_and_spacing_are_enforced(demo):
    demo.apply("normal_readiness")
    demo.engine.store.add_record(ATHLETE, "task", at("2027-07-02T17:00"), "t",
                                 {"option_id": "planned_power_speed", "title": "x", "status": "done"})
    plan = demo.engine.reevaluate(ATHLETE).plan
    assert "planned_power_speed" not in {a.option_id for a in plan.actions}
    reasons = rejected(plan, "planned_power_speed")
    assert any("the limit is 2" in r for r in reasons) and any("Needs 48 hours" in r for r in reasons)


def test_another_level_changes_the_session(demo):
    """Progressing to level 2 is a different prescription, not only a different label."""
    store = demo.engine.store  # the newest open block is the one that runs
    store.add_record(ATHLETE, "block", at("2027-07-01T09:00"), "t",
                     {"block_id": "vertical_power_2:2027-07-01", "spec_id": "vertical_power_2", "target": 34})
    plan = demo.apply("normal_readiness").plan
    action = session_of(plan)
    assert action.block_id == "vertical_power_2:2027-07-01"
    assert action.prescription[0].name == "Two-step approach jump" and action.load == 50 * 7


def test_pain_stop_rule_pauses_the_block(demo):
    demo.apply("normal_readiness")
    plan = demo.engine.ingest(ATHLETE, [SourceEvent(event_id="pain-1", source="daily_checkin", payload={"pain": "reported"},
                                                    observed_at=at("2027-07-03T09:00"))]).plan
    assert any(r.startswith("Paused by the training block's stop rule: Pain of any kind") for r in rejected(plan, "planned_power_speed"))


def test_protect_two_days_in_row_is_a_condition_not_a_sentence():
    rule = StopRule(label="Protect twice", band="protect", days_in_row=2)
    today = SimpleNamespace(signals=[], needs_human=False, band="protect")
    assert stops([rule], today, lambda days: "protect") == ["Protect twice"]
    assert stops([rule], today, lambda days: "modified") == []
    assert stops([rule], SimpleNamespace(signals=[], needs_human=False, band="modified"), lambda days: "protect") == []


def test_final_check_refuses_a_paused_block_session(demo):
    plan = demo.apply("normal_readiness").plan
    spec = demo.development.policy.intervention("vertical_power_1")
    paused = Session(block_id="b", block_title="t", option_id="planned_power_speed", minutes=spec.minutes, rpe=spec.rpe,
                     per_week=2, min_hours_between=48, exercises=spec.exercises, stopped=["Pain of any kind"])
    coaches = [_with_session(c, paused).spec for c in demo.engine.coaches.all()]
    check = validate(plan, demo.engine.snapshot(ATHLETE), demo.engine.policy, coaches, [])
    assert any("Paused by the training block" in p for p in next(c for c in check.checks if c.id == "approved").problems)


def test_block_reports_planned_and_actual_load(demo):
    block = next(b for b in demo.development.blocks(ATHLETE) if b.spec.id == "vertical_power_1")
    spec = block.spec
    assert block.adherence.load_planned == block.adherence.planned * spec.minutes * spec.rpe
    assert block.adherence.load_done == block.adherence.done * spec.minutes * spec.rpe


def test_replayed_plan_has_the_same_block_session(demo):
    plan = demo.apply("normal_readiness").plan
    again = demo.engine.replay(ATHLETE, plan.version)
    assert session_of(again).prescription == session_of(plan).prescription
    assert again.content_hash == plan.content_hash


# ---- Real athletes live in real time ---------------------------------------------------------------

def test_outside_the_demo_every_request_uses_the_present(s):
    from app.goals import TaskUpdate
    s.demo.apply("normal_readiness")
    _, stored = s.store.athlete(ATHLETE)
    later = stored + timedelta(hours=5)
    s.store.now = lambda: later  # what build_services sets when demo mode is off, with the wall clock
    assert s.store.athlete(ATHLETE)[1] == later
    action = next(a for a in s.store.plan(ATHLETE).actions if a.start)
    s.goals.update_task(ATHLETE, TaskUpdate(action_id=action.id, status="done"), "t")
    assert s.store.records(ATHLETE, "task")[-1].at == later


def test_late_data_keeps_both_times(demo):
    _, clock = demo.engine.store.athlete(ATHLETE)
    demo.engine.ingest(ATHLETE, [SourceEvent(event_id="late-insole", source="daily_checkin", payload={"sleep_hours": 8},
                                             observed_at=clock - timedelta(hours=6))])
    o = next(o for o in demo.engine.store.observations(ATHLETE) if o.event_id == "late-insole")
    assert (o.observed_at, o.recorded_at) == (clock - timedelta(hours=6), clock)


def test_a_stalled_scheduler_turns_the_health_check_red(app):
    import threading
    import time
    from fastapi.testclient import TestClient
    scheduler = app.state.services.scheduler
    assert not scheduler.late  # never started, so nothing is expected of it
    scheduler._wanted = True
    assert scheduler.late  # it should be running and is not
    stop = threading.Event()
    scheduler._thread = threading.Thread(target=stop.wait, daemon=True)
    scheduler._thread.start()
    scheduler.demo, scheduler.last_beat = None, time.monotonic() - 10_000
    try:
        reply = TestClient(app).get("/api/health")
        assert reply.status_code == 503 and reply.json()["status"] == "degraded"
    finally:
        stop.set()
        scheduler._wanted, scheduler._thread = False, None


# ---- The AI gateway reserves, rechecks and charges every call --------------------------------------

def _gateway(**replies):
    from conftest import fake_ai
    return fake_ai(**{"plan_wording": {"reasons": []}, **replies})


def test_verification_is_charged_and_consent_is_asked_before_each_call():
    from app.narrator import TASK
    ai, asked = _gateway(), []
    ai.run(TASK, {"x": 1}, sent=lambda: asked.append(1) or True)
    assert len(asked) == 2 and [t for t, _ in ai.model.seen] == ["plan_wording", "wording_check"]


def test_consent_withdrawn_between_calls_stops_the_second_one():
    from app.narrator import TASK
    ai, answers = _gateway(), iter([True, False])
    reply = ai.run(TASK, {"x": 1}, sent=lambda: next(answers))
    assert reply.outcome == "not_sent" and [t for t, _ in ai.model.seen] == ["plan_wording"]


def test_calls_in_flight_count_against_the_daily_limit(monkeypatch):
    import app.ai as gateway
    from app.narrator import TASK
    monkeypatch.setattr(gateway, "DAILY_LIMIT", 2)
    ai = _gateway()
    ai._in_flight = 1  # another request is waiting for its reply
    assert ai.run(TASK, {"x": 1}).outcome == "not_sent" and ai.model.seen == []
    assert ai._in_flight == 1  # nothing leaked


def test_a_verification_timeout_falls_back_to_the_template(demo):
    from conftest import ALL
    from app.narrator import Narrator
    plan = demo.apply("normal_readiness").plan
    reasons = {"reasons": [{"action_id": a.id, "why": a.why_this} for a in plan.actions]}
    result = Narrator(_gateway(plan_wording=reasons, wording_check=TimeoutError("slow"))).narrate(plan, ALL)
    assert result.source == "template"


def test_cached_wording_is_bounded(demo, monkeypatch):
    import app.narrator as narrator
    from conftest import ALL
    monkeypatch.setattr(narrator, "CACHED", 3)
    plan = demo.apply("normal_readiness").plan
    n = narrator.Narrator(_gateway(plan_wording=lambda c: {"reasons": [{"action_id": a.id, "why": a.why_this} for a in plan.actions]}))
    for i in range(6):
        n.narrate(plan.model_copy(update={"content_hash": f"h{i}"}), ALL)
    assert list(n._cache) == ["h3", "h4", "h5"]


# ---- Edge cases -----------------------------------------------------------------------------------

def test_erasure_leaves_no_room_for_a_late_write(demo):
    from app.store import UnknownAthlete
    store = demo.engine.store
    _, clock = store.athlete(ATHLETE)
    store.erase(ATHLETE, "receipt")
    for late in (lambda: store.add_record(ATHLETE, "task", clock, "t", {"x": 1}),
                 lambda: demo.engine.ingest(ATHLETE, [SourceEvent(event_id="late", source="daily_checkin",
                                                                  payload={"sleep_hours": 8}, observed_at=clock)])):
        try:
            late()
            raise AssertionError("a write landed after erasure")
        except UnknownAthlete:
            pass
    assert not any(store.raw_rows(ATHLETE).values())


def test_no_schedule_is_unknown_not_empty(demo):
    other = demo.engine.store.athlete(ATHLETE)[0].model_copy(update={"id": "other"})
    _, clock = demo.engine.store.athlete(ATHLETE)
    demo.engine.register(other, clock)
    snapshot = demo.engine.snapshot("other")
    assert "games_next_12h" not in snapshot.values()
    from app.assessment import assess
    schedule = next(e for e in assess(snapshot, demo.engine.policy).evidence if e.id == "schedule")
    assert schedule.current < schedule.enough


def test_new_rules_with_the_same_plan_still_make_a_new_version(demo, monkeypatch):
    before = demo.engine.store.plan(ATHLETE)
    rules, body = demo.engine.rules()
    monkeypatch.setattr(demo.engine, "rules", lambda: ("new-rules", body))
    after = demo.engine.reevaluate(ATHLETE).plan
    assert after.content_hash == before.content_hash
    assert (after.version, after.rules) == (before.version + 1, "new-rules")


def test_the_plan_respects_daylight_saving(demo):
    """US clocks go back on 7 November 2027. The wind-down stays at 21:30 on the athlete's own clock."""
    from zoneinfo import ZoneInfo
    day = datetime(2027, 11, 7, 9, 0, tzinfo=ZoneInfo("America/New_York"))
    demo.engine.store.set_clock(ATHLETE, day)
    plan = demo.engine.ingest(ATHLETE, [SourceEvent(event_id="dst", source="daily_checkin",
                                                    payload={"sleep_hours": 6, "fatigue_1_to_10": 3}, observed_at=day)]).plan
    wind_down = next(a for a in plan.actions if a.option_id == "wind_down")
    local = wind_down.start.astimezone(ZoneInfo("America/New_York"))
    assert (local.hour, local.minute, local.utcoffset()) == (21, 30, timedelta(hours=-5))


# ---- Personal baselines inform and never decide ----------------------------------------------------

def test_baselines_say_what_is_unusual_for_this_athlete(app):
    from conftest import ATHLETE as A
    from fastapi.testclient import TestClient
    s = app.state.services
    s.demo.apply("changing_conditions")
    plan = s.store.plan(A)
    c = TestClient(app)
    c.post("/api/session", json={"person_id": "person-athlete"})
    ranges = {r["metric"]: r for r in c.get(f"/api/athletes/{A}/baselines").json()}
    assert ranges["sleep_hours"]["status"] == "unusually_low" and ranges["fatigue"]["status"] == "unusually_high"
    assert ranges["vertical_jump_in"]["status"] == "not_enough_history"
    assert s.store.plan(A) == plan  # asking changes nothing
    g = TestClient(app)
    g.post("/api/session", json={"person_id": "person-guardian"})
    assert g.get(f"/api/athletes/{A}/baselines").status_code == 403


def test_normal_test_noise_is_never_unusual():
    from app.baselines import _range
    from datetime import timezone
    r = _range("vertical_jump_in", "Vertical jump", "in", 31.4, datetime.now(timezone.utc), [32, 32, 32, 32, 32], 1.0)
    assert r.status == "usual"


def test_the_same_event_id_with_new_content_is_refused(demo):
    _, clock = demo.engine.store.athlete(ATHLETE)
    first = SourceEvent(event_id="same-id", source="daily_checkin", payload={"sleep_hours": 8}, observed_at=clock)
    assert demo.engine.ingest(ATHLETE, [first]).events[0].status == "accepted"
    assert demo.engine.ingest(ATHLETE, [first]).events[0].status == "duplicate"
    again = demo.engine.ingest(ATHLETE, [first.model_copy(update={"payload": {"sleep_hours": 4}})]).events[0]
    assert again.status == "rejected" and "different content" in again.reason
    assert demo.engine.snapshot(ATHLETE).values()["sleep_hours"] == 8
