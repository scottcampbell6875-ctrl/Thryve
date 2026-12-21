# Creating a profile by hand, next to the demo profile.
from fastapi.testclient import TestClient

import pytest

from app.main import create_app
from app.narrator import Narrator


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


ADULT = {"first_name": "Jordan", "last_name": "Reyes", "birth_date": "2008-02-10", "sport": "Basketball", "position": "Shooting guard",
         "level": "College", "experience_years": 9, "height_in": 76, "weight_lb": 190, "timezone": "America/New_York", "agree_coaching": True}
MINOR = {**ADULT, "first_name": "Sam", "birth_date": "2012-05-01", "level": "High school JV", "guardian_name": "Alex Reyes"}


def test_an_adult_profile_signs_in_and_gets_a_first_plan(app):
    client = TestClient(app)
    made = client.post("/api/profiles", json=ADULT)
    assert made.status_code == 201
    body = made.json()
    athlete_id = body["athlete"]["athletes"][0]
    assert athlete_id != "athlete-001" and body["guardian"] is None and not body["waiting_for_guardian"]
    base = f"/api/athletes/{athlete_id}"
    status = client.get(f"{base}/onboarding").json()  # the cookie from creation signs them in
    assert not status["completed"]
    profile = status["profile"]
    assert (profile["name"], profile["age"], profile["created_via"], profile["level"], profile["experience_years"]) == ("Jordan Reyes", 19, "manual", "College", 9)
    assert client.get(f"{base}/plans/latest").status_code == 200
    # their own athlete only: the demo athlete stays out of reach
    assert client.get("/api/athletes/athlete-001/plans/latest").status_code == 404
    people = {p["id"]: p for p in client.get("/api/people").json()}
    assert people[body["athlete"]["id"]]["demo"] is False and people["person-athlete"]["demo"] is True


def test_a_minor_waits_for_the_guardian_before_coaching_starts(app):
    client = TestClient(app)
    body = client.post("/api/profiles", json=MINOR).json()
    athlete_id, guardian = body["athlete"]["athletes"][0], body["guardian"]
    assert body["waiting_for_guardian"] and guardian["name"] == "Alex Reyes" and guardian["athletes"] == [athlete_id]
    base = f"/api/athletes/{athlete_id}"
    assert client.get(f"{base}/plans/latest").status_code == 403  # consent is waiting for the guardian
    parent = TestClient(app)
    assert parent.post("/api/session", json={"person_id": guardian["id"]}).status_code == 200
    for purpose in ("coaching", "development"):
        assert parent.put(f"{base}/consents", json={"purpose": purpose, "granted": True}).status_code == 200
    assert client.get(f"{base}/plans/latest").status_code == 200


@pytest.mark.parametrize("change, words", [
    ({"agree_coaching": False}, "agreement"),
    ({"guardian_name": None, "birth_date": "2012-05-01"}, "guardian"),
    ({"birth_date": "2020-01-01"}, "aged"),
    ({"sport": "Football"}, ""),
    ({"first_name": "<script>"}, ""),
    ({"timezone": "Mars/Base"}, ""),
])
def test_a_profile_is_refused_with_a_reason(app, change, words):
    reply = TestClient(app).post("/api/profiles", json={**ADULT, **change})
    assert reply.status_code == 422 and words in reply.text


def test_creating_a_profile_does_not_touch_the_demo_athlete(app):
    demo = TestClient(app)
    demo.post("/api/session", json={"person_id": "person-athlete"})
    before = demo.get("/api/athletes/athlete-001/plans/latest").json()["version"]
    TestClient(app).post("/api/profiles", json=ADULT)
    assert demo.get("/api/athletes/athlete-001/plans/latest").json()["version"] == before
