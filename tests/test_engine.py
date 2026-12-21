"""Scenario, invariant and extensibility tests."""
from __future__ import annotations

import itertools
import re
import sqlite3
from datetime import timedelta

import pytest
from conftest import ATHLETE, ROOT, build

from app.coaches import PolicyCoach
from app.models import SourceEvent
from app.policy import CoachSpec, Condition, check_coach

IMPACT = {"training", "jump", "sprint", "cut", "high_intensity"}
counter = itertools.count()


def send(demo, source, payload, minutes_ago=0, event_id=None, **kw):
    _, clock = demo.engine.store.athlete(ATHLETE)
    event = SourceEvent(event_id=event_id or f"t{next(counter)}", source=source, payload=payload,
                        observed_at=clock - timedelta(minutes=minutes_ago))
    return demo.engine.ingest(ATHLETE, [event], **kw)


def chosen(plan):
    return {a.option_id for a in plan.actions}


def tags(plan):
    return {t for a in plan.actions for t in a.tags}


def assert_consistent(plan):
    a = plan.assessment
    assert not tags(plan) & set(a.blocked_tags)
    assert plan.load_used == sum(x.load for x in plan.actions) <= a.max_load
    timed = sorted((x.start, x.end) for x in plan.actions if x.start)
    timed = sorted(timed + [(g, g + timedelta(minutes=90)) for g in plan.games])
    assert all(end <= start for (_, end), (start, _) in zip(timed, timed[1:])), "overlap"
    assert all(x.start >= plan.as_of for x in plan.actions if x.start)


# ---- The three assessment scenarios -----------------------------------------------

def test_normal_readiness_keeps_planned_session_within_shared_budget(demo):
    plan = demo.apply("normal_readiness").plan
    assert plan.assessment.band == "ready"
    assert {"planned_power_speed", "trimmed_skills", "pre_session_snack"} <= chosen(plan)
    skills = next(d for d in plan.decisions if d.need_id == "skill_work")
    assert "Shared training budget" in skills.rejected[0].reasons[0]
    assert not plan.assessment.reviews
    assert_consistent(plan)


def test_changing_conditions_protects_the_athlete(demo):
    demo.apply("normal_readiness")
    plan = demo.apply("changing_conditions").plan
    assert plan.assessment.band == "protect"
    assert not tags(plan) & IMPACT
    assert {"replace_breakfast", "rebuild_fluids", "low_impact_activation", "form_shooting", "wind_down"} <= chosen(plan)
    start = {a.option_id: a.start for a in plan.actions}
    assert start["replace_breakfast"] < start["low_impact_activation"] < start["form_shooting"]
    assert [r.audience for r in plan.assessment.reviews] == ["Athletic trainer"]
    swap = next(c for c in plan.changes if c.need_id == "physical_development")
    assert swap.kind == "replaced" and any("18%" in b for b in swap.because)
    assert_consistent(plan)


def test_schedule_change_removes_training_and_covers_both_games(demo):
    demo.apply("normal_readiness")
    demo.apply("changing_conditions")
    plan = demo.apply("schedule_change").plan
    assert len(plan.games) == 2 and plan.load_used == 0
    assert not tags(plan) & (IMPACT | {"activation", "skill_low"})
    for option in ("gradual_warmup", "pre_game_meal", "cooldown"):
        assert sum(a.option_id == option for a in plan.actions) == 2
    audiences = {r.audience for r in plan.assessment.reviews}
    assert audiences == {"Athletic trainer", "Team coach and guardian"}
    assert_consistent(plan)


def test_schedule_and_condition_are_independent(demo):
    demo.apply("normal_readiness")
    plan = demo.apply("schedule_change").plan
    assert plan.assessment.band == "ready" and plan.load_used == 0
    assert {r.audience for r in plan.assessment.reviews} == {"Team coach and guardian"}
    assert_consistent(plan)


def test_engine_does_not_know_about_scenarios(demo):
    for path in (ROOT / "app").glob("*.py"):
        if path.name not in ("demo.py", "main.py"):
            text = path.read_text(encoding="utf-8")
            assert not any(s in text for s in demo.scenarios), path.name


# ---- Safety invariants ---------------------------------------------------------------

LADDERS = {  # each list runs from best to worst
    "sleep_hours": [9, 7, 6.5, 6, 5.9, 3],
    "fatigue": [1, 5, 6, 7.9, 8, 10],
    "jump": [32, 30.4, 30, 28.8, 24],
    "asymmetry": [0, 9.9, 10, 14.9, 15, 40],
    "first_step": [0, -5, -9.9, -10, -30],
    "next_game_h": [100, 30, 29, 12, 4],
}


