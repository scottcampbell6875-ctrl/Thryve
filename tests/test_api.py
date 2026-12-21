import pytest
from conftest import ALL, ATHLETE, fake_ai, build
from fastapi.testclient import TestClient

from app.main import create_app
from app.narrator import GuardError, Narrator, Wording, check, plan_brief, render

BASE = f"/api/athletes/{ATHLETE}"


@pytest.fixture
def client():
    with TestClient(create_app(narrator=Narrator())) as c:
        c.post("/api/session", json={"person_id": "person-athlete"})
        yield c


def test_full_demo_flow(client):
    scenarios = [s["id"] for s in client.get("/api/demo/scenarios").json()]
    assert scenarios == ["normal_readiness", "changing_conditions", "schedule_change", "retest_fair", "sensors_disagree"]
    bands = [client.post(f"/api/demo/scenarios/{s}").json()["plan"]["assessment"]["band"] for s in scenarios]
    assert bands == ["ready", "protect", "protect", "ready", "modified"]
    latest = client.get(f"{BASE}/plans/latest").json()
    assert client.get(f"{BASE}/plans/{latest['version']}").json() == latest
    assert client.get(f"{BASE}/plans/{latest['version']}/narrative").json()["source"] == "template"
    assert client.get(f"{BASE}/profile").json()["readings"]["fatigue"]["source"] == "daily_checkin"
    assert client.get("/").status_code == 200


def test_ingest_unscripted_values(client):
    client.post("/api/demo/scenarios/normal_readiness")
    clock = client.get(f"{BASE}/profile").json()["as_of"]
    event = {"event_id": "live-1", "source": "daily_checkin", "observed_at": clock, "payload": {"fatigue_1_to_10": 7}}
    body = client.post(f"{BASE}/observations", json={"events": [event]}).json()
    assert body["plan_changed"] and body["plan"]["assessment"]["band"] == "modified"


def test_errors(client):
    assert client.get("/api/athletes/nobody/profile").status_code == 404
    assert client.get(f"{BASE}/plans/999").status_code == 404
    assert client.patch(f"{BASE}/coaches/nobody", json={"enabled": True}).status_code == 404
    assert client.post("/api/demo/scenarios/nope").status_code == 404
    naive = {"event_id": "a", "source": "daily_checkin", "observed_at": "2027-07-03T10:00:00", "payload": {}}
    assert client.post(f"{BASE}/observations", json={"events": [naive]}).status_code == 422


def test_coach_toggle_and_reset(client):
    client.post("/api/demo/scenarios/changing_conditions")
    on = client.patch(f"{BASE}/coaches/mental", json={"enabled": True}).json()["plan"]
    assert "Mental Performance Coach" in on["coaches"]
    client.post("/api/demo/reset")
    assert not next(c for c in client.get(f"{BASE}/coaches").json() if c["id"] == "mental")["enabled"]


# ---- Explainer ---------------------------------------------------------------------

@pytest.fixture
def plan():
    demo = build()
    demo.engine.set_coach(ATHLETE, "mental", True, "t")
    return demo.apply("changing_conditions").plan


def narrate(plan, result):
    reply = result if isinstance(result, Exception) else result.model_dump()
    return Narrator(fake_ai(plan_wording=reply)).narrate(plan, ALL)


def wording(plan, **changed):
    """What the model returns: a reason for each action. `changed` replaces the first one's fields."""
    reasons = [{"action_id": a.id, "why": a.why_this} for a in plan.actions]
    reasons[0].update(changed)
    return Wording(reasons=reasons)


def test_the_coachs_own_reasons_pass_the_guard(plan):
    check(wording(plan), plan)


def test_the_model_can_only_change_the_reason(plan):
    """Every instruction is copied from the plan, so there is no place for the model to change one."""
    result = narrate(plan, wording(plan, why="This one matters most today."))
    mine, ours = result.narrative, render(plan)
    assert result.source == "claude" and mine != ours
    for m in mine.messages + ours.messages:
        for s in m.steps:
            s.why = ""
    assert mine == ours and set(Wording.model_json_schema()["$defs"]["Reason"]["properties"]) == {"action_id", "why"}


@pytest.mark.parametrize("why", [
    "You are cleared for tomorrow.", "Do 45 minutes of work.", "Add some scrimmaging tonight.", "This diagnosis is clear."])
def test_unsafe_wording_falls_back(plan, why):
    bad = wording(plan, why=why)
    with pytest.raises(GuardError):
        check(bad, plan)
    result = narrate(plan, bad)
    assert result.source == "template" and "safety check" in result.note


def test_made_up_missing_or_repeated_actions_fall_back(plan):
    good = wording(plan)
    for bad in (wording(plan, action_id="made.up.1"), Wording(reasons=good.reasons[1:]), Wording(reasons=[*good.reasons, good.reasons[0]])):
        with pytest.raises(GuardError):
            check(bad, plan)


def test_model_outage_falls_back(plan):
    assert narrate(plan, TimeoutError()).source == "template"


def test_brief_sent_to_the_model_is_minimal(plan):
    text = str(plan_brief(plan))
    assert "Demo Athlete" not in text and ATHLETE not in text and "recruiter" not in text
