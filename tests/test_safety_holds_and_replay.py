"""Promises that must hold: risks held through silence, screened words never sent, consent in the scheduler, replay, append-only history."""
import sqlite3
from datetime import timedelta
from itertools import count

import pytest
from conftest import ALL, ATHLETE, fake_ai
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import SourceEvent
from app.narrator import Narrator
from app.policy import load_policy
from app.services import ROOT, build_services

BASE = f"/api/athletes/{ATHLETE}"
ids = count()
NO_WORDS = {"found": [], "concern": "none"}


@pytest.fixture
def s():
    services = build_services(narrator=Narrator(fake_ai(read_checkin=NO_WORDS, understand_question={"choice": "goals", "test": "none"})))
    services.demo.apply("normal_readiness")
    send(services, 0, schedule={"games": [], "all_cancelled": True})  # no game, so only the athlete's condition sets the limits
    return services


def send(s, hours, ago=0, **payloads):
    _, now = s.store.athlete(ATHLETE)
    later = now + timedelta(hours=hours)
    events = [SourceEvent(event_id=f"r{next(ids)}", source=source, observed_at=later - timedelta(hours=ago), payload=p)
              for source, p in payloads.items()]
    result = s.engine.ingest(ATHLETE, events, as_of=later)
    assert all(e.status == "accepted" for e in result.events), result.events
    return result.plan


def limits(plan):
    return plan.assessment.max_load, plan.assessment.max_rpe


FRESH = {"daily_checkin": {"sleep_hours": 9, "fatigue_1_to_10": 1}, "nutrition_log": {"breakfast": "eaten", "hydration": "adequate"}}


def client(app, who):
    c = TestClient(app)
    c.post("/api/session", json={"person_id": f"person-{who}"})
    return c


# ---- Pain -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("days", [1, 3.1, 30])
def test_pain_stays_until_someone_says_it_has_gone(s, days):
    send(s, 0, daily_checkin={"pain": "reported"})
    plan = send(s, days * 24, **FRESH)
    assert "training" in plan.assessment.blocked_tags and plan.load_used == 0
    assert any("Pain" in r.evidence for r in plan.assessment.reviews)
    cleared = send(s, 0, daily_checkin={"pain": "none"})
    assert "training" not in cleared.assessment.blocked_tags


def test_a_debrief_without_pain_does_not_clear_it():
    s = build_services(narrator=Narrator())
    s.demo.apply("schedule_change")
    send(s, 0, daily_checkin={"pain": "reported"})
    plan = s.demo.advance(24).plan
    app = create_app(narrator=Narrator())
    app.state.services = s
    game = client(app, "athlete").get(f"{BASE}/home").json()["awaiting_debrief"][0]
    body = {"game": game, "effort": 5, "fatigue": 3, "pain": False, "went_well": "defense", "work_on": "finishing"}
    assert client(app, "athlete").post(f"{BASE}/debrief", json=body).status_code == 200
    assert s.engine.snapshot(ATHLETE).values()["pain_report"] == "reported" and "training" in plan.assessment.blocked_tags


# ---- Silence --------------------------------------------------------------------------------------

BAD = [
    {"daily_checkin": {"sleep_hours": 4, "fatigue_1_to_10": 9}},
    {"daily_checkin": {"sleep_hours": 5, "fatigue_1_to_10": 2}},
    {"daily_checkin": {"sleep_hours": 6.5, "fatigue_1_to_10": 7}},
    {"pressure_wearable": {"left_right_asymmetry_pct": 18, "signal_quality": 1, "calibrated": True}},
    {"daily_checkin": {"sleep_hours": 6.5, "fatigue_1_to_10": 7},
     "pressure_wearable": {"left_right_asymmetry_pct": 18, "signal_quality": 1, "calibrated": True}},
]


@pytest.mark.parametrize("bad", BAD, ids=["both bad", "short sleep", "both moderate", "asymmetry", "mixed"])
def test_silence_never_loosens_the_limits(s, bad):
    before = send(s, 0, **bad)
    blocked = {"high_intensity"} & set(before.assessment.blocked_tags)
    for _ in range(40):  # ten days
        plan = send(s, 6)
        assert limits(plan) <= limits(before) and plan.assessment.max_rpe <= before.assessment.max_rpe
        assert blocked <= set(plan.assessment.blocked_tags)
        before = plan


