"""Deny by default, consent, redaction, export and erasure."""
import json
import sqlite3

import pytest
from conftest import ATHLETE
from fastapi.testclient import TestClient

from app.access import Forbidden
from app.main import create_app
from app.models import Athlete, Person
from app.narrator import Narrator

BASE = f"/api/athletes/{ATHLETE}"
OTHER = "athlete-002"

BODIES = {
    ("POST", "/observations"): {"events": [{"event_id": "a", "source": "daily_checkin", "observed_at": "2027-07-03T08:00:00-04:00",
                                            "payload": {"fatigue_1_to_10": 3}}]},
    ("PATCH", "/coaches/{coach_id}"): {"enabled": True},
    ("POST", "/checkin/draft"): {"text": "slept 8 hours"},
    ("POST", "/feedback"): {"action_id": "checkin", "kind": "snooze"},
    ("POST", "/tasks"): {"action_id": "x", "status": "done"},
    ("PUT", "/focus"): {"goals": ["Vertical jump"]},
    ("PUT", "/goals"): {"id": "g", "level": "season", "title": "T"},
    ("POST", "/debrief"): {"game": "2027-07-03T08:00:00-04:00", "effort": 5, "fatigue": 5, "pain": False,
                           "went_well": "defense", "work_on": "defense"},
    ("PUT", "/season"): {"mode": "auto"},
    ("POST", "/blocks"): {"spec_id": "lateral_1"},
    ("POST", "/devices"): {"source": "pressure_wearable", "device_id": "sim-insole-02"},
    ("PUT", "/profile"): {"experience_years": 6},
    ("POST", "/sessions/start"): {"action_id": "x", "plan_version": 1},
    ("POST", "/sessions/step"): {"action_id": "x", "plan_version": 1, "step": "x", "choice": "done"},
    ("POST", "/sessions/finish"): {"action_id": "x", "plan_version": 1, "rpe": 5, "feeling": "right"},
    ("POST", "/sessions/discomfort"): {"action_id": "x", "plan_version": 1},
    ("POST", "/blocks/decision"): {"block_id": "x", "decision": "retire"},
    ("POST", "/disputes"): {"event_id": "x", "metric": "y"},
    ("POST", "/achievements"): {"id": "x", "visibility": "family"},
    ("POST", "/copilot"): {"question": "plan"},
    ("PUT", "/consents"): {"purpose": "ai_wording", "granted": False},
}


@pytest.fixture
def app():
    app = create_app(narrator=Narrator())
    s = app.state.services
    athlete, clock = s.store.athlete(ATHLETE)
    s.engine.register(Athlete(**{**athlete.model_dump(), "id": OTHER, "display_name": "Someone Else"}), clock)
    s.engine.reevaluate(OTHER)
    s.store.save_person(Person(id="person-other", name="Someone Else", role="athlete", athletes=[OTHER]))
    return app


def as_(app, who=None):
    client = TestClient(app)
    if who:
        assert client.post("/api/session", json={"person_id": f"person-{who}"}).status_code == 200
    return client


def athlete_routes(app):
    """Every documented route about one athlete, so a new route cannot be forgotten here."""
    found = [(method.upper(), path) for path, ops in app.openapi()["paths"].items() if "{athlete_id}" in path for method in ops]
    assert len(found) >= 20
    return found


def short(path):
    return path.split("{athlete_id}")[1]


def call(client, method, path):
    url = path.replace("{athlete_id}", ATHLETE).replace("{version}", "1").replace("{coach_id}", "mental")
    return client.request(method, url, json=BODIES.get((method, short(path))))


def test_every_athlete_route_needs_a_session_and_a_link(app):
    nobody, other, reviewer = as_(app), as_(app, "other"), as_(app, "reviewer")
    for method, path in athlete_routes(app):
        assert call(nobody, method, path).status_code == 401, (method, path)
        assert call(other, method, path).status_code == 404, (method, path)
        assert call(reviewer, method, path).status_code == 404, (method, path)


