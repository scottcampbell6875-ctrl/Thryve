"""Goals, uncertainty, the final check, meaning of AI words, the scheduler, demo mode and the stored key."""
import itertools
import logging
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest
from conftest import ALL, ATHLETE, ROOT, build, fake_ai
from fastapi.testclient import TestClient

from app import settings
from app.ai import GuardError, check_meaning
from app.coordinator import Timeline
from app.development import NotAllowed
from app.evals import guard_problems
from app.main import create_app
from app.models import Person, SourceEvent
from app.narrator import Narrator
from app.policy import Anchor, OptionSpec
from app.scheduler import Scheduler
from app.services import build_services
from app.validator import validate

BASE = f"/api/athletes/{ATHLETE}"
DEFAULT = ["First-step explosiveness", "Vertical jump", "Lateral quickness", "Change of direction", "Finishing ability"]
number = itertools.count()


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


def send(s, source, payload, **device):
    _, clock = s.store.athlete(ATHLETE)
    return s.engine.ingest(ATHLETE, [SourceEvent(event_id=f"n{next(number)}", source=source, observed_at=clock, payload=payload, device=device)]).plan


def work(plan):
    return [a.title for a in plan.actions if a.load]


def ready(s):
    return s.demo.apply("normal_readiness").plan


# ---- Goals drive the day ---------------------------------------------------------------------

def test_a_different_goal_gives_a_different_plan(s):
    before = ready(s)
    after = s.goals.set_focus(ATHLETE, ["Free-throw accuracy"], "t").plan
    assert work(before)[0].startswith("Planned plyometrics") and work(after)[0] == "Free-throw accuracy session"
    assert after.priorities[0].trained and after.changes


def test_goals_in_the_profile_count_too_in_the_athletes_own_words():
    demo = build()
    demo.seed["athlete"]["goals"] = ["improve my free throws"]
    demo.reset()
    assert "Free-throw accuracy session" in work(demo.apply("normal_readiness").plan)


def test_work_that_serves_no_goal_only_gets_a_maintenance_share(s):
    ready(s)
    plan = s.goals.set_focus(ATHLETE, ["Free-throw accuracy"], "t").plan
    cap = s.engine.policy.goals.maintenance_load
    assert all(a.load <= cap for a in plan.actions if a.need_id == "physical_development")
    reasons = next(r.reasons for d in plan.decisions if d.need_id == "physical_development" for r in d.rejected)
    assert any("none of your current goals" in r for r in reasons)


def test_an_unknown_goal_is_said_openly_and_changes_nothing(s):
    s.demo.seed["athlete"]["goals"] = ["juggling"]
    s.demo.reset()
    plan = ready(s)
    assert work(plan) == work(ready(build_services(narrator=Narrator())))
    assert "No active coach" in plan.priorities[0].today and not plan.priorities[0].trained


def test_the_reasons_add_up_and_use_the_record(s):
    plan = ready(s)
    for p in plan.priorities:
        assert p.score == sum(f.points for f in p.factors)
    text = " ".join(f.reason for p in plan.priorities for f in p.factors)
    assert "1.73 s now, target 1.68 s" in text and "showed a clear improvement" in text


def test_reaching_a_target_lowers_that_goal(s):
    def score():
        return next(p.score for p in s.store.plan(ATHLETE).priorities if p.goal == "Vertical jump")
    ready(s)
    before = score()
    goal = next(g.goal for g in s.goals.all(ATHLETE) if g.goal.metric == "vertical_jump_in")
    s.goals.save(ATHLETE, goal.model_copy(update={"target": 31.0}), "t")
    assert score() < before


def test_history_is_not_used_without_consent(s):
    ready(s)
    s.access.set_consent(ATHLETE, Person(id="person-athlete", name="x", role="athlete", athletes=[ATHLETE]), "development", False)
    s.engine.refresh(ATHLETE)
    text = " ".join(f.reason for p in s.store.plan(ATHLETE).priorities for f in p.factors)
    assert "target" not in text and "training block" not in text