def test_a_new_reading_ends_the_hold(s):
    send(s, 0, **BAD[0])
    held = send(s, 30)
    assert any("Fatigue is rated 9/10 (last known on July" in x.evidence for x in held.assessment.signals)
    assert send(s, 0, **FRESH).assessment.band == "ready"


def test_half_a_checkin_does_not_end_the_other_half(s):
    send(s, 0, **BAD[0])
    plan = send(s, 30, daily_checkin={"fatigue_1_to_10": 1})
    assert "sleep_short" in {x.id for x in plan.assessment.signals} and "fatigue_high" not in {x.id for x in plan.assessment.signals}


def test_a_good_reading_is_not_held(s):
    send(s, 0, **FRESH)
    plan = send(s, 30)
    assert {x.id for x in plan.assessment.signals if x.severity == "moderate"} >= {"checkin_missing"} and plan.assessment.band == "modified"


def test_waiting_out_a_movement_flag_does_not_bring_back_impact_work(s):
    send(s, 0, **BAD[3])
    plan = send(s, 80, **FRESH)
    assert {"jump", "sprint", "cut", "high_intensity"} <= set(plan.assessment.blocked_tags)


def test_guardian_profile_hides_expired_private_readings():
    app = create_app(narrator=Narrator())
    app.state.services.demo.apply("changing_conditions")
    client(app, "athlete").put(f"{BASE}/consents", json={"purpose": "guardian_sharing", "granted": True})
    client(app, "athlete").post("/api/demo/clock", json={"hours": 60})
    assert "recruiting_stress" in client(app, "athlete").get(f"{BASE}/profile").json()["expired"]
    assert "recruiting" not in client(app, "guardian").get(f"{BASE}/profile").text.lower()


# ---- Words that match a screen -------------------------------------------------------------------

@pytest.mark.parametrize("text", ["my knee hurts and I slept 8 hours", "i want to die", "slept 8, took some creatine"])
def test_checkin_words_that_match_a_screen_are_never_sent(s, text):
    assert s.checkin.read(ATHLETE, text, ALL).notice
    assert not s.ai.model.seen
    s.checkin.read(ATHLETE, "slept 8 hours", ALL)
    assert len(s.ai.model.seen) == 1


# ---- The scheduler --------------------------------------------------------------------------------

def withdraw(s, granted=False):
    s.access.set_consent(ATHLETE, s.store.person("person-guardian"), "coaching", granted)


def test_scheduler_does_not_use_data_without_consent(s):
    _, now = s.store.athlete(ATHLETE)
    version = s.store.plan(ATHLETE).version
    withdraw(s)
    assert s.engine.tick(now + timedelta(days=3)) == [] and s.store.plan(ATHLETE).version == version
    entry = s.store.audit(ATHLETE)[0][1]
    assert (entry.actor, entry.action, entry.allowed) == ("thryve", "plan.refresh", False)
    count = len(s.store.audit(ATHLETE))
    s.engine.tick(now + timedelta(days=4))  # asked once, not every minute
    assert len(s.store.audit(ATHLETE)) == count


def test_scheduler_work_is_in_the_audit_log(s):
    _, now = s.store.athlete(ATHLETE)
    assert s.engine.tick(now + timedelta(days=3)) == [ATHLETE]
    entry = s.store.audit(ATHLETE)[0][1]
    assert (entry.actor, entry.action, entry.allowed) == ("thryve", "plan.refresh", True)


def test_giving_consent_again_brings_the_plan_up_to_date():
    app = create_app(narrator=Narrator())
    s, guardian = app.state.services, client(app, "guardian")
    guardian.put(f"{BASE}/consents", json={"purpose": "coaching", "granted": False})
    _, now = s.store.athlete(ATHLETE)
    s.engine.tick(now + timedelta(days=3))
    assert s.store.due(now + timedelta(days=9)) == []
    guardian.put(f"{BASE}/consents", json={"purpose": "coaching", "granted": True})
    assert s.store.due(now + timedelta(days=9)) == [ATHLETE]


