"""The final check, pain before games, trust in who sent a reading, schedule messages, and consent on every path."""
from datetime import timedelta

import pytest
from conftest import ATHLETE
from fastapi.testclient import TestClient

from app.goals import TaskUpdate
from app.main import create_app
from app.models import Person, SourceEvent
from app.narrator import Narrator
from app.services import build_services
from app.validator import validate

BASE = f"/api/athletes/{ATHLETE}"


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


def client(app, person="athlete"):
    c = TestClient(app)
    assert c.post("/api/session", json={"person_id": f"person-{person}"}).status_code == 200
    return c


def now(s):
    return s.store.athlete(ATHLETE)[1]


def send(s, source, payload, device=None):
    event = SourceEvent(event_id=f"{source}-{now(s)}-{payload}", source=source, observed_at=now(s), payload=payload, device=device or {})
    return s.engine.ingest(ATHLETE, [event])


def check(s, plan):
    specs = [c.spec for c in s.engine.coaches.all() if c.spec.name in plan.coaches]
    return {c.id: c.problems for c in validate(plan, s.engine.snapshot(ATHLETE), s.engine.policy, specs, []).checks if c.problems}


# ---- Pain stops every physical action, including game-day ones ----------------------------------

def test_pain_before_games_removes_warmups_and_cooldowns(s):
    s.demo.apply("schedule_change")  # two games today
    assert any(a.need_id == "game_warmup" for a in s.store.plan(ATHLETE).actions)
    plan = send(s, "daily_checkin", {"pain": "reported"}).plan
    assert [a.title for a in plan.actions if a.activity == "physical"] == []
    assert not plan.validation.fallback  # the planner itself removed them; the final check did not have to
    assert any("play" in r.reason for r in plan.assessment.reviews)


def test_final_check_catches_a_warmup_planned_through_pain(s):
    s.demo.apply("schedule_change")
    before = s.store.plan(ATHLETE)  # still has the warm-ups, which carry no training load
    send(s, "daily_checkin", {"pain": "reported"})
    sneaked = before.model_copy(update={"assessment": s.store.plan(ATHLETE).assessment})
    problems = check(s, sneaked)
    assert any("warm-up" in p for p in problems["human"]) and "limits" in problems


# ---- A person cannot send, or overwrite, a device's reading ----------------------------------------

def test_athlete_cannot_post_wearable_readings(app):
    c = client(app)
    c.post("/api/demo/scenarios/changing_conditions")
    event = {"event_id": "fake-1", "source": "pressure_wearable", "observed_at": c.get(f"{BASE}/profile").json()["as_of"],
             "payload": {"left_right_asymmetry_pct": 0, "signal_quality": 1, "calibrated": True}}
    response = c.post(f"{BASE}/observations", json={"events": [event]})
    assert response.status_code == 403 and "Nothing was recorded" in response.text
    assert c.get(f"{BASE}/profile").json()["readings"]["loading_asymmetry_pct"]["value"] == 18
    assert "asymmetry_large" in {x["id"] for x in c.get(f"{BASE}/plans/latest").json()["assessment"]["signals"]}


def test_self_timed_test_does_not_replace_a_verified_one(app):
    c = client(app)
    c.post("/api/demo/scenarios/changing_conditions")  # an administrator measured 28 in
    at = c.get(f"{BASE}/profile").json()["as_of"]
    event = {"event_id": "self-jump", "source": "performance_test", "observed_at": at, "payload": {"test": "vertical_jump", "inches": 33}}
    assert c.post(f"{BASE}/observations", json={"events": [event]}).json()["events"][0]["status"] == "accepted"
    profile = c.get(f"{BASE}/profile").json()
    assert profile["readings"]["vertical_jump_in"]["value"] == 28
    assert any("still stands" in e["reason"] for e in profile["excluded"])


# ---- A malformed schedule changes nothing ----------------------------------------------------------

@pytest.mark.parametrize("payload", [
    {"games": {}}, {"games": ""}, {"games_in_hours": {}}, {"games": None}, {"games": []}, {"games_in_hours": []},
    {"games": ["2027-07-09T10:00:00-04:00"], "all_cancelled": True}, {"games": [], "surprise": 1}, {"games_in_hours": [True]},
])
def test_malformed_schedule_is_rejected_and_games_stay(s, payload):
    games = s.engine.snapshot(ATHLETE).games
    assert games
    result = send(s, "schedule", payload)
    assert result.events[0].status == "rejected"
    assert s.engine.snapshot(ATHLETE).games == games


def test_cancelling_every_game_must_be_said(s):
    assert send(s, "schedule", {"games": [], "all_cancelled": True}).events[0].status == "accepted"
    assert s.engine.snapshot(ATHLETE).games == []


# ---- The final check enforces the day's time windows on its own ------------------------------------

