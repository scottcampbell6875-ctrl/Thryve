"""Regression tests for edge cases: schedules, time, finished work, trust, coaches, requests and storage."""
import json
import logging
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from conftest import ATHLETE, build
from fastapi.testclient import TestClient

from app.assessment import assess
from app.coordinator import DONE
from app.engine import SYSTEM
from app.goals import Goal, TaskUpdate
from app.history import ObservationLog
from app.main import create_app
from app.models import Athlete, Observation, SourceEvent
from app.narrator import Narrator
from app.privacy import request_erasure
from app.services import build_services
from app.store import SCHEMA_VERSION, Store

BASE = f"/api/athletes/{ATHLETE}"


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


@pytest.fixture
def app():
    return create_app(narrator=Narrator())


def client(app, person="athlete"):
    c = TestClient(app)
    assert c.post("/api/session", json={"person_id": f"person-{person}"}).status_code == 200
    return c


def now(s):
    return s.store.athlete(ATHLETE)[1]


def send(s, source, payload, at=None, as_of=None, event_id=None, device=None):
    at = at or now(s)
    event = SourceEvent(event_id=event_id or f"{source}-{at}-{payload}", source=source, observed_at=at, payload=payload, device=device or {})
    return s.engine.ingest(ATHLETE, [event], as_of)


def signals(s):
    return {x.id for x in s.store.plan(ATHLETE).assessment.signals}


# ---- Schedule ----------------------------------------------------------------------------

def test_schedule_message_without_a_list_does_not_cancel_games(s):
    s.demo.apply("schedule_change")
    before = s.store.plan(ATHLETE)
    assert send(s, "schedule", {}).events[0].status == "rejected"
    assert s.store.plan(ATHLETE) == before


def test_an_explicitly_empty_schedule_cancels_games(s):
    send(s, "schedule", {"games": [], "all_cancelled": True})
    assert s.engine.snapshot(ATHLETE).games == []


def test_new_schedule_does_not_erase_a_game_already_played(s):
    s.demo.apply("schedule_change")
    game = s.engine.snapshot(ATHLETE).games[0]
    later = game + timedelta(hours=2)
    s.engine.ingest(ATHLETE, [], later)
    assert "game_just_played" in signals(s)
    plan = send(s, "schedule", {"games": [(game + timedelta(days=3)).isoformat()]}, later).plan
    assert "game_just_played" in signals(s) and plan.assessment.max_load == 0
    assert s.goals.awaiting_debrief(ATHLETE) == [game]


def test_new_schedule_still_removes_a_game_that_has_not_started(s):
    first = now(s) + timedelta(hours=5)
    send(s, "schedule", {"games": [first.isoformat()]})
    moved = first + timedelta(days=2)
    send(s, "schedule", {"games": [moved.isoformat()]}, as_of=now(s) + timedelta(hours=1), at=now(s) + timedelta(hours=1))
    assert s.engine.snapshot(ATHLETE).games == [moved]


def test_same_game_twice_is_one_and_an_overlap_is_reported(s):
    game = now(s) + timedelta(hours=5)
    send(s, "schedule", {"games": [game.isoformat(), game.astimezone(timezone.utc).isoformat()]})
    assert s.engine.snapshot(ATHLETE).games == [game]
    result = send(s, "schedule", {"games": [game.isoformat(), (game + timedelta(minutes=30)).isoformat()]})
    assert result.events[0].status == "accepted" and "overlap" in result.events[0].reason


@pytest.mark.parametrize("game", ["9999-12-31T23:30:00+00:00", "0001-01-01T00:00:00+05:00"])
def test_impossible_game_dates_are_refused(s, game):
    assert send(s, "schedule", {"games": [game]}).events[0].status == "rejected"


# ---- Time ----------------------------------------------------------------------------------

def test_a_request_cannot_turn_the_clock_back_or_far_ahead(app):
    c, clock = client(app), now(app.state.services)
    event = {"event_id": "a", "source": "nutrition_log", "observed_at": clock.isoformat(), "payload": {"breakfast": "eaten"}}
    for moved in (clock - timedelta(hours=1), clock + timedelta(days=32), datetime.max.replace(tzinfo=timezone.utc)):
        assert c.post(f"{BASE}/observations", json={"events": [event], "as_of": moved.isoformat()}).status_code == 422
    assert now(app.state.services) == clock


def test_plan_stays_in_the_athletes_time_whatever_offset_the_sender_uses(s):
    s.demo.apply("changing_conditions")
    evening = lambda: next(a.start for a in s.store.plan(ATHLETE).actions if a.need_id == "sleep")  # noqa: E731
    before = evening()
    s.engine.ingest(ATHLETE, [], now(s).astimezone(timezone.utc))
    assert evening().isoformat() == before.isoformat()


