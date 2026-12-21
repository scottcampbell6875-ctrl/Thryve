"""Signed integrations, rate limits, the audit chain, headers and the AI cost cap."""
import json
from datetime import timedelta

import pytest
from conftest import ATHLETE, FakeModel
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, settings

from app import ai as ai_module
from app.ai import AI, Task
from app.guard import Limiter
from app.main import create_app
from app.models import SourceEvent
from app.narrator import Narrator
from app.services import build_services

FAST = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


def signed_in(app, who):
    client = TestClient(app)
    assert client.post("/api/session", json={"person_id": f"person-{who}"}).status_code == 200
    return client


def send(s, source, payload, minutes=0, device=None, event_id=None):
    _, clock = s.store.athlete(ATHLETE)
    event = SourceEvent(event_id=event_id or f"t:{source}:{clock.isoformat()}:{minutes}:{json.dumps(payload, sort_keys=True)}",
                        source=source, observed_at=clock - timedelta(minutes=minutes), payload=payload, device=device or {})
    return s.engine.ingest(ATHLETE, [event])


# ---- Security ---------------------------------------------------------------------------------------------------

DEVICES = {"pressure_wearable": "sim-insole-01", "camera_biomechanics": "sim-camera-01"}


def signed(app, source, body, at=None, kid=None, **override):
    body = {"device_id": DEVICES.get(source, "unknown"), **body}
    raw = json.dumps(body).encode()
    stamp, signature = app.state.services.integrations.sign(source, raw, at, kid)
    headers = {"x-thryve-source": source, "x-thryve-timestamp": stamp, "x-thryve-signature": signature,
               "content-type": "application/json", **override}
    return TestClient(app).post("/api/integrations/events", content=raw, headers=headers)


def wearable(event_id="t:insole", **device):
    return {"athlete_id": ATHLETE, "events": [{"event_id": event_id, "source": "pressure_wearable",
                                               "observed_at": "2027-07-01T09:00:00-04:00", "device": device,
                                               "payload": {"left_right_asymmetry_pct": 5, "signal_quality": 0.95, "calibrated": True}}]}


def test_only_a_signed_integration_can_send_device_readings(app):
    good = signed(app, "pressure_wearable", wearable(verified_by="me"))
    assert good.status_code == 200 and good.json()["events"][0]["status"] == "accepted"
    stored = [o for o in app.state.services.store.observations(ATHLETE) if o.event_id == "t:insole"]
    assert stored and "verified_by" not in stored[0].device and stored[0].device["integration"] == "pressure_wearable"
    assert stored[0].device["device_id"] == "sim-insole-01"
    assert signed(app, "pressure_wearable", wearable("t:2"), **{"x-thryve-signature": "0" * 64}).status_code == 401
    assert signed(app, "pressure_wearable", wearable("t:3"), at=1000).status_code == 401  # validly signed, long ago
    assert signed(app, "camera_biomechanics", wearable("t:4")).status_code == 403  # signed, but for another source
    assert signed(app, "pressure_wearable", wearable("t:5"), **{"x-thryve-source": "daily_checkin"}).status_code == 401
    raw = json.dumps(wearable("t:6")).encode()
    assert TestClient(app).post("/api/integrations/events", content=raw).status_code == 401


def test_a_signed_integration_writes_only_for_athletes_its_device_is_registered_to(app):
    s = app.state.services
    assert signed(app, "pressure_wearable", {**wearable("t:a"), "device_id": "someone-elses-insole"}).status_code == 403
    assert signed(app, "pressure_wearable", {**wearable("t:b"), "athlete_id": "athlete-999"}).status_code == 403
    athlete = signed_in(app, "athlete")
    # Released: its readings are refused from now on, and the release is in the record and the audit log
    assert athlete.delete(f"/api/athletes/{ATHLETE}/devices/pressure_wearable/sim-insole-01").status_code == 200
    assert signed(app, "pressure_wearable", wearable("t:c")).status_code == 403
    assert athlete.post(f"/api/athletes/{ATHLETE}/devices", json={"source": "pressure_wearable", "device_id": "sim-insole-01"}).status_code == 200
    assert signed(app, "pressure_wearable", wearable("t:d")).status_code == 200
    listed = athlete.get(f"/api/athletes/{ATHLETE}/devices").json()
    assert {"source": "pressure_wearable", "device_id": "sim-insole-01"} in [{k: d[k] for k in ("source", "device_id")} for d in listed]
    assert any(e["actor"] == "integration:pressure_wearable:sim-insole-01" for e in
               (x.model_dump() for _, x in s.store.audit(ATHLETE)))
    # One athlete per device: a second athlete cannot take it while it is registered
    s.engine.register(s.store.athlete(ATHLETE)[0].model_copy(update={"id": "athlete-002"}), s.store.athlete(ATHLETE)[1])
    from app.devices import DeviceTaken, link
    with pytest.raises(DeviceTaken):
        link(s.store, "athlete-002", "pressure_wearable", "sim-insole-01", s.store.athlete(ATHLETE)[1], "x")


