# Regression tests: reserved event ids, session edge cases, profile limits, refusal shape, rate limits, time zones.
from fastapi.testclient import TestClient

import pytest

from app.engine import SYSTEM
from app.guard import Limiter, _kinds
from app.main import create_app
from app.narrator import Narrator

BASE = "/api/athletes/athlete-001"
ADULT = {"first_name": "Jordan", "last_name": "Reyes", "birth_date": "2000-02-10", "sport": "Basketball", "position": "Shooting guard",
         "level": "College", "experience_years": 9, "height_in": 76, "weight_lb": 190, "timezone": "America/New_York", "agree_coaching": True}


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


def as_(app, who):
    client = TestClient(app)
    assert client.post("/api/session", json={"person_id": f"person-{who}"}).status_code == 200
    return client


def session(client):
    client.post("/api/demo/scenarios/normal_readiness")
    plan = client.get(f"{BASE}/plans/latest").json()
    action = next(a for a in plan["actions"] if a["activity"] == "physical" and a["prescription"])
    return {"action_id": action["id"], "plan_version": plan["version"]}


def test_a_discomfort_report_cannot_be_taken_first_by_a_client(app):
    athlete = as_(app, "athlete")
    ids = session(athlete)
    # The id the app uses is reserved: a client sending it first is refused, so the real report still lands.
    sent = athlete.post(f"{BASE}/observations", json={"events": [{"event_id": f"{SYSTEM}discomfort:{ids['action_id']}:0", "source": "daily_checkin",
                                                                  "observed_at": athlete.get(f"{BASE}/profile").json()["as_of"], "payload": {"pain": "none"}}]})
    assert sent.status_code == 422 or sent.json()["events"][0]["status"] == "rejected"
    assert athlete.post(f"{BASE}/sessions/discomfort", json=ids).status_code == 200
    assert athlete.get(f"{BASE}/profile").json()["readings"]["pain_report"]["value"] == "reported"
    after = athlete.get(f"{BASE}/plans/latest").json()
    assert any("pain" in s["id"] for s in after["assessment"]["signals"])
    assert not [a for a in after["actions"] if a["activity"] == "physical" and a["load"] > 0 and "activation" not in a["tags"]]


def test_a_session_never_started_cannot_be_finished(app):
    athlete = as_(app, "athlete")
    ids = session(athlete)
    reply = athlete.post(f"{BASE}/sessions/finish", json={**ids, "rpe": 1, "feeling": "easy"})
    assert reply.status_code == 409 and reply.json()["code"] == "conflict"
    assert not [r for r in app.state.services.store.records("athlete-001", "task") if r.body.get("action_id") == ids["action_id"]]


def test_finishing_with_every_step_skipped_is_not_training_done(app):
    athlete = as_(app, "athlete")
    ids = session(athlete)
    athlete.post(f"{BASE}/sessions/start", json=ids)
    result = athlete.post(f"{BASE}/sessions/finish", json={**ids, "rpe": 2, "feeling": "easy"}).json()
    assert result["skipped"] >= 1 and result["completed"] == 0 and result["load"] == 0
    task = [r for r in app.state.services.store.records("athlete-001", "task") if r.body.get("action_id") == ids["action_id"]][-1]
    assert task.body["status"] == "skipped"


def test_a_profile_made_by_hand_cannot_drive_the_demo_athletes_scenarios(app):
    me = TestClient(app)
    assert me.post("/api/profiles", json=ADULT).status_code == 201
    before = len(app.state.services.store.observations("athlete-001"))
    for path, body in (("/api/demo/scenarios/normal_readiness", None), ("/api/demo/clock", {"hours": 6}), ("/api/demo/play", {"on": True})):
        assert me.post(path, json=body).status_code == 403
    assert len(app.state.services.store.observations("athlete-001")) == before


def test_a_name_of_only_spaces_or_symbols_is_refused(app):
    for name in ("   ", "×÷", "-"):
        assert TestClient(app).post("/api/profiles", json={**ADULT, "first_name": name}).status_code == 422
    made = TestClient(app).post("/api/profiles", json={**ADULT, "first_name": "  Ana  María "}).json()
    assert made["athlete"]["name"] == "Ana María Reyes"


def test_every_refusal_has_the_same_shape(app):
    athlete = as_(app, "athlete")
    missing = athlete.get(f"{BASE}/sessions/not-a-session")
    assert missing.status_code == 404 and missing.json()["code"] == "not_found"
    stale = athlete.post(f"{BASE}/tasks", json={"action_id": "x", "status": "done"}, headers={"If-Match": '"old"'})
    assert stale.status_code == 412 and stale.json()["code"] == "stale" and stale.json()["current_revision"]
    invalid = athlete.post("/api/profiles", json={**ADULT, "birth_date": "2024-01-01"})
    assert invalid.status_code == 422 and invalid.json()["code"] == "invalid" and "aged" in invalid.json()["detail"]
    fields = athlete.post("/api/profiles", json={**ADULT, "height_in": 10})
    assert fields.status_code == 422 and isinstance(fields.json()["detail"], list)
    assert TestClient(app).get(f"{BASE}/plans/latest").json() == {"detail": "Sign in first.", "code": "signed_out"}
    assert athlete.post(f"{BASE}/feedback", json={"action_id": "nothing", "kind": "snooze"}).json()["code"] == "not_found"


def test_a_new_token_on_every_request_does_not_buy_a_new_allowance():
    limiter = Limiter({"address": (60, 3), "any": (600, 100)}, clock=lambda: 0.0)
    waits = []
    for i in range(5):
        scope = {"method": "GET", "path": "/api/people", "client": ("10.0.0.9", 1), "headers": [(b"authorization", f"Bearer made-up-{i}".encode())]}
        waits.append(max(limiter.wait(kind, caller) for kind, caller in _kinds(scope)))
    assert waits[:3] == [0.0, 0.0, 0.0] and waits[-1] > 0


def test_the_season_counts_days_on_the_athletes_clock(app):
    dev = app.state.services.development
    from datetime import datetime, timedelta, timezone
    now = app.state.services.store.clock("athlete-001")
    # A game at 01:00 UTC tomorrow is 9 PM today in New York: "today", not "tomorrow".
    night = (now.astimezone(timezone.utc) + timedelta(days=1)).replace(hour=1, minute=0, second=0, microsecond=0)
    local = night.astimezone(now.tzinfo)
    days = (local.date() - now.date()).days
    dev._schedule = lambda *_: [night]
    season = dev.season("athlete-001")
    assert season.mode == "in_season"
    assert season.reason == f"The next game is {({0: 'today', 1: 'tomorrow'}).get(days, f'in {days} days')}"