def test_daylight_saving_moves_the_offset(s):
    s.engine.ingest(ATHLETE, [], datetime.fromisoformat("2027-11-08T14:00:00+00:00"))
    assert now(s).isoformat() == "2027-11-08T09:00:00-05:00"


def test_game_day_is_counted_in_the_athletes_time(s):
    game = now(s).replace(hour=21) + timedelta(days=1)  # already the day after in UTC
    send(s, "schedule", {"games": [game.astimezone(timezone.utc).isoformat()]})
    assert s.development.season(ATHLETE).reason == "The next game is tomorrow"


def test_small_clock_skew_is_accepted_and_used_now(s):
    ahead = now(s) + timedelta(minutes=2)
    assert send(s, "nutrition_log", {"breakfast": "skipped"}, ahead).events[0].status == "accepted"
    assert "breakfast_skipped" in signals(s)
    assert s.store.raw_rows(ATHLETE)["events"][-1]["observed_at"] == ahead.isoformat()  # the device's own time is kept


def test_age_follows_the_birth_date():
    athlete = Athlete(id="a", display_name="a", age=17, birth_date="2010-02-14", sport="", position="", height_in=1, weight_lb=1, goals=[])
    assert [athlete.on(d).age for d in (date(2028, 2, 13), date(2028, 2, 14))] == [17, 18]


def test_turning_18_ends_the_guardians_say(s):
    guardian = s.store.person("person-guardian")
    s.access.set_consent(ATHLETE, guardian, "coaching", False)
    assert not s.access.consented(ATHLETE, "coaching")
    s.engine.ingest(ATHLETE, [], datetime.fromisoformat("2028-02-14T09:00:00-05:00"))
    assert s.access.consented(ATHLETE, "coaching")
    with pytest.raises(Exception, match="belongs to the athlete"):
        s.access.set_consent(ATHLETE, guardian, "coaching", False)


# ---- Time passing ----------------------------------------------------------------------------

@pytest.mark.parametrize("scenario", ["normal_readiness", "changing_conditions", "schedule_change"])
def test_nothing_changes_before_the_next_review(scenario):
    """Walk five days in quarter hours. Whenever the assessment would differ, a review must have been due."""
    demo = build()
    demo.apply(scenario)
    engine, store = demo.engine, demo.engine.store
    moment = store.athlete(ATHLETE)[1]
    current, reviews = assess(engine.snapshot(ATHLETE), engine.policy), 0
    evidence = lambda a: (a.band, a.max_load, a.max_rpe, a.blocked_tags, [x.id for x in a.signals])  # noqa: E731
    for _ in range(5 * 24 * 4):
        moment += timedelta(minutes=15)
        due = bool(store.due(moment))
        if due:
            engine.tick(moment)
            reviews += 1
            assert not store.due(moment)
        else:
            store.set_clock(ATHLETE, moment)
        fresh = assess(engine.snapshot(ATHLETE), engine.policy)
        assert due or evidence(fresh) == evidence(current), moment
        current = fresh
    assert 5 <= reviews < 60  # far fewer than the 480 steps


def test_expired_checkin_makes_the_plan_careful_without_new_data(s):
    send(s, "schedule", {"games": [], "all_cancelled": True})
    send(s, "daily_checkin", {"sleep_hours": 8, "fatigue_1_to_10": 2})
    assert "checkin_missing" not in signals(s)
    assert s.engine.tick(now(s) + timedelta(hours=25)) == [ATHLETE]
    assert "checkin_missing" in signals(s)


def test_one_failing_athlete_does_not_stop_the_others(s, monkeypatch):
    other = s.store.athlete(ATHLETE)[0].model_copy(update={"id": "other"})
    s.engine.register(other, now(s))
    s.engine.reevaluate("other")
    real = s.engine.ingest
    monkeypatch.setattr(s.engine, "ingest", lambda a, *r, **k: (_ for _ in ()).throw(ValueError()) if a == "other" else real(a, *r, **k))
    assert s.engine.tick(now(s) + timedelta(days=2)) == [ATHLETE]


def test_demo_clock(app):
    c = client(app)
    before = now(app.state.services)
    assert c.post("/api/demo/clock", json={"hours": 6}).status_code == 200
    assert now(app.state.services) == before + timedelta(hours=6)
    assert c.post("/api/demo/clock", json={"hours": 0}).status_code == 422
    assert TestClient(app).post("/api/demo/clock", json={"hours": 6}).status_code == 401


