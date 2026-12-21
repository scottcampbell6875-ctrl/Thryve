# Onboarding, the profile, the data sources view and guided sessions.
from fastapi.testclient import TestClient

import pytest

from app.main import create_app
from app.narrator import Narrator

BASE = "/api/athletes/athlete-001"


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


def as_(app, who):
    client = TestClient(app)
    assert client.post("/api/session", json={"person_id": f"person-{who}"}).status_code == 200
    return client


def training(client):
    client.post("/api/demo/scenarios/normal_readiness")  # the day with a block session in it
    plan = client.get(f"{BASE}/plans/latest").json()
    return plan, next(a for a in plan["actions"] if a["activity"] == "physical" and a["prescription"])


def test_onboarding_starts_open_and_finishing_it_keeps_the_plan_safe(app):
    athlete = as_(app, "athlete")
    status = athlete.get(f"{BASE}/onboarding").json()
    assert not status["completed"] and len(status["steps"]) == 5
    before = athlete.get(f"{BASE}/plans/latest").json()
    assert athlete.post(f"{BASE}/onboarding/complete").json()["completed"]
    after = athlete.get(f"{BASE}/plans/latest").json()
    assert after["assessment"]["band"] == before["assessment"]["band"]


def test_profile_edits_show_in_the_passport_but_age_cannot_change(app):
    athlete = as_(app, "athlete")
    assert athlete.put(f"{BASE}/profile", json={"position": "Shooting guard", "experience_years": 6}).json()["position"] == "Shooting guard"
    facts = {f["label"]: f["value"] for f in athlete.get(f"{BASE}/passport").json()["facts"]}
    assert facts["Sport"].endswith("shooting guard")
    assert athlete.put(f"{BASE}/profile", json={"age": 18}).status_code == 422
    assert athlete.put(f"{BASE}/profile", json={"position": "Goalkeeper"}).status_code == 422
    assert as_(app, "guardian").put(f"{BASE}/profile", json={"position": "Center"}).status_code == 403


def test_sources_flag_the_readings_behind_todays_warnings(app):
    athlete = as_(app, "athlete")
    athlete.post("/api/demo/scenarios/changing_conditions")
    rows = {s["source"]: s for s in athlete.get(f"{BASE}/sources").json()}
    assert rows["camera_biomechanics"]["status"] == "warning"
    assert rows["pressure_wearable"]["status"] == "warning"
    assert rows["camera_biomechanics"]["provenance"] == "Camera service"
    assert all(s["simulated"] for s in rows.values())
    assert rows["schedule"]["status"] == "received"
    assert "mental_checkin" in rows
    # Demo rows: each source leads with its own reading, and only connected sensors raise a warning.
    lead = {k: (v["readings"][0]["metric"], v["readings"][0]["value"], v["status"]) for k, v in rows.items() if v["readings"]}
    assert lead["camera_biomechanics"] == ("first_step_accel_change_pct", -12, "warning")
    assert lead["pressure_wearable"] == ("loading_asymmetry_pct", 18, "warning")
    assert lead["daily_checkin"] == ("fatigue", 8, "received") and rows["daily_checkin"]["affects_plan"]
    assert lead["performance_test"] == ("vertical_jump_in", 28, "received")
    assert lead["schedule"][0] == "games"
    kinds = {k: v["kind"] for k, v in rows.items() if v["readings"]}
    assert kinds["pressure_wearable"] == "device_verified" and kinds["daily_checkin"] == "manually_reported"
    assert kinds["performance_test"] == "test_verified" and kinds["schedule"] == "imported" and kinds["thryve"] == "calculated"
    guardian = {s["source"] for s in as_(app, "guardian").get(f"{BASE}/sources").json()}
    assert "mental_checkin" not in guardian


def test_a_finished_session_records_real_effort_and_replans(app):
    athlete = as_(app, "athlete")
    plan, action = training(athlete)
    view = athlete.get(f"{BASE}/sessions/{action['id']}").json()
    assert view["status"] == "not_started" and all(s["how"] for s in view["steps"])
    assert all(s["easier"] for s in view["steps"])  # every block exercise has an approved easier version
    assert athlete.post(f"{BASE}/sessions/start", json={"action_id": action["id"], "plan_version": plan["version"]}).json()["status"] == "in_progress"
    first, second = view["steps"][0]["name"], view["steps"][1]["name"]
    body = {"action_id": action["id"], "plan_version": plan["version"], "steps": {first: "done", second: "easier"}, "rpe": 6, "feeling": "right"}
    result = athlete.post(f"{BASE}/sessions/finish", json=body)
    assert result.status_code == 200 and result.json()["after_version"] > plan["version"]
    load = athlete.get(f"{BASE}/state").json()["training"]["acute_7d"]
    assert load >= 6  # minutes x the effort reported, not the planned value
    assert athlete.get(f"{BASE}/plans/latest").json()["version"] > plan["version"]