def test_integration_keys_rotate_and_revoke(app, monkeypatch):
    monkeypatch.setenv("THRYVE_INTEGRATION_KEY_PRESSURE_WEARABLE", "old:aaaa,new:bbbb")
    app = create_app(narrator=Narrator())
    assert signed(app, "pressure_wearable", wearable("t:r1"), kid="old", **{"x-thryve-key-id": "old"}).status_code == 200
    assert signed(app, "pressure_wearable", wearable("t:r2"), kid="new", **{"x-thryve-key-id": "new"}).status_code == 200
    assert signed(app, "pressure_wearable", wearable("t:r3"), kid="new").status_code == 401  # two keys: the id is needed
    assert app.state.services.integrations.revoke("pressure_wearable", "old")
    assert signed(app, "pressure_wearable", wearable("t:r4"), kid="new", **{"x-thryve-key-id": "old"}).status_code == 401


def test_an_integration_cannot_write_while_coaching_is_off(app):
    athlete = signed_in(app, "athlete")
    athlete.put(f"/api/athletes/{ATHLETE}/consents", json={"purpose": "coaching", "granted": False})
    assert signed(app, "pressure_wearable", wearable("t:off")).status_code == 403


def test_rate_limits_answer_429_with_retry_after(monkeypatch):
    monkeypatch.setenv("THRYVE_RATE_LIMIT", "on")
    app = create_app(narrator=Narrator())
    client = TestClient(app)
    replies = [client.post("/api/session", json={"person_id": "person-athlete"}).status_code for _ in range(12)]
    assert replies[:10] == [200] * 10 and replies[-1] == 429
    assert int(client.post("/api/session", json={"person_id": "person-athlete"}).headers["retry-after"]) >= 1
    limiter, now = Limiter({"any": (60, 2)}, clock=lambda: now[0]), [0.0]
    assert [limiter.wait("any", "x") for _ in range(3)][:2] == [0.0, 0.0] and limiter.wait("any", "y") == 0.0
    now[0] += 1.0
    assert limiter.wait("any", "x") == 0.0


def test_the_audit_chain_shows_a_change_made_around_the_app(app):
    s = app.state.services
    athlete = signed_in(app, "athlete")
    athlete.get(f"/api/athletes/{ATHLETE}/plans/latest")
    reviewer = signed_in(app, "reviewer")
    assert reviewer.get("/api/review/audit/verify").json()["intact"]
    db = s.store._db
    db.execute("DROP TRIGGER audit_no_update")  # someone with the file, not the app
    db.execute("UPDATE audit SET body = json_set(body, '$.allowed', json('false')) WHERE seq = (SELECT MIN(seq) FROM audit)")
    result = reviewer.get("/api/review/audit/verify").json()
    assert not result["intact"] and len(result["broken"]) == 1


def test_security_headers_are_set(app):
    reply = TestClient(app).get("/api/health")
    for name in ("content-security-policy", "permissions-policy", "cross-origin-opener-policy", "x-content-type-options"):
        assert name in reply.headers
    assert "strict-transport-security" not in reply.headers  # only over https


def test_reviewer_sees_event_health_and_ai_report_without_content(app):
    reviewer = signed_in(app, "reviewer")
    health = reviewer.get("/api/review/events").json()
    assert "notifications" in health["handlers"] and health["dead"] == 0
    report = reviewer.get("/api/review/ai/report").json()
    assert report["limits"]["usd_per_day"] > 0 and report["guard_cases"] > 0 and not report["guard_failures"]
    assert all(t["prompt"] for t in report["tasks"] if t["version"])
    assert signed_in(app, "athlete").get("/api/review/events").status_code == 403


# ---- AI gateway ----------------------------------------------------------------------------------------------------

def test_the_cost_cap_is_reserved_before_sending(monkeypatch):
    from pydantic import BaseModel

    class Out(BaseModel):
        text: str

    monkeypatch.setattr(ai_module, "DAILY_COST", 0.0001)
    task = Task("probe", 1, "Say hi.", Out, max_tokens=4000)
    model = FakeModel(probe={"text": "hi"})
    gateway = AI(model)
    assert gateway.run(task, {"x": 1}).outcome == "not_sent" and model.seen == []
    monkeypatch.setattr(ai_module, "DAILY_COST", 5.0)
    assert gateway.run(task, {"x": 1}).outcome == "used"
    assert len(task.fingerprint) == 12 and task.fingerprint != Task("probe", 1, "Say hello.", Out).fingerprint