def test_a_plan_remade_at_night_waits_for_the_morning(s):
    s.demo.apply("normal_readiness")
    plan = s.demo.advance(18).plan
    sessions = [a for a in plan.actions if a.start and a.need_id != "sleep"]
    assert plan.as_of.hour == 4 and sessions and all(a.start.hour >= 7 for a in sessions)


# ---- Work already done -------------------------------------------------------------------------

def finish_training(s):
    actions = [a for a in s.store.plan(ATHLETE).actions if a.load]
    for a in actions:
        s.goals.update_task(ATHLETE, TaskUpdate(action_id=a.id, status="done"), "t")
    return actions


def test_finished_training_is_not_planned_twice(s):
    s.demo.apply("normal_readiness")
    done = finish_training(s)
    plan = s.engine.ingest(ATHLETE, [], now(s) + timedelta(hours=4)).plan
    assert done and not [a for a in plan.actions if a.load]
    assert plan.load_used == sum(a.load for a in done) <= plan.assessment.max_load
    assert {d.need_id for d in plan.decisions if DONE in d.notes} >= {a.need_id for a in done}
    assert {a.action_id for a in s.goals.done_earlier(ATHLETE)} == {a.id for a in done}


def test_finishing_one_session_leaves_only_the_rest_of_the_budget(s):
    s.demo.apply("normal_readiness")
    first = next(a for a in s.store.plan(ATHLETE).actions if a.load)
    s.goals.update_task(ATHLETE, TaskUpdate(action_id=first.id, status="done"), "t")
    plan = s.engine.ingest(ATHLETE, [], now(s) + timedelta(hours=3)).plan
    assert first.load <= plan.load_used <= plan.assessment.max_load


def test_undoing_finished_work_plans_it_again(s):
    s.demo.apply("normal_readiness")
    done = finish_training(s)
    s.engine.ingest(ATHLETE, [], now(s) + timedelta(hours=1))
    s.goals.update_task(ATHLETE, TaskUpdate(action_id=done[0].id, status="open"), "t")
    assert done[0].need_id in {a.need_id for a in s.store.plan(ATHLETE).actions}


def test_tomorrow_starts_with_a_full_budget(s):
    s.demo.apply("normal_readiness")
    finish_training(s)
    tomorrow = now(s) + timedelta(days=1)
    plan = send(s, "daily_checkin", {"sleep_hours": 8, "fatigue_1_to_10": 2}, tomorrow, tomorrow).plan
    assert [a for a in plan.actions if a.load]


# ---- Trust -----------------------------------------------------------------------------------------

def test_athlete_cannot_hide_a_decline_by_lowering_the_baseline(app):
    c = client(app)
    c.post("/api/demo/scenarios/changing_conditions")
    s = app.state.services
    event = {"event_id": "b", "source": "performance_test", "observed_at": now(s).isoformat(),
             "payload": {"test": "vertical_jump", "inches": 20, "baseline": True}}
    assert c.post(f"{BASE}/observations", json={"events": [event]}).json()["events"][0]["status"] == "rejected"
    assert "jump_drop_large" in signals(s)


def test_clients_cannot_take_ids_the_app_needs(app):
    event = {"event_id": f"{SYSTEM}plan:x", "source": "nutrition_log", "observed_at": now(app.state.services).isoformat(), "payload": {"breakfast": "eaten"}}
    assert client(app).post(f"{BASE}/observations", json={"events": [event]}).status_code == 422


def test_a_refused_system_event_undoes_the_whole_action(s):
    event = SourceEvent(event_id="x", source="nobody", observed_at=now(s), payload={})
    rows = s.store.raw_rows(ATHLETE)
    with pytest.raises(RuntimeError), s.store.transaction():
        s.store.add_record(ATHLETE, "block", now(s), "t", {"block_id": "half-done"})
        s.engine.record(ATHLETE, event)
    assert s.store.raw_rows(ATHLETE) == rows
    assert not any(r.body.get("block_id") == "half-done" for r in s.store.records(ATHLETE))  # nor in the cache


def test_a_retried_rejection_is_stored_once(s):
    for _ in range(3):
        assert send(s, "nobody", {}).events[0].status == "rejected"
    assert len(s.store.raw_rows(ATHLETE)["rejected_events"]) == 1


# ---- Coaches ------------------------------------------------------------------------------------------