def plan_for(demo, sleep_hours=9, fatigue=1, jump=32, asymmetry=0, first_step=0, next_game_h=100):
    _, clock = demo.engine.store.athlete(ATHLETE)
    rows = [("daily_checkin", {"sleep_hours": sleep_hours, "fatigue_1_to_10": fatigue}),
            ("performance_test", {"test": "vertical_jump", "inches": jump}),
            ("pressure_wearable", {"left_right_asymmetry_pct": asymmetry, "signal_quality": 1, "calibrated": True}),
            ("camera_biomechanics", {"first_step_accel_change_pct": first_step, "tracking_confidence": 1}),
            ("schedule", {"games_in_hours": [next_game_h]})]
    return demo.engine.ingest(ATHLETE, [SourceEvent(event_id=f"t{next(counter)}", source=s, payload=p, observed_at=clock)
                                        for s, p in rows]).plan


@pytest.mark.parametrize("worsened", LADDERS)
def test_worse_input_never_loosens_the_plan(worsened):
    demo = build()
    demo.apply("normal_readiness")
    contexts = [{}, {"fatigue": 6}, {"sleep_hours": 5}, {"asymmetry": 12}, {"next_game_h": 24}, {"jump": 28, "fatigue": 8}]
    for context in contexts:
        previous = None
        for value in LADDERS[worsened]:
            plan = plan_for(demo, **{**context, worsened: value})
            assert_consistent(plan)
            if previous:
                assert plan.assessment.max_load <= previous.assessment.max_load
                assert plan.assessment.max_rpe <= previous.assessment.max_rpe
                assert set(previous.assessment.blocked_tags) <= set(plan.assessment.blocked_tags)
                assert plan.load_used <= previous.load_used
            previous = plan


def test_plans_stay_consistent_for_awkward_schedules(demo):
    demo.apply("changing_conditions")
    for games in ([0.1], [0.5, 2], [1, 2.6, 5], [11.9], [12.1], [3, 3], []):
        assert send(demo, "schedule", {"games_in_hours": games}).plan is not None
        plan = demo.engine.store.plan(ATHLETE)
        if games != [3, 3]:  # double-booked games overlap by definition
            assert_consistent(plan)


def test_training_is_not_scheduled_during_or_right_after_a_game(demo):
    demo.apply("normal_readiness")
    _, clock = demo.engine.store.athlete(ATHLETE)
    send(demo, "schedule", {"games_in_hours": [1]})
    for later in (1.5, 3):
        plan = demo.engine.ingest(ATHLETE, [], as_of=clock + timedelta(hours=later)).plan
        assert plan.load_used == 0 and "training" not in tags(plan)
        assert_consistent(plan)


# ---- Data handling -----------------------------------------------------------------

def test_replay_is_deterministic():
    hashes = []
    for _ in range(2):
        demo = build()
        hashes.append([demo.apply(s).plan.content_hash for s in demo.scenarios])
    assert hashes[0] == hashes[1]


def test_duplicate_events_change_nothing(demo):
    first = demo.apply("changing_conditions").plan
    again = demo.apply("changing_conditions")
    assert {e.status for e in again.events} == {"duplicate"}
    assert not again.plan_changed and again.plan.version == first.version


def test_reused_id_with_new_content_is_rejected(demo):
    demo.apply("normal_readiness")
    assert send(demo, "daily_checkin", {"sleep_hours": 8}, event_id="x").events[0].status == "accepted"
    assert send(demo, "daily_checkin", {"sleep_hours": 2}, event_id="x").events[0].status == "rejected"
    assert demo.engine.snapshot(ATHLETE).values()["sleep_hours"] == 8


def test_late_events_are_ordered_by_observation_time(demo):
    demo.apply("normal_readiness")
    result = send(demo, "daily_checkin", {"sleep_hours": 3, "fatigue_1_to_10": 9}, minutes_ago=600)
    assert result.events[0].status == "accepted" and not result.plan_changed


def test_stale_and_low_quality_readings_are_reported_not_used(demo):
    demo.apply("normal_readiness")
    _, clock = demo.engine.store.athlete(ATHLETE)
    send(demo, "pressure_wearable", {"left_right_asymmetry_pct": 35, "signal_quality": 0.4, "calibrated": True})
    snapshot = demo.engine.snapshot(ATHLETE)
    assert snapshot.values()["loading_asymmetry_pct"] == 4
    assert any("signal quality" in e.reason for e in snapshot.excluded)

    plan = demo.engine.ingest(ATHLETE, [], as_of=clock + timedelta(hours=30)).plan
    assert "sleep_hours" in demo.engine.snapshot(ATHLETE).missing
    assert plan.assessment.band == "modified" and plan.confidence != "High"


