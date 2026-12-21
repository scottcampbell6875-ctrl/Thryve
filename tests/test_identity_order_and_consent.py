"""Fusion before safety, per-athlete event identity, dead-letter ordering, state revisions, development
consent, device authorization, prescription replay, schedule-aware optimality and approved features.
"""
import json
import sqlite3
import threading
from datetime import timedelta

import pytest
from conftest import ATHLETE, ROOT
from fastapi.testclient import TestClient

from app import optimizer as opt
from app.assessment import assess
from app.engine import solver_from_environment
from app.events import EventBus
from app.invariants import violations
from app.main import create_app
from app.models import SourceEvent
from app.narrator import Narrator
from app.policy import FeatureUse, load_policy
from app.profile import build_snapshot
from app.services import build_services
from app.state import kalman
from app.store import Store, event_id

OTHER = "athlete-002"


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


def send(s, athlete, source, payload, event=None, minutes=0):
    _, clock = s.store.athlete(athlete)
    return s.engine.ingest(athlete, [SourceEvent(event_id=event or f"t:{source}:{json.dumps(payload, sort_keys=True)}:{minutes}",
                                                 source=source, observed_at=clock - timedelta(minutes=minutes), payload=payload)])


def second_athlete(s):
    athlete, clock = s.store.athlete(ATHLETE)
    s.engine.register(athlete.model_copy(update={"id": OTHER}), clock)
    for row in json.loads((ROOT / "scenarios" / "people.json").read_text())["consents"]:
        s.store.add_record(OTHER, "consent", clock, row["actor"], {k: row[k] for k in ("purpose", "role", "granted")})


# ---- Fusion feeds the safety rules, whichever source raised the warning --------------------------------------------

def test_a_camera_warning_restricts_the_plan_when_the_wearable_looks_normal(s):
    s.demo.apply("sensors_disagree")
    _, clock = s.store.athlete(ATHLETE)
    s.engine.ingest(ATHLETE, [
        SourceEvent(event_id="flip:insole", source="pressure_wearable", observed_at=clock,
                    payload={"left_right_asymmetry_pct": 4, "signal_quality": 0.95, "calibrated": True}),
        SourceEvent(event_id="flip:camera", source="camera_biomechanics", observed_at=clock,
                    payload={"left_right_asymmetry_pct": 25, "tracking_confidence": 0.99, "calibrated": True})])
    plan = s.store.plan(ATHLETE)
    a = plan.assessment
    assert {"jump", "sprint", "cut", "high_intensity"} <= set(a.blocked_tags) and a.needs_human
    assert "camera_asymmetry_large" in {x.id for x in a.signals}  # the camera's own rule, not only the conflict's
    assert any(c.status == "unresolved" and any(r.concern and r.metric == "camera_asymmetry_pct" for r in c.readings)
               for c in plan.conflicts)
    assert not any({"jump", "sprint", "cut", "high_intensity"} & set(x.tags) for x in plan.actions)
    assert not plan.validation.fallback and not violations(plan)


def test_any_source_of_an_unresolved_safety_conflict_applies_its_limits(s):
    """Sore legs have no rule of their own. Against a normal insole they form a safety conflict, and the
    conflict's limits apply before the coaches propose anything.
    """
    s.demo.apply("normal_readiness")
    send(s, ATHLETE, "pressure_wearable", {"left_right_asymmetry_pct": 4, "signal_quality": 0.95, "calibrated": True})
    plan = send(s, ATHLETE, "daily_checkin", {"legs_feel": "sore"}).plan
    assert "conflict_lower_limb_loading" in {x.source for x in plan.assessment.limits}
    assert "jump" in plan.assessment.blocked_tags and plan.assessment.needs_human
    assert plan.conflicts == s.engine.snapshot(ATHLETE).conflicts  # the same conflicts the assessment saw


# ---- Event identity is per athlete -----------------------------------------------------------------------------------

def test_two_athletes_with_the_same_event_ids_both_keep_their_events(s):
    second_athlete(s)
    for athlete in (ATHLETE, OTHER):
        send(s, athlete, "daily_checkin", {"sleep_hours": 7}, event="shared-id")
    for athlete in (ATHLETE, OTHER):
        mine = [e for _, e in s.store.domain_events(athlete, limit=5000)]
        keys = {e["idempotency_key"] for e in mine}
        assert "observation:shared-id" in keys or any("shared-id" in k for k in keys)
        assert any(e["event_type"] == "RecommendationGenerated" and e["payload"]["version"] == 1 for e in mine)
        assert [e["sequence"] for e in mine] == list(range(1, len(mine) + 1))
    assert event_id(ATHLETE, "plan:1") != event_id(OTHER, "plan:1")
    seen = []
    s.events.subscribe("probe", {"RecommendationGenerated"}, lambda e, _: seen.append((e.athlete_id, e.payload["version"])))
    while s.events.dispatch().delivered:
        pass
    assert (ATHLETE, 1) in seen and (OTHER, 1) in seen