def test_coach_choice_belongs_to_one_athlete(s):
    other = s.store.athlete(ATHLETE)[0].model_copy(update={"id": "other"})
    s.engine.register(other, now(s))
    for role in ("athlete", "guardian"):  # no plan is made for anyone without daily-coaching consent
        s.store.add_record("other", "consent", now(s), "t", {"purpose": "coaching", "role": role, "granted": True})
    s.engine.set_coach(ATHLETE, "mental", True, "t")
    assert s.engine.coach_switches(ATHLETE)["mental"] and not s.engine.coach_switches("other")["mental"]
    assert "Mental Performance Coach" not in s.engine.reevaluate("other").plan.coaches


def test_guardian_is_not_told_about_the_private_coach(app):
    client(app).patch(f"{BASE}/coaches/mental", json={"enabled": True})
    guardian = client(app, "guardian")
    assert "mental" not in {c["id"] for c in guardian.get(f"{BASE}/coaches").json()}
    assert "Mental" not in guardian.get(f"{BASE}/plans/latest").text


# ---- Requests --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [b'{"question": NaN}', b'{"question": 1e999}', b'{"question": "\\ud800"}', b"{", b'{"question": "\xff"}',
                                  b"[" * 50_000 + b"]" * 50_000],
                         ids=["nan", "infinity", "broken-unicode", "cut-off", "not-utf8", "too-deep"])
def test_bodies_that_cannot_be_stored_are_refused(app, body):
    assert client(app).post(f"{BASE}/copilot", content=body, headers={"content-type": "application/json"}).status_code == 400


def test_oversized_bodies_are_refused(app):
    c = client(app)
    assert c.post(f"{BASE}/copilot", json={"question": "a" * 300_000}).status_code == 413
    assert c.post(f"{BASE}/copilot", content=(b"a" * 1000 for _ in range(300))).status_code == 413  # no length announced


def test_absurd_numbers_are_refused(app):
    assert client(app).get(f"{BASE}/plans/{10**30}").status_code == 422


def test_other_sites_cannot_change_anything(app):
    c = client(app)
    assert c.post("/api/demo/reset", headers={"origin": "https://elsewhere.example"}).status_code == 403
    assert c.post("/api/demo/reset", headers={"origin": "null"}).status_code == 403
    assert c.post("/api/demo/reset", headers={"origin": "http://testserver"}).status_code == 204


def test_signing_out_ends_a_copied_token(app):
    c, sessions = client(app), app.state.services.sessions
    token = c.cookies["thryve_session"].strip('"')
    bearer = {"authorization": f"Bearer {token}"}
    assert TestClient(app).get(f"{BASE}/plans/latest", headers=bearer).status_code == 200
    again = sessions.issue("person-athlete")
    c.delete("/api/session")
    assert TestClient(app).get(f"{BASE}/plans/latest", headers=bearer).status_code == 401
    assert sessions.read(again) == "person-athlete"  # another device stays signed in


def test_erased_while_a_request_runs(app, monkeypatch):
    c, s = client(app), app.state.services
    real = s.access.authorize

    def erase_after(*args):
        real(*args)
        s.store.erase(ATHLETE, "r")
    monkeypatch.setattr(s.access, "authorize", erase_after)
    assert c.get(f"{BASE}/home").status_code == 404


def test_unexpected_errors_give_a_reference_and_log_no_personal_data(app, monkeypatch, caplog):
    c = client(app)
    monkeypatch.setattr(app.state.services.copilot, "ask", lambda *a, **k: (_ for _ in ()).throw(ValueError(f"{ATHLETE} secret words")))
    with caplog.at_level(logging.INFO, "thryve"):
        reply = c.post(f"{BASE}/copilot", json={"question": "secret words"})
    assert reply.status_code == 500 and reply.headers["x-request-id"] in reply.json()["detail"]
    assert reply.headers["x-content-type-options"] == "nosniff"
    line = json.loads(caplog.records[-1].getMessage())
    assert line["route"] == "/api/athletes/{athlete_id}/copilot" and line["error"] == "ValueError"
    assert ATHLETE not in caplog.text and "secret" not in caplog.text


def test_health(app):
    assert TestClient(app).get("/api/health").json()["status"] == "ok"


# ---- Storage ------------------------------------------------------------------------------------------------

def services_on(path):
    return build_services(str(path), Narrator())


def test_a_restart_keeps_everything(tmp_path):
    s = services_on(tmp_path / "t.db")
    s.demo.apply("changing_conditions")
    s.engine.set_coach(ATHLETE, "mental", True, "t")
    rows, plan = s.store.raw_rows(ATHLETE), s.store.plan(ATHLETE)
    s.store.close()
    s = services_on(tmp_path / "t.db")
    assert s.store.raw_rows(ATHLETE) == rows and s.store.plan(ATHLETE) == plan
    assert s.engine.coach_switches(ATHLETE)["mental"]