def test_guardian_can_do_only_what_is_listed(app):
    guardian = as_(app, "guardian")
    allowed = {("GET", p) for p in ("/profile", "/plans/latest", "/plans/{version}", "/plans/{version}/narrative", "/coaches", "/brief", "/brief/summary",
                                    "/development", "/passport", "/family", "/notifications", "/devices",
                                    "/onboarding", "/sources")}
    allowed |= {("PUT", "/consents"), ("POST", "/erasure"), ("DELETE", "/erasure")}
    for method, path in athlete_routes(app):
        reply = call(guardian, method, path).status_code
        assert (reply < 300) if (method, short(path)) in allowed else (reply == 403), (method, path, reply)


def test_athlete_can_reach_every_route(app):
    athlete = as_(app, "athlete")
    for method, path in athlete_routes(app):
        assert call(athlete, method, path).status_code not in (401, 403, 422, 500), (method, path)


def test_tokens_cannot_be_forged_or_outlive_their_limit(app):
    sessions = app.state.services.sessions
    good = sessions.issue("person-athlete")
    assert sessions.read(good) == "person-athlete"
    body, signature = good.split(".")
    for bad in ("", "x", body, f"{body}.", f"{body}.{'0' * 64}", f"{body}x.{signature}", sessions.issue("person-athlete", now=1)):
        assert sessions.read(bad) is None
        assert TestClient(app).get(f"{BASE}/profile", headers={"Authorization": f"Bearer {bad}"}).status_code == 401


def test_unknown_action_is_denied(app):
    s = app.state.services
    with pytest.raises(Forbidden):
        s.access.authorize(s.store.person("person-athlete"), "made.up", ATHLETE)


@pytest.mark.parametrize("who", ["athlete", "guardian"])
def test_withdrawn_consent_stops_access_at_once(app, who):
    athlete = as_(app, "athlete")
    as_(app, who).put(f"{BASE}/consents", json={"purpose": "coaching", "granted": False})
    reply = athlete.get(f"{BASE}/plans/latest")
    assert reply.status_code == 403 and who in reply.json()["detail"]
    assert athlete.post("/api/demo/scenarios/normal_readiness").status_code == 403
    family = athlete.get(f"{BASE}/family").json()
    assert family["reviews"] == [] and family["consents"]


def test_rewinding_the_demo_clock_does_not_restore_consent(app):
    athlete = as_(app, "athlete")
    athlete.post("/api/demo/scenarios/retest_fair")
    athlete.put(f"{BASE}/consents", json={"purpose": "development", "granted": False})
    athlete.post("/api/demo/scenarios/normal_readiness")
    assert athlete.get(f"{BASE}/development").status_code == 403
    home = athlete.get(f"{BASE}/home").json()
    assert home["block"] is None and home["journeys"] == [] and home["achievements"] == []
    assert all(g["evidence"] in ("Not linked to a test", "Development history is off") for g in home["goals"])
    assert not any(a["id"].startswith(("retest", "start", "review")) for a in home["next"]["actions"])


def test_guardian_sharing_is_the_athletes_choice(app):
    guardian = as_(app, "guardian")
    assert guardian.put(f"{BASE}/consents", json={"purpose": "guardian_sharing", "granted": True}).status_code == 403
    as_(app, "athlete").put(f"{BASE}/consents", json={"purpose": "guardian_sharing", "granted": False})
    assert guardian.get(f"{BASE}/plans/latest").status_code == 403
    assert guardian.get(f"{BASE}/family").status_code == 200


def test_private_signals_never_reach_the_guardian(app):
    athlete, guardian = as_(app, "athlete"), as_(app, "guardian")

    def assert_private():
        version = guardian.get(f"{BASE}/plans/latest").json()["version"]
        for path in ("profile", "plans/latest", f"plans/{version}/narrative", "development", "passport", "family"):
            reply = guardian.get(f"{BASE}/{path}")
            assert reply.status_code == 200
            for word in ("recruit", "stress", "composure", "breathing"):
                assert word not in reply.text.lower(), (path, word)
        assert "pressure" not in guardian.get(f"{BASE}/plans/latest").json()["assessment"]["blocked_tags"]  # would hint at the signal

    guardian.post("/api/demo/scenarios/changing_conditions")
    assert_private()  # the mental coach is off, so the signal is listed as not covered
    athlete.patch(f"{BASE}/coaches/mental", json={"enabled": True})
    assert "breathing" in athlete.get(f"{BASE}/plans/latest").text.lower()
    assert_private()
    assert guardian.post("/api/demo/scenarios/schedule_change").json()["plan"] is None
    assert_private()
    guardian.post("/api/demo/scenarios/retest_fair")  # the stress signal clears, so its routine is removed
    assert_private()