@pytest.mark.parametrize("scenario", ["normal_readiness", "changing_conditions", "schedule_change"])
@pytest.mark.parametrize("goals", [["Free-throw accuracy"], ["Vertical jump"], ["Finishing ability", "Shooting accuracy"], DEFAULT[::-1]])
def test_no_goal_ever_loosens_a_limit(s, scenario, goals):
    for step in ("normal_readiness", "changing_conditions", "schedule_change"):
        usual = s.demo.apply(step).plan
        if step == scenario:
            break
    chosen = s.goals.set_focus(ATHLETE, goals, "t").plan
    keep = {"band", "max_load", "max_rpe", "blocked_tags", "reviews", "limits"}
    assert chosen.assessment.model_dump(include=keep) == usual.assessment.model_dump(include=keep)
    fixed = {"physical_development", "skill_work"}
    assert {a.id for a in usual.actions if a.need_id not in fixed} == {a.id for a in chosen.actions if a.need_id not in fixed}
    assert not chosen.validation.fallback and chosen.load_used <= chosen.assessment.max_load


def test_focus_accepts_only_known_goals_once(s):
    for bad in (["Fly"], ["Vertical jump", "Vertical jump"]):
        with pytest.raises(NotAllowed):
            s.goals.set_focus(ATHLETE, bad, "t")


# ---- Not knowing is not the same as ready -------------------------------------------------------------

def test_two_good_answers_do_not_make_a_ready_athlete(s):
    a = send(s, "daily_checkin", {"sleep_hours": 8.5, "fatigue_1_to_10": 2}).assessment
    assert (a.band, a.data_confidence, a.max_load, a.max_rpe) == ("unconfirmed", "Low", 240, 5)
    assert len(a.critical_missing) == 1 and not a.signals


def test_one_movement_reading_is_enough_without_a_wearable(s):
    send(s, "daily_checkin", {"sleep_hours": 8.5, "fatigue_1_to_10": 2})
    plan = send(s, "performance_test", {"test": "vertical_jump", "inches": 32}, protocol="vertical-jump-v1")
    assert plan.assessment.band == "ready" and not plan.assessment.critical_missing
    assert plan.confidence == "Low"  # ready, and still honest about how little was recorded


def test_missing_data_never_relaxes_a_warning(s):
    plan = send(s, "daily_checkin", {"sleep_hours": 4, "fatigue_1_to_10": 9})
    assert plan.assessment.band == "protect" and plan.assessment.max_load == 120


def test_an_expired_risk_is_listed_as_unresolved(s):
    send(s, "daily_checkin", {"sleep_hours": 4, "fatigue_1_to_10": 9})
    _, now = s.store.athlete(ATHLETE)
    a = s.engine.ingest(ATHLETE, [], now + timedelta(hours=30)).plan.assessment
    assert len(a.unresolved) == 2 and all("not updated since" in u for u in a.unresolved)


# ---- Every anchor waits for what comes before it ------------------------------------------------------

@pytest.mark.parametrize("at, extra, game_in, wait", [
    ("session", {}, 8, 100), ("clock", {"time": "08:30"}, None, 100), ("game", {"offset_min": -60}, 120, 100), ("after_game", {}, 120, 240)])
def test_no_anchor_starts_early(at, extra, game_in, wait):
    now = datetime(2027, 7, 9, 8, tzinfo=timezone.utc)
    option = OptionSpec(id="o", title="t", detail="d", rationale="r", minutes=15, tags=[], activity="physical", anchor=Anchor(at=at, **extra))
    games = [now + timedelta(minutes=game_in)] if game_in else []
    slots, _ = Timeline(now, games).place(option, now + timedelta(minutes=wait))
    assert slots and all(start >= now + timedelta(minutes=wait) for (start, _), _ in slots)


# ---- The final check ----------------------------------------------------------------------------------------

def recheck(s, plan):
    specs = [c.spec for c in s.engine.coaches.all()]
    found = validate(plan, s.engine.snapshot(ATHLETE), s.engine.policy, specs, [])
    return {c.id for c in found.checks if c.problems}


def change(plan, title, **fields):
    actions = [a.model_copy(update=fields) if a.title.startswith(title) else a for a in plan.actions]
    return plan.model_copy(update={"actions": actions})


def test_every_scenario_passes_the_final_check(s):
    for name in s.demo.scenarios:
        plan = s.demo.apply(name).plan
        assert not plan.validation.fallback and not any(c.problems for c in plan.validation.checks)