def test_only_approved_changes_are_accepted(app):
    athlete = as_(app, "athlete")
    plan, action = training(athlete)
    base = {"action_id": action["id"], "plan_version": plan["version"], "rpe": 5, "feeling": "right"}
    assert athlete.post(f"{BASE}/sessions/finish", json={**base, "steps": {"Burpees": "done"}}).status_code == 409
    assert athlete.post(f"{BASE}/sessions/finish", json={**base, "steps": {action["prescription"][0]["name"]: "harder"}}).status_code == 422
    assert athlete.post(f"{BASE}/sessions/finish", json={**base, "plan_version": 1, "steps": {}}).status_code == 409


def test_discomfort_stops_training_straight_away(app):
    athlete = as_(app, "athlete")
    plan, action = training(athlete)
    assert athlete.post(f"{BASE}/sessions/discomfort", json={"action_id": action["id"], "plan_version": plan["version"]}).status_code == 200
    after = athlete.get(f"{BASE}/plans/latest").json()
    assert not [a for a in after["actions"] if a["activity"] == "physical" and a["load"] > 0 and "activation" not in a["tags"]]
    assert any("pain" in s["id"] for s in after["assessment"]["signals"])


def test_a_hard_session_counts_as_heavy_legs_in_the_next_plan(app):
    athlete = as_(app, "athlete")
    plan, action = training(athlete)
    body = {"action_id": action["id"], "plan_version": plan["version"], "steps": {}, "rpe": 9, "feeling": "hard"}
    assert athlete.post(f"{BASE}/sessions/finish", json=body).status_code == 409  # a session never started was not done
    athlete.post(f"{BASE}/sessions/start", json={"action_id": action["id"], "plan_version": plan["version"]})
    assert athlete.post(f"{BASE}/sessions/finish", json=body).status_code == 200
    after = athlete.get(f"{BASE}/plans/latest").json()
    assert after["version"] > plan["version"]
    assert athlete.get(f"{BASE}/profile").json()["readings"]["legs_feel"]["value"] == "heavy"


def test_steps_are_saved_as_they_are_marked_and_unmarked_steps_count_as_skipped(app):
    athlete = as_(app, "athlete")
    plan, action = training(athlete)
    ids = {"action_id": action["id"], "plan_version": plan["version"]}
    names = [s["name"] for s in athlete.get(f"{BASE}/sessions/{action['id']}").json()["steps"]]
    assert athlete.post(f"{BASE}/sessions/step", json={**ids, "step": names[0], "choice": "done"}).status_code == 409  # not started yet
    athlete.post(f"{BASE}/sessions/start", json=ids)
    athlete.post(f"{BASE}/sessions/step", json={**ids, "step": names[0], "choice": "done"})
    view = athlete.post(f"{BASE}/sessions/step", json={**ids, "step": names[1], "choice": "easier", "reason": "too_hard"}).json()
    assert view["progress"] == {names[0]: {"choice": "done", "reason": None}, names[1]: {"choice": "easier", "reason": "too_hard"}}
    assert athlete.get(f"{BASE}/sessions/{action['id']}").json()["progress"] == view["progress"]  # it survives closing the screen
    assert athlete.post(f"{BASE}/sessions/step", json={**ids, "step": names[0], "choice": "done", "reason": "no_time"}).status_code == 409
    assert athlete.post(f"{BASE}/sessions/step", json={**ids, "step": names[0], "choice": "skipped", "reason": "bored"}).status_code == 422
    result = athlete.post(f"{BASE}/sessions/finish", json={**ids, "rpe": 6, "feeling": "right"}).json()
    assert (result["completed"], result["eased"], result["skipped"]) == (1, 1, len(names) - 2)
    assert result["load"] < action["load"] or len(names) <= 2  # only the share that was done counts
    assert result["after_version"] > result["before_version"] and result["readiness_after"]
    # "too hard" is a difficulty report: the next plan sees heavy legs even though the athlete said "about right"
    assert athlete.get(f"{BASE}/profile").json()["readings"]["legs_feel"]["value"] == "heavy"