def test_a_person_cannot_vouch_for_their_own_data(app):
    athlete = as_(app, "athlete")
    clock = athlete.get(f"{BASE}/profile").json()["as_of"]
    event = {"event_id": "claim", "source": "performance_test", "observed_at": clock, "payload": {"test": "vertical_jump", "inches": 40},
             "device": {"protocol": "vertical-jump-v1", "verified_by": "Test administrator"}}
    athlete.post(f"{BASE}/observations", json={"events": [event]})
    fact = next(f for f in athlete.get(f"{BASE}/passport").json()["facts"] if f["metric"] == "vertical_jump_in")
    assert (fact["value"], fact["verification"]) == (40, "self_entered")
    assert not athlete.get(f"{BASE}/development").json()["tests"][-1]["comparable"]


def test_access_is_logged_without_revealing_questions_or_names(app):
    athlete, other, reviewer = as_(app, "athlete"), as_(app, "other"), as_(app, "reviewer")
    athlete.get(f"{BASE}/development")
    other.get(f"{BASE}/profile")
    athlete.post(f"{BASE}/copilot", json={"question": "I want to hurt myself"})
    log = athlete.get(f"{BASE}/family").json()["access_log"]
    assert {"development.read", "copilot.use"} <= {e["action"] for e in log}
    assert not any(word in json.dumps(log) for word in ("hurt", "crisis", "person-other"))
    audit = reviewer.get("/api/review/audit").text
    assert "person-" not in audit and ATHLETE not in audit and '"allowed":false' in audit
    assert athlete.get("/api/review/audit").status_code == 403


def test_export_is_complete(app):
    athlete = as_(app, "athlete")
    athlete.post("/api/demo/scenarios/changing_conditions")
    data = athlete.get(f"{BASE}/export").json()
    store = app.state.services.store
    for table in ("events", "observations", "plans", "records", "rejected_events", "audit"):
        assert len(data[table]) == store._all(f"SELECT COUNT(*) FROM {table} WHERE athlete_id=?", ATHLETE)[0][0], table
    assert "Someone Else" not in json.dumps(data)


def test_erasure_needs_both_people_and_touches_one_athlete(app):
    athlete, guardian, s = as_(app, "athlete"), as_(app, "guardian"), app.state.services
    others = s.store.raw_rows(OTHER)
    assert not athlete.post(f"{BASE}/erasure").json()["erased"]
    assert not athlete.post(f"{BASE}/erasure").json()["erased"]  # asking twice is not a second person
    guardian.delete(f"{BASE}/erasure")
    assert not guardian.post(f"{BASE}/erasure").json()["erased"]  # cancelled, so it starts again
    receipt = athlete.post(f"{BASE}/erasure").json()
    assert receipt["erased"]
    dump = "\n".join(s.store._db.iterdump())
    assert not any(text in dump for text in (ATHLETE, "Demo Athlete", "Demo Guardian"))
    assert receipt["receipt"] in dump
    assert s.store.raw_rows(OTHER) == others
    assert athlete.get(f"{BASE}/profile").status_code == 401
    assert as_(app).post("/api/demo/reset").status_code == 204
    assert as_(app, "athlete").get(f"{BASE}/profile").status_code == 200


def test_history_stays_append_only(app):
    store = app.state.services.store
    store.add_audit(ATHLETE, "a", "athlete", "x", True)
    for table in ("events", "observations", "plans", "records", "audit"):
        for sql in (f"UPDATE {table} SET body='x'", f"DELETE FROM {table}"):
            with pytest.raises(sqlite3.IntegrityError):
                store._db.execute(sql)


def test_other_hosts_and_unsafe_embedding_are_refused(app):
    client = TestClient(app)
    assert client.get("/api/campus", headers={"Host": "evil.example"}).status_code == 400
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]