def test_a_restart_does_not_bring_back_an_erased_athlete(tmp_path):
    s = services_on(tmp_path / "t.db")
    for who in ("person-athlete", "person-guardian"):
        receipt = request_erasure(s.store, ATHLETE, s.store.person(who))
    assert receipt
    s.store.close()
    assert services_on(tmp_path / "t.db").store.athletes() == []


def test_new_rules_replace_plans_at_startup(tmp_path):
    s = services_on(tmp_path / "t.db")
    s.engine.policy.version = "older"
    old = s.engine.reevaluate(ATHLETE).plan
    s.store.close()
    plan = services_on(tmp_path / "t.db").store.plan(ATHLETE)
    assert plan.version == old.version + 1 and plan.policy_version != "older"


def test_second_process_and_newer_files_are_refused(tmp_path):
    first = Store(str(tmp_path / "t.db"))
    with pytest.raises(RuntimeError, match="already open"):
        Store(str(tmp_path / "t.db"))
    first.close()
    raw = sqlite3.connect(tmp_path / "t.db")
    raw.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    raw.close()
    with pytest.raises(RuntimeError, match="schema"):
        Store(str(tmp_path / "t.db"))


def test_a_release_2_file_is_upgraded(tmp_path):
    raw = sqlite3.connect(tmp_path / "t.db")
    raw.execute("CREATE TABLE athletes (id TEXT PRIMARY KEY, body TEXT NOT NULL, clock TEXT NOT NULL)")
    raw.commit()
    raw.close()
    store = Store(str(tmp_path / "t.db"))
    assert store.due(datetime.now(timezone.utc)) == []
    store.close()


def test_erasure_also_clears_what_is_held_in_memory(s):
    s.development.view(ATHLETE)
    s.store.erase(ATHLETE, "r")
    assert len(s.store.observations(ATHLETE)) == 0 and not s.store.records(ATHLETE) and not s.store.plans(ATHLETE)


def test_readers_never_see_a_half_reset_demo(s):
    failures, stop = [], threading.Event()

    def read():
        while not stop.is_set():
            try:
                s.store.athlete(ATHLETE)
            except Exception as exc:
                failures.append(exc)
    reader = threading.Thread(target=read)
    reader.start()
    for _ in range(5):
        s.demo.reset()
    stop.set()
    reader.join()
    assert not failures


def together(*jobs):
    errors = []

    def run(job):
        try:
            job()
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return errors


def test_readings_arriving_together_are_all_kept_in_order(s):
    clock, count = now(s), len(s.store.observations(ATHLETE))
    assert not together(*(lambda i=i: send(s, "daily_checkin", {"sleep_hours": 4 + i % 5, "fatigue_1_to_10": 1 + i % 9}, clock, event_id=f"c{i}") for i in range(20)))
    assert len(s.store.observations(ATHLETE)) == count + 40
    assert [p.version for p in s.store.plans(ATHLETE)] == list(range(1, len(s.store.plans(ATHLETE)) + 1))


def test_two_goals_for_one_test_cannot_be_opened_at_once(s):
    s.goals.save(ATHLETE, Goal(id="jump-34", level="development", title="x", metric="vertical_jump_in", target=34, state="retired"), "t")
    errors = together(*(lambda i=i: s.goals.save(ATHLETE, Goal(id=f"g{i}", level="development", title="x", metric="vertical_jump_in", target=34), "t")
                        for i in range(6)))
    assert len(errors) == 5


def test_both_people_asking_to_erase_at_once_still_erases(s):
    people = [s.store.person("person-athlete"), s.store.person("person-guardian")]
    assert not together(*(lambda p=p: request_erasure(s.store, ATHLETE, p) for p in people))
    assert s.store.athletes() == []


def test_index_finds_the_same_rows_as_a_full_scan():
    start = datetime(2027, 1, 1, tzinfo=timezone.utc)
    rows = [Observation(metric="m", value=i, source="t", event_id=str(i), observed_at=start + timedelta(hours=(i * 7) % 10), baseline=i % 4 == 0)
            for i in range(40)]
    grown = ObservationLog()
    for i in range(0, 40, 3):
        grown = grown.plus(rows[i:i + 3])
    for log in (ObservationLog(rows), grown):
        for hour in range(-1, 11):
            until = start + timedelta(hours=hour)
            for baseline in (True, False):
                scan = sorted((r for r in rows if r.observed_at <= until and r.baseline == baseline), key=lambda r: r.observed_at)
                assert list(log.newest_first("m", until, baseline)) == scan[::-1]