def test_the_final_check_finds_each_kind_of_fault(s):
    plan = ready(s)
    first = next(a for a in plan.actions if a.load)
    assert recheck(s, change(plan, first.title, detail="Go all out")) == {"approved"}
    assert "budget" in recheck(s, change(plan, first.title, load=900))
    assert "time" in recheck(s, change(plan, first.title, start=plan.as_of - timedelta(hours=2), end=plan.as_of - timedelta(hours=2) + (first.end - first.start)))
    assert "order" in recheck(s, plan.model_copy(update={"actions": [a for a in plan.actions if "fueling" not in a.tags]}))
    other = next(a for a in plan.actions if a.start and a.id != first.id)
    assert "time" in recheck(s, change(plan, first.title, start=other.start, end=other.start + (first.end - first.start)))
    send(s, "daily_checkin", {"pain": "reported"})
    assert {"limits", "human"} <= recheck(s, plan)


def test_a_broken_coordinator_gives_rest_not_a_bad_plan(s, monkeypatch, caplog):
    """The check must not rely on the code it is checking."""
    monkeypatch.setattr("app.coordinator.Coordinator._violations", lambda self, option, **_: [])
    with caplog.at_level(logging.ERROR):
        plan = s.demo.apply("changing_conditions").plan
    assert plan.validation.fallback and not plan.actions and plan.assessment.max_load == 0 and plan.assessment.needs_human
    assert any("final safety check" in r.reason for r in plan.assessment.reviews)
    assert "withdrawn" in caplog.text and ATHLETE not in caplog.text
    assert not any(d.chosen for d in plan.decisions) and not any(p.trained for p in plan.priorities)


def test_pain_blocks_training_even_if_the_rule_file_forgets(s):
    plan = ready(s)
    s.engine.policy = s.engine.policy.model_copy(update={"signals": [r for r in s.engine.policy.signals if r.id != "pain_reported"]})
    after = send(s, "daily_checkin", {"pain": "reported"})
    assert work(plan) and after.validation.fallback and not work(after)


# ---- Words cannot change what was approved ----------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "You can skip this if you feel good.", "Rest is optional today.", "Push through it.", "An extra set will not hurt.",
    "Feel free to go harder.", "You don\u2019t need to wait.", "You are fully recovered.", "Do the sprints instead.", "Ignore the limit."])
def test_words_that_undo_an_instruction_are_refused(text):
    with pytest.raises(GuardError):
        check_meaning(text, "Take it easy today.")


def test_the_adversarial_wording_set_passes():
    count, missed = guard_problems()
    assert count >= 12 and not missed


def test_a_phrase_the_source_uses_is_allowed():
    check_meaning("No extra work tonight.", "No extra work after the game.")


@pytest.mark.parametrize("verdict", [
    {"same_meaning": False, "problem": "loosens_a_limit"}, {"same_meaning": True, "problem": "drops_a_doubt"}, TimeoutError(), {}])
def test_anything_but_a_clear_yes_falls_back(s, verdict):
    ai = fake_ai(weekly_brief={"paragraph": "A quiet week."}, wording_check=verdict)
    s.briefs.ai = ai
    assert s.briefs.summary(ATHLETE, ALL).source == "template"
    assert [task for task, _ in ai.model.seen] == ["weekly_brief", "wording_check"]


# ---- Time passes by itself -----------------------------------------------------------------------------------------

def test_the_scheduler_replans_without_a_request(s):
    ready(s)
    version = s.store.plan(ATHLETE).version
    _, now = s.store.athlete(ATHLETE)
    Scheduler(s.engine, now=lambda: now + timedelta(hours=30)).step()
    assert s.store.plan(ATHLETE).version > version


def test_the_background_thread_runs_and_stops(s, monkeypatch):
    monkeypatch.setattr("app.scheduler.EVERY_SECONDS", 0.01)
    seen = []
    monkeypatch.setattr(s.engine, "tick", lambda now: seen.append(now) or [])
    scheduler = Scheduler(s.engine)
    scheduler.start()
    until = time.monotonic() + 5
    while len(seen) < 3 and time.monotonic() < until:
        time.sleep(0.01)
    scheduler.stop()
    assert len(seen) >= 3 and not scheduler.running


def test_one_failed_step_does_not_stop_the_scheduler(s, monkeypatch):
    def broken(now):
        raise RuntimeError("x")
    monkeypatch.setattr(s.engine, "tick", broken)
    Scheduler(s.engine).step()


def test_demo_time_moves_only_while_it_plays(s):
    def clock():
        return s.store.athlete(ATHLETE)[1]
    began = clock()
    s.scheduler.step()
    assert clock() == began
    s.scheduler.play(True)
    s.scheduler.step()
    assert clock() == began + timedelta(hours=1)
    s.access.set_consent(ATHLETE, Person(id="person-athlete", name="x", role="athlete", athletes=[ATHLETE]), "coaching", False)
    s.scheduler.step()
    assert clock() == began + timedelta(hours=1) and not s.scheduler.playing