@pytest.mark.parametrize("source, payload", [
    ("daily_checkin", {"sleep_hours": 40}), ("daily_checkin", {"sleep_hours": "eight"}), ("daily_checkin", {}),
    ("daily_checkin", {"fatigue_1_to_10": float("nan")}), ("daily_checkin", {"fatigue_1_to_10": True}),
    ("nutrition_log", {"breakfast": "maybe"}), ("schedule", {"games": ["tomorrow"]}),
    ("schedule", {"games": ["2027-07-09T10:00:00"]}), ("schedule", {"games": None}), ("unknown_device", {"x": 1}),
    ("camera_biomechanics", {"first_step_accel_change_pct": -12, "tracking_confidence": "high"}),
])
def test_invalid_payloads_are_rejected_without_side_effects(demo, source, payload):
    before = demo.engine.store.observations(ATHLETE)
    assert send(demo, source, payload).events[0].status == "rejected"
    assert demo.engine.store.observations(ATHLETE) == before


def test_future_events_are_rejected(demo):
    assert send(demo, "daily_checkin", {"sleep_hours": 8}, minutes_ago=-6).events[0].status == "rejected"


def test_observations_are_append_only(demo):
    for sql in ("UPDATE observations SET body='{}'", "DELETE FROM observations", "DELETE FROM plans"):
        with pytest.raises(sqlite3.IntegrityError):
            demo.engine.store._db.execute(sql)


# ---- Coaches ---------------------------------------------------------------------

def test_each_coach_sees_only_declared_readings(demo, monkeypatch):
    seen = {}
    original = PolicyCoach.propose
    monkeypatch.setattr(PolicyCoach, "propose", lambda self, view: seen.update({self.spec.id: set(view)}) or original(self, view))
    demo.apply("changing_conditions")
    assert "recruiting_stress" not in set().union(*seen.values())
    assert all(view <= set(demo.engine.coaches._coaches[cid].spec.reads) for cid, view in seen.items())


def test_private_signal_is_not_named_in_other_coaches_output(demo):
    plan = demo.apply("changing_conditions").plan
    shared = str([d.model_dump() for d in plan.decisions]) + str([a.model_dump() for a in plan.actions])
    assert "recruiter" not in shared and "Private wellbeing signal" in shared


def test_enabling_a_fourth_coach_covers_the_open_signal(demo):
    plan = demo.apply("changing_conditions").plan
    assert "Mental Performance Coach is not active" in plan.unassigned[0]
    demo.engine.set_coach(ATHLETE, "mental", True, "t")
    plan = demo.engine.reevaluate(ATHLETE).plan
    assert "daily_reset" in chosen(plan) and not plan.unassigned
    assert_consistent(plan)


def test_training_needs_fuel_so_removing_nutrition_removes_training(demo):
    demo.apply("normal_readiness")
    demo.engine.set_coach(ATHLETE, "nutrition", False, "t")
    plan = demo.engine.reevaluate(ATHLETE).plan
    assert "training" not in tags(plan)


def new_coach(**need):
    return {"id": "leadership", "name": "Leadership Coach", "enabled": True, "color": 5, "reads": ["fatigue"], "needs": [{
        "id": "team_talk", "title": "Team talk", "priority": 60, "goals": ["Leadership"], **need,
        "options": [{"id": "huddle", "title": "Lead a huddle", "detail": "-", "rationale": "-", "minutes": 5, "tags": ["seated"], "activity": "seated",
                     "anchor": {"at": "session"}}]}]}


def test_new_coach_joins_from_configuration_alone(demo):
    demo.engine.coaches.add(PolicyCoach(check_coach(CoachSpec(**new_coach()), demo.engine.policy)))
    plan = demo.apply("normal_readiness").plan
    assert "huddle" in chosen(plan)
    assert_consistent(plan)


def test_policy_mistakes_fail_at_load_time(demo):
    undeclared = new_coach(when={"metric": "recruiting_stress", "op": "eq", "value": "elevated"})
    with pytest.raises(ValueError, match="undeclared"):
        check_coach(CoachSpec(**undeclared), demo.engine.policy)
    with pytest.raises(ValueError):
        Condition(metric="fatigue", op="__import__", value=1)
    with pytest.raises(ValueError):
        Condition(metric="fatigue")


def test_no_clearance_or_diagnosis_language_in_policies():
    text = " ".join(p.read_text(encoding="utf-8") for p in (ROOT / "policies").rglob("*.yaml"))
    text = text.replace("Thryve does not clear athletes to play", "").replace("This reading is not a diagnosis", "")
    assert not re.search(r"cleared|clearance|diagnos|safe to play", text, re.I)


def test_scenarios_do_not_depend_on_earlier_schedule_edits(demo):
    demo.apply("normal_readiness")
    send(demo, "schedule", {"games_in_hours": [6]})
    assert demo.apply("changing_conditions").plan.content_hash == build().apply("changing_conditions").plan.content_hash
