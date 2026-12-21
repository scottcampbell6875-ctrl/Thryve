# Analyses, estimates and recommendations must agree with each other and read as plain statements.
import re

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.narrator import Narrator

BASE = "/api/athletes/athlete-001"


@pytest.fixture
def athlete():
    client = TestClient(create_app(narrator=Narrator()))
    assert client.post("/api/session", json={"person_id": "person-athlete"}).status_code == 200
    client.post(f"{BASE}/onboarding/complete")
    return client


def scenario(client, name):
    assert client.post(f"/api/demo/scenarios/{name}").status_code == 200


def estimate(state, label):
    return next(e for d in state["domains"] for e in d["estimates"] if e["label"] == label)


def test_the_brief_and_the_training_load_count_the_same_sessions(athlete):
    # Sessions imported with the history have no plan version. The brief counted them; the load said "none recorded".
    scenario(athlete, "normal_readiness")
    brief, state = athlete.get(f"{BASE}/brief").json(), athlete.get(f"{BASE}/state").json()
    assert brief["headline"].startswith("In the last 7 days: 1 training session")
    assert state["training"]["sessions_7d"] == 1 and state["training"]["acute_7d"] > 0
    assert "No finished training" not in state["training"]["statement"]


def test_a_test_estimate_shows_the_latest_test_and_says_why_an_unfair_one_is_left_out(athlete):
    scenario(athlete, "changing_conditions")
    jump = estimate(athlete.get(f"{BASE}/state").json(), "Vertical jump")
    assert jump["observed"] == 28.0
    assert "July 8 result of 28 in is left out" in jump["summary"] and "Only 5 hours of sleep" in jump["summary"]
    assert jump["estimate"] > 31   # the estimate rests on fair tests only


def test_a_test_from_today_is_not_said_to_have_widened_with_time(athlete):
    scenario(athlete, "retest_fair")
    jump = estimate(athlete.get(f"{BASE}/state").json(), "Vertical jump")
    assert "The last fair test was today." in jump["summary"]
    assert "widened" not in jump["summary"] + jump["method"]
    sprint = estimate(athlete.get(f"{BASE}/state").json(), "10-yard sprint")
    assert "give or take" in sprint["summary"]


def test_usual_ranges_are_shown_to_the_precision_of_the_reading(athlete):
    scenario(athlete, "normal_readiness")
    sleep = estimate(athlete.get(f"{BASE}/state").json(), "Sleep")
    assert (sleep["usual"]["low"], sleep["usual"]["high"]) == (6.5, 9.5)
    assert "6.5 to 9.5 h" in sleep["usual"]["statement"]
    assert "inside your usual range" in sleep["summary"]


def test_a_trend_is_above_usual_only_outside_the_usual_range(athlete):
    # Fatigue 2/10 today, recent level 3.6 inside a usual 2 to 4: it was labelled "rising".
    scenario(athlete, "retest_fair")
    fatigue = estimate(athlete.get(f"{BASE}/state").json(), "Fatigue")
    low, high = fatigue["usual"]["low"], fatigue["usual"]["high"]
    assert low <= fatigue["trend"] <= high and fatigue["direction"] == "near_usual"


def test_a_shift_says_how_large_it_is(athlete):
    fatigue = estimate(athlete.get(f"{BASE}/state").json(), "Fatigue")
    statement = fatigue["change_point"]["statement"]
    assert re.search(r"since June \d+: [\d.]+/10 on average over \d+ readings, against [\d.]+/10 earlier", statement)


def test_a_block_still_running_is_judged_so_far_and_no_change_has_no_chance_figure(athlete):
    scenario(athlete, "normal_readiness")
    block = athlete.get(f"{BASE}/home").json()["block"]
    assert block["status"] == "active"
    assert "so far in this block" in block["response"]["statement"]
    assert block["response"]["change"] == 0 and block["response"]["probability_real"] is None


def test_advice_does_not_say_the_athlete_chose_something_they_did_not(athlete):
    scenario(athlete, "retest_fair")
    advice = athlete.get(f"{BASE}/home").json()["block"]["advice"]
    assert advice["decision"] == "progress"
    assert not any("You chose" in a for a in advice["adjustments"])


def test_a_gap_inside_the_test_error_says_so(athlete):
    scenario(athlete, "retest_fair")
    gap = next(g for g in athlete.get(f"{BASE}/development").json()["gaps"] if g["metric"] == "vertical_jump_in")
    assert gap["size"] <= 1 and any("could show it either way" in e for e in gap["evidence"])
    assert any("has ended: decide what comes after it first" in b for b in gap["blockers"])


def test_a_moved_action_says_from_when_to_when(athlete):
    scenario(athlete, "normal_readiness")
    moved = [c for c in athlete.get(f"{BASE}/plans/latest").json()["changes"] if c["kind"] == "moved"]
    assert moved and all(re.match(r"Moved from \d+:\d\d [ap]m to \d+:\d\d [ap]m", c["because"][0]) for c in moved)


def test_no_training_budget_is_not_reported_as_0_of_0(athlete):
    scenario(athlete, "changing_conditions")
    scenario(athlete, "schedule_change")
    plan = athlete.get(f"{BASE}/plans/latest").json()
    text = str(plan["changes"]) + str(plan["decisions"])
    assert "0 of 0" not in text and "no training load is allowed today" in text


def test_time_to_the_next_game_is_in_days_once_it_is_more_than_a_day_away(athlete):
    statement = athlete.get(f"{BASE}/state").json()["competition"]["statement"]
    assert statement.startswith("Next game in 6 days") and "hours" not in statement


def test_disagreeing_sources_are_quoted_with_their_unit(athlete):
    scenario(athlete, "sensors_disagree")
    signal = next(s for s in athlete.get(f"{BASE}/plans/latest").json()["assessment"]["signals"] if s["id"].startswith("conflict_"))
    assert "asymmetry 17%" in signal["evidence"]


def test_the_plan_summary_says_when_pain_takes_every_activity_off(athlete):
    scenario(athlete, "normal_readiness")
    plan = athlete.get(f"{BASE}/plans/latest").json()
    action = next(a for a in plan["actions"] if a["activity"] == "physical" and a["prescription"])
    assert athlete.post(f"{BASE}/sessions/discomfort", json={"action_id": action["id"], "plan_version": plan["version"]}).status_code == 200
    summary = athlete.get(f"{BASE}/plans/latest").json()["summary"]
    assert "Pain was reported, so every physical activity is off today" in summary


def test_a_disagreement_quotes_each_reading_with_its_value(athlete):
    scenario(athlete, "sensors_disagree")
    conflict = athlete.get(f"{BASE}/state").json()["conflicts"][0]
    assert "Left/right loading asymmetry 17% (pressure wearable" in conflict["outcome"]
    assert "6%" in conflict["outcome"] and "normal." in conflict["outcome"]
    assert {r["unit"] for r in conflict["readings"] if r["metric"].endswith("asymmetry_pct")} == {"%"}


def test_the_usual_range_note_does_not_repeat_the_reading(athlete):
    scenario(athlete, "normal_readiness")
    sleep = estimate(athlete.get(f"{BASE}/state").json(), "Sleep")
    assert sleep["usual"]["detail"] == "Today's reading is within your usual range."