def test_a_restart_does_not_plan_without_consent(tmp_path, monkeypatch):
    file = str(tmp_path / "t.db")
    s = build_services(file, Narrator())
    withdraw(s)
    version = s.store.plan(ATHLETE).version
    s.store.close()
    policy = load_policy(ROOT / "policies")
    monkeypatch.setattr("app.services.load_policy", lambda _: policy.model_copy(update={"version": "new"}))
    again = build_services(file, Narrator())
    assert again.store.plan(ATHLETE).version == version


# ---- Replay -----------------------------------------------------------------------------------------

def test_every_past_plan_can_be_made_again(s):
    s.demo.apply("changing_conditions")
    plan = s.store.plan(ATHLETE)
    done = next(a for a in plan.actions if a.load)
    s.store.add_record(ATHLETE, "task", plan.as_of, "person-athlete",
                       {"action_id": done.id, "option_id": done.option_id, "title": done.title, "plan_version": plan.version, "status": "done"})
    s.engine.set_coach(ATHLETE, "mental", True, "person-athlete")
    s.demo.apply("schedule_change")
    s.demo.apply("retest_fair")
    plans = s.store.plans(ATHLETE)
    assert len(plans) > 5
    for plan in plans:
        assert s.engine.replay(ATHLETE, plan.version).content_hash == plan.content_hash


def test_late_data_does_not_change_a_replay(s):
    plan = send(s, 0, **FRESH)
    send(s, 1, ago=0.9, daily_checkin={"sleep_hours": 3, "fatigue_1_to_10": 10})
    before = plan.version
    late = SourceEvent(event_id="late", source="daily_checkin", observed_at=plan.as_of, payload={"sleep_hours": 2, "fatigue_1_to_10": 10})
    s.engine.ingest(ATHLETE, [late])
    row = next(o for o in s.store.observations(ATHLETE) if o.event_id == "late")
    assert row.recorded_at > row.observed_at
    assert s.engine.replay(ATHLETE, before).content_hash == plan.content_hash


def test_replay_uses_the_rules_of_the_time(s):
    old = send(s, 0, **FRESH)
    coach = next(c for c in s.engine.coaches.all() if c.spec.id == "performance")
    id_before = s.engine.rules()[0]
    coach_file = coach.spec.model_copy(update={"needs": coach.spec.needs[:1]})
    s.engine.coaches._coaches["performance"] = type(coach)(coach_file)  # an edited coach file
    assert s.engine.rules()[0] != id_before
    new = s.engine.reevaluate(ATHLETE).plan
    assert new.version > old.version and new.policy_version == old.policy_version and new.rules != old.rules
    assert s.engine.replay(ATHLETE, old.version).content_hash == old.content_hash


def test_insert_or_replace_cannot_rewrite_history(s):
    db = s.store._db
    for sql in ("INSERT OR REPLACE INTO plans SELECT athlete_id, version, '{}' FROM plans",
                "INSERT OR REPLACE INTO events SELECT athlete_id, event_id, '{}' FROM events",
                "INSERT OR REPLACE INTO observations SELECT seq, athlete_id, '{}' FROM observations",
                "INSERT OR REPLACE INTO records SELECT seq, athlete_id, kind, '{}' FROM records"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute(sql)


# ---- Other checks -----------------------------------------------------------------------------------

def test_guardian_is_not_told_that_a_coach_was_switched():
    app = create_app(narrator=Narrator())
    athlete = client(app, "athlete")
    assert athlete.patch(f"{BASE}/coaches/mental", json={"enabled": True}).status_code == 200
    log = lambda who: [e["action"] for e in client(app, who).get(f"{BASE}/family").json()["access_log"]]
    assert "coaches.write" in log("athlete") and "coaches.write" not in log("guardian")


def test_one_athlete_cannot_use_the_whole_model_budget(s, monkeypatch):
    monkeypatch.setattr("app.ai.ATHLETE_LIMIT", 2)
    person = s.store.person("person-athlete")
    for who in ("athlete", "guardian"):
        s.access.set_consent(ATHLETE, s.store.person(f"person-{who}"), "ai_understanding", True)
    for _ in range(4):
        assert s.copilot.ask(ATHLETE, "what are my goals", s.permit(person, ATHLETE)).topic == "goals"
    assert len(s.ai.model.seen) == 2