def test_the_app_starts_and_stops_its_scheduler():
    app = create_app(narrator=Narrator())
    with TestClient(app) as c:
        assert c.get("/api/health").json()["scheduler"] is True
    assert not app.state.services.scheduler.running


# ---- Demo doors, replay and focus over HTTP ------------------------------------------------------------------------------

def test_demo_doors_are_closed_outside_demo_mode(monkeypatch):
    monkeypatch.setenv("THRYVE_DEMO_MODE", "off")
    app = create_app(narrator=Narrator())
    c = TestClient(app)
    assert not any("/demo" in p or p == "/api/people" for p in app.openapi()["paths"])
    for method, path in (("get", "/api/people"), ("post", "/api/session"), ("post", "/api/demo/reset"), ("post", "/api/demo/clock"), ("post", "/api/demo/play")):
        assert getattr(c, method)(path).status_code in (404, 405)
    assert not app.state.services.store.athletes() and c.get("/api/session").json() is None
    assert app.state.services.scheduler.demo is None


def test_replay_shows_the_same_plan_after_goals_and_data_moved_on():
    app = create_app(narrator=Narrator())
    c = TestClient(app)
    c.post("/api/session", json={"person_id": "person-athlete"})
    for name in ("normal_readiness", "changing_conditions"):
        c.post(f"/api/demo/scenarios/{name}")
    version = c.get(f"{BASE}/plans/latest").json()["version"]
    assert c.put(f"{BASE}/focus", json={"goals": ["Shooting accuracy"]}).status_code == 200
    c.post("/api/demo/clock", json={"hours": 30})
    for v in range(1, version + 1):
        reply = c.get(f"{BASE}/plans/{v}/replay").json()
        assert reply["same"] and reply["rules_still_in_use"]
    assert c.get(f"{BASE}/focus").json()["chosen"] == ["Shooting accuracy"]
    assert c.put(f"{BASE}/focus", json={"goals": ["Fly"]}).status_code == 409
    assert c.get(f"{BASE}/plans/999/replay").status_code == 404


# ---- The key -----------------------------------------------------------------------------------------------------------------

@pytest.fixture
def vault(monkeypatch):
    class Fake:
        kept = {}

        def get_password(self, service, name): return self.kept.get((service, name))
        def set_password(self, service, name, value): self.kept[(service, name)] = value
        def delete_password(self, service, name): del self.kept[(service, name)]
    fake = Fake()
    fake.kept = {}
    monkeypatch.setitem(sys.modules, "keyring", fake)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    return fake


def test_the_key_moves_out_of_the_file_and_still_loads(vault, tmp_path):
    file = tmp_path / ".env"
    file.write_text("# mine\nANTHROPIC_API_KEY=not-a-real-key\nPORT=1\n", encoding="utf-8")
    assert settings.move_key_from_file(file) and "not-a-real-key" not in file.read_text() and "# mine" in file.read_text()
    settings.load_settings(tmp_path / "none")
    assert settings.os.environ["ANTHROPIC_API_KEY"] == "not-a-real-key"
    assert settings.forget_key() and settings.stored_key() is None


def test_the_file_is_untouched_if_the_key_was_not_kept(vault, tmp_path, monkeypatch):
    file = tmp_path / ".env"
    file.write_text("ANTHROPIC_API_KEY=not-a-real-key\n", encoding="utf-8")
    monkeypatch.setattr(vault, "set_password", lambda *_: None)
    with pytest.raises(RuntimeError):
        settings.move_key_from_file(file)
    assert "not-a-real-key" in file.read_text()


def test_a_locked_credential_store_does_not_stop_the_app(vault, monkeypatch):
    def locked(*_):
        raise OSError("locked")
    monkeypatch.setattr(vault, "get_password", locked)
    assert settings.stored_key() is None


def test_no_project_file_holds_a_key():
    names = [p for d in ("app", "docs", "evals", "knowledge", "policies", "scenarios", "tests", "web") for p in (ROOT / d).rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    marker = "sk-" + "ant-"
    assert not [p for p in [*names, ROOT / "README.md", ROOT / ".env.example"] if marker in p.read_text(encoding="utf-8", errors="ignore")]