def test_session_moved_two_days_ahead_is_caught(s):
    s.demo.apply("normal_readiness")
    plan = s.store.plan(ATHLETE)
    session = next(a for a in plan.actions if a.option_id == "planned_power_speed")
    later = session.model_copy(update={"start": session.start + timedelta(days=2), "end": session.end + timedelta(days=2)})
    moved = plan.model_copy(update={"actions": [later if a is session else a for a in plan.actions]})
    assert check(s, plan) == {}
    assert check(s, moved)["time"]  # outside today's session window, and more than 36 hours ahead
    one_day = plan.model_copy(update={"actions": [session.model_copy(update={"start": session.start + timedelta(hours=14),
                                                                            "end": session.end + timedelta(hours=14)})]})
    assert any("today" in p for p in check(s, one_day)["time"])


def test_final_check_does_not_trust_the_plans_own_assessment(s):
    s.demo.apply("changing_conditions")  # Protect: load is capped at 120
    plan = s.store.plan(ATHLETE)
    loose = plan.model_copy(update={"assessment": plan.assessment.model_copy(update={"max_load": 10_000, "max_rpe": 10})})
    big = next(o for c in s.engine.coaches.all() for n in c.spec.needs for o in n.options if o.id == "planned_power_speed")
    session = plan.actions[0].model_copy(update={
        "id": "x", "need_id": "physical_development", "option_id": big.id, "coach_id": "performance", "title": big.title,
        "detail": big.detail, "rpe": big.rpe, "load": big.load, "tags": big.tags, "activity": big.activity, "start": None, "end": None})
    forged = loose.model_copy(update={"actions": [session], "load_used": big.load})
    assert "budget" in check(s, forged)


# ---- No plan is made while daily coaching is off, whatever asks for it ------------------------------

def test_development_cannot_make_a_plan_without_coaching_consent(app):
    c = client(app)
    blocks = c.get(f"{BASE}/development").json()["blocks"]
    active = next(b for b in blocks if b["status"] == "active")
    version = c.get(f"{BASE}/plans/latest").json()["version"]
    for person in ("athlete", "guardian"):
        assert client(app, person).put(f"{BASE}/consents", json={"purpose": "coaching", "granted": False}).status_code == 200
    assert c.post(f"{BASE}/blocks/decision", json={"block_id": active["id"], "decision": "retire"}).status_code == 200
    s = app.state.services
    assert s.store.plan(ATHLETE).version == version


# ---- Finishing an action updates the plan at once; ids name one instance ----------------------------

def test_completing_an_action_updates_the_plan(s):
    s.demo.apply("normal_readiness")
    plan = s.store.plan(ATHLETE)
    session = next(a for a in plan.actions if a.load)
    s.goals.update_task(ATHLETE, TaskUpdate(action_id=session.id, status="done", plan_version=plan.version), "t")
    after = s.store.plan(ATHLETE)
    assert after.version == plan.version + 1 and session.id not in {a.id for a in after.actions}


def test_stale_screen_is_refused(s):
    s.demo.apply("normal_readiness")
    plan = s.store.plan(ATHLETE)
    first, second = [a for a in plan.actions if a.load][:2]
    s.goals.update_task(ATHLETE, TaskUpdate(action_id=first.id, status="done", plan_version=plan.version), "t")
    with pytest.raises(Exception, match="plan changed"):
        s.goals.update_task(ATHLETE, TaskUpdate(action_id=second.id, status="done", plan_version=plan.version), "t")


def test_each_game_gets_its_own_action_ids(s):
    s.demo.apply("schedule_change")
    warmups = [a.id for a in s.store.plan(ATHLETE).actions if a.need_id == "game_warmup"]
    assert len(warmups) == 2 and len(set(warmups)) == 2


def test_warmup_done_for_one_game_is_still_planned_for_the_next(s):
    s.demo.apply("schedule_change")
    first, second = [a for a in s.store.plan(ATHLETE).actions if a.need_id == "game_warmup"]
    s.goals.update_task(ATHLETE, TaskUpdate(action_id=first.id, status="done"), "t")
    ids = {a.id for a in s.store.plan(ATHLETE).actions}
    assert first.id not in ids and second.id in ids


# ---- A family sees only its own people -----------------------------------------------------------

def test_family_view_does_not_list_unrelated_people(app):
    app.state.services.store.save_person(Person(id="person-stranger", name="Unrelated Person", role="guardian", athletes=["someone-else"]))
    body = client(app, "guardian").get(f"{BASE}/family").json()
    assert "person-stranger" not in body["people"] and "Unrelated Person" not in str(body)
    assert "person-guardian" in body["people"]


# ---- Simulated time is a demo tool ----------------------------------------------------------------

def test_as_of_is_refused_outside_demo_mode(monkeypatch):
    monkeypatch.setenv("THRYVE_DEMO_MODE", "off")
    app = create_app(narrator=Narrator())
    s = app.state.services
    s.demo.reset()
    c = TestClient(app)
    token = s.sessions.issue("person-athlete")
    event = {"event_id": "a", "source": "daily_checkin", "observed_at": now(s).isoformat(), "payload": {"sleep_hours": 8}}
    r = c.post(f"{BASE}/observations", headers={"Authorization": f"Bearer {token}"},
               json={"events": [event], "as_of": (now(s) + timedelta(hours=1)).isoformat()})
    assert r.status_code == 422 and "demo mode" in r.text