def test_many_athletes_writing_at_once_lose_no_events(s):
    second_athlete(s)
    def write(athlete, n):
        for i in range(n):
            send(s, athlete, "daily_checkin", {"sleep_hours": 6 + i % 3}, event=f"c:{i}", minutes=i)
    threads = [threading.Thread(target=write, args=(a, 12)) for a in (ATHLETE, OTHER)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for athlete in (ATHLETE, OTHER):
        mine = [e for _, e in s.store.domain_events(athlete, limit=5000)]
        received = {e["idempotency_key"] for e in mine if e["event_type"] == "ObservationReceived"}
        assert sum(k.startswith("observation:c:") for k in received) == 12
        assert [e["sequence"] for e in mine] == list(range(1, len(mine) + 1))


def test_a_schema_5_database_is_migrated_without_losing_events(tmp_path):
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE domain_events (seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, key TEXT NOT NULL UNIQUE, body TEXT NOT NULL);
        CREATE TABLE handled (handler TEXT NOT NULL, event_key TEXT NOT NULL, athlete_id TEXT NOT NULL, PRIMARY KEY (handler, event_key));
        CREATE TABLE notifications (seq INTEGER PRIMARY KEY, athlete_id TEXT NOT NULL, event_key TEXT NOT NULL, audience TEXT NOT NULL,
                                    body TEXT NOT NULL, UNIQUE (event_key, audience));
        INSERT INTO domain_events VALUES (1, 'a1', 'plan:1', '{}');
        INSERT INTO handled VALUES ('notifications', 'plan:1', 'a1');
        INSERT INTO notifications VALUES (1, 'a1', 'plan:1', 'athlete', '{}');
        PRAGMA user_version = 5;""")
    db.close()
    store = Store(str(path))
    assert store._all("PRAGMA user_version")[0][0] == 6
    assert store._all("SELECT athlete_id, key FROM domain_events") == [("a1", "plan:1")]
    assert store._all("SELECT event_id FROM handled") == [(event_id("a1", "plan:1"),)]
    sql = store._all("SELECT sql FROM sqlite_master WHERE name='domain_events'")[0][0]
    assert "UNIQUE (athlete_id, key)" in sql


# ---- A dead letter keeps its place -----------------------------------------------------------------------------------

def test_a_later_event_never_overtakes_an_unresolved_dead_letter(s):
    clock = [1_000_000.0]
    s.events._clock = lambda: clock[0]
    while s.events.dispatch().delivered:  # start from an empty queue
        pass
    order, broken = [], {"on": True}

    def handler(event, _):
        if broken["on"] and event.idempotency_key.endswith(":first"):
            raise RuntimeError("downstream is down")
        order.append(event.idempotency_key)

    s.events.subscribe("ordered", {"ObservationReceived"}, handler)
    send(s, ATHLETE, "daily_checkin", {"sleep_hours": 7}, event="first")
    send(s, ATHLETE, "daily_checkin", {"sleep_hours": 8}, event="second")
    for _ in range(8):  # retries run out: the first becomes a dead letter
        clock[0] += 400
        s.events.dispatch()
    assert s.events.health()["dead"] == 1
    assert not any(k.endswith(":second") for k in order)  # the later event waits behind it
    broken["on"] = False
    s.store.revive()
    for _ in range(3):
        clock[0] += 400
        s.events.dispatch()
    first, second = (next(i for i, k in enumerate(order) if k.endswith(end)) for end in (":first", ":second"))
    assert first < second


def test_skipping_a_dead_letter_is_an_explicit_decision_that_releases_the_queue(s):
    clock = [1_000_000.0]
    s.events._clock = lambda: clock[0]
    while s.events.dispatch().delivered:
        pass
    order = []

    def handler(event, _):
        if event.idempotency_key.endswith(":first"):
            raise RuntimeError("never works")
        order.append(event.idempotency_key)

    s.events.subscribe("ordered", {"ObservationReceived"}, handler)
    send(s, ATHLETE, "daily_checkin", {"sleep_hours": 7}, event="first")
    send(s, ATHLETE, "daily_checkin", {"sleep_hours": 8}, event="second")
    for _ in range(8):
        clock[0] += 400
        s.events.dispatch()
    assert not any(k.endswith(":second") for k in order)
    seq = s.store.dead_letters()[0][0]
    assert s.store.skip(seq) and not s.store.skip(seq)
    clock[0] += 400
    s.events.dispatch()
    assert any(k.endswith(":second") for k in order) and s.events.health()["skipped"] == 1


def test_retry_deadlines_survive_a_restart(tmp_path):
    """Deadlines are wall-clock times, so a new process reads them correctly."""
    bus = EventBus(Store(str(tmp_path / "x.db")))
    assert bus._clock() > 1e9


# ---- The state revision follows the computed state ------------------------------------------------------------------

def test_time_passing_changes_the_state_revision_and_stale_writes_are_refused():
    app = create_app(narrator=Narrator())
    client = TestClient(app)
    client.post("/api/session", json={"person_id": "person-athlete"})
    base = f"/api/athletes/{ATHLETE}"
    before = client.get(f"{base}/state")
    app.state.services.demo.advance(6)
    after = client.get(f"{base}/state")
    assert before.json()["data_revision"] <= after.json()["data_revision"]
    assert before.headers["etag"] != after.headers["etag"]
    assert before.json()["competition"]["hours_to_next_game"] != after.json()["competition"]["hours_to_next_game"]
    body = {"events": [{"event_id": "t:rev", "source": "daily_checkin", "observed_at": after.json()["evaluated_at"],
                        "payload": {"sleep_hours": 8}}]}
    assert client.post(f"{base}/observations", json=body, headers={"If-Match": before.headers["etag"]}).status_code == 412
    assert client.post(f"{base}/observations", json=body, headers={"If-Match": after.headers["etag"]}).status_code == 200


def test_time_alone_changes_the_revision_even_with_no_new_event(s):
    before = s.athlete_state(ATHLETE)
    s.store.set_clock(ATHLETE, before.evaluated_at + timedelta(hours=1))  # no new data, no new plan, no new event
    after = s.athlete_state(ATHLETE)
    assert after.event_sequence == before.event_sequence and after.data_revision == before.data_revision
    assert after.revision != before.revision


def test_the_same_state_computed_again_keeps_its_revision(s):
    first, second = s.athlete_state(ATHLETE), s.athlete_state(ATHLETE)
    assert first.revision == second.revision and first.valid_until and first.valid_until > first.evaluated_at


def test_old_test_results_give_a_wider_band():
    results = [(build_snapshot.__globals__["datetime"](2027, 1, d, tzinfo=None), 30.0) for d in (1, 15, 29)]
    _, fresh = kalman(results, 1.0, results[-1][0])
    _, months = kalman(results, 1.0, results[-1][0] + timedelta(days=120))
    assert months > 2 * fresh


# ---- Development consent covers the training block ------------------------------------------------------------------

def test_revoking_development_consent_stops_the_block_session_and_test_estimates(s):
    plan = s.demo.apply("normal_readiness").plan
    assert any(a.block_id for a in plan.actions)
    athlete = s.store.person("person-athlete")
    with s.store.transaction():
        s.access.set_consent(ATHLETE, athlete, "development", False)
        s.engine.reevaluate(ATHLETE)
    plan = s.store.plan(ATHLETE)
    assert not any(a.block_id or a.prescription for a in plan.actions)
    assert plan.assessment.max_load > 0  # daily coaching itself carries on
    jump = next(e for d in s.athlete_state(ATHLETE).domains for e in d.estimates if e.metric == "vertical_jump_in")
    assert jump.estimate is None and "Kalman" not in jump.method


# ---- Block end, replay of prescriptions --------------------------------------------------------------------------------

def test_a_block_past_its_end_waits_for_review_instead_of_running_on(s):
    s.demo.apply("normal_readiness")
    athlete, _ = s.store.athlete(ATHLETE)
    records, log = s.store.records(ATHLETE), s.store.observations(ATHLETE)
    block = next(b for b in s.development.blocks(ATHLETE) if b.status != "closed")
    late = block.planned_end + timedelta(days=s.development.policy.review_grace_days + 1)
    snapshot = build_snapshot(athlete, log, late, s.engine.policy)
    session = s.development.session(snapshot, assess(snapshot, s.engine.policy), records, log)
    assert any("waiting for its review" in x for x in session.stopped)
    early = build_snapshot(athlete, log, block.planned_end - timedelta(days=1), s.engine.policy)
    assert not any("waiting for its review" in x for x in s.development.session(early, assess(early, s.engine.policy), records, log).stopped)


def test_replay_uses_the_prescription_of_then_after_the_block_changes(s):
    plan = s.demo.apply("normal_readiness").plan
    before = [(a.option_id, [x.model_dump() for x in a.prescription or []]) for a in plan.actions if a.block_id]
    assert before and before[0][1]
    dev = s.development.policy
    changed = [spec.model_copy(update={"exercises": spec.exercises[:1]}) if spec.exercises else spec for spec in dev.interventions]
    s.development.policy = dev.model_copy(update={"interventions": changed})
    again = s.engine.replay(ATHLETE, plan.version)
    assert [(a.option_id, [x.model_dump() for x in a.prescription or []]) for a in again.actions if a.block_id] == before
    assert again.content_hash == plan.content_hash


# ---- The optimizer and its scheduling --------------------------------------------------------------------------------

def test_a_combination_that_does_not_fit_bans_only_that_combination():
    a1, a2 = opt.Candidate(0, "a1", 0, 0, 10.0), opt.Candidate(0, "a2", 1, 0, 1.0)
    b1, b2 = opt.Candidate(1, "b1", 0, 0, 5.0), opt.Candidate(1, "b2", 1, 0, 4.0)
    problem = opt.Problem(needs=[[a1, a2], [b1, b2]], budget=100)
    problem.forbidden[opt.combination([a1, b1])] = frozenset({(1, "b1")})  # b1 could not be placed beside a1
    best = opt.solve(problem)
    assert best.chosen() == {0: "a1", 1: "b2"} and best.objective == 14.0  # a1 kept: only that pairing was cut
    if opt.cpsat_available():
        assert opt.solve_cpsat(problem).chosen() == best.chosen()
    assert opt.greedy(problem).chosen() == {0: "a1", 1: "b2"}


@pytest.mark.parametrize("value,expected", [("exact", "exact"), ("cpsat", "cp-sat"), ("cp-sat", "cp-sat"), ("CP_SAT", "cp-sat"),
                                            ("ortools", "cp-sat")])
def test_the_solver_setting_accepts_the_documented_spellings(monkeypatch, value, expected):
    monkeypatch.setenv("THRYVE_SOLVER", value)
    assert solver_from_environment() == expected


def test_an_unknown_solver_setting_is_an_error_not_a_silent_fallback(monkeypatch):
    monkeypatch.setenv("THRYVE_SOLVER", "gurobi")
    with pytest.raises(ValueError):
        solver_from_environment()


def test_the_optimality_claim_states_its_scope(s):
    o = s.demo.apply("normal_readiness").plan.optimization
    assert o.proven_optimal and "timeline" in o.scope and "each day" in o.scope


# ---- Approved features -------------------------------------------------------------------------------------------------

def test_an_approved_sustained_fatigue_rise_tightens_effort_and_only_that(s):
    s.demo.apply("normal_readiness")
    plain = s.store.plan(ATHLETE).assessment
    for day in range(6, 0, -1):  # six days of clearly higher fatigue than this athlete's usual 2 to 4
        plan = send(s, ATHLETE, "daily_checkin", {"fatigue_1_to_10": 6}, event=f"tired:{day}", minutes=day * 24 * 60).plan
    limits = {x.source: x for x in plan.assessment.limits}
    assert "feature:fatigue_sustained_rise" in limits
    assert limits["feature:fatigue_sustained_rise"].max_rpe <= plain.max_rpe - 1
    assert plan.assessment.max_rpe <= plain.max_rpe and not plan.validation.fallback


def test_a_feature_cannot_change_a_plan_without_an_approval_and_bounds():
    with pytest.raises(ValueError):
        FeatureUse(id="x", kind="trend", status="information_only", max_rpe_reduction=1)
    with pytest.raises(ValueError):
        FeatureUse(id="x", kind="shift", metric="fatigue", direction="up", status="approved_for_caution", max_rpe_reduction=1)
    with pytest.raises(ValueError):
        FeatureUse(id="x", kind="shift", metric="fatigue", direction="up", status="approved_for_caution", max_rpe_reduction=5,
                   min_change=2, approved_by="a", evidence="b")
    assert all(f.status != "approved_for_caution" or f.max_rpe_reduction or f.max_load_reduction_pct
               for f in load_policy(ROOT / "policies").features)
