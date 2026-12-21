"""Goals, next actions, debrief, journey, Passport and Stadium."""
from datetime import datetime, timedelta

import pytest
from conftest import ATHLETE

from app.development import NotAllowed
from app.goals import Debrief, Goal, TaskUpdate
from app.journeys import progress
from app.models import SourceEvent
from app.narrator import Narrator
from app.services import build_services


@pytest.fixture
def s():
    return build_services(narrator=Narrator())


def ids(result):
    return [a.id for a in result.actions]


def test_at_most_three_actions_and_people_come_first(s):
    for scenario in s.demo.scenarios:
        s.demo.apply(scenario)
        found = s.advisor.next(ATHLETE)
        assert len(found.actions) <= 3
        assert all(a.why_this and a.why_now and a.evidence for a in found.actions)
        if s.store.plan(ATHLETE).assessment.reviews:
            assert found.actions[0].id == "talk_to_a_person"


def test_blocked_actions_are_held_back_with_a_reason(s):
    s.demo.apply("changing_conditions")
    found = s.advisor.next(ATHLETE)
    blocked = set(s.store.plan(ATHLETE).assessment.blocked_tags)
    assert not any(set(a.tags) & blocked for a in found.actions)
    assert any("Re-test" in h.title for h in found.held_back)
    assert "recruiter" not in found.model_dump_json().lower()


def test_feedback_hides_an_action_but_changes_no_fact(s):
    before = s.store.observations(ATHLETE), s.store.plan(ATHLETE)
    assert "checkin" in ids(s.advisor.next(ATHLETE))
    assert "checkin" not in ids(s.advisor.feedback(ATHLETE, "checkin", "snooze", "t"))
    assert (s.store.observations(ATHLETE), s.store.plan(ATHLETE)) == before
    _, now = s.store.athlete(ATHLETE)
    s.engine.ingest(ATHLETE, [], as_of=now + timedelta(hours=25))
    assert "checkin" in ids(s.advisor.next(ATHLETE))


def test_safety_action_cannot_be_dismissed(s):
    s.demo.apply("changing_conditions")
    with pytest.raises(NotAllowed):
        s.advisor.feedback(ATHLETE, "talk_to_a_person", "dismiss", "t")


def test_goal_rules(s):
    def save(**kw):
        return s.goals.save(ATHLETE, Goal(**{"id": "jump-34", "level": "development", "title": "x", "metric": "vertical_jump_in", **kw}), "t")
    with pytest.raises(NotAllowed, match="both"):
        save()
    with pytest.raises(NotAllowed, match="from 5 to 60"):
        save(target=99)
    with pytest.raises(NotAllowed, match="already an open goal"):
        save(id="new", target=40)
    easy = save(target=31)
    assert easy.suggested_state == "achieved" and easy.goal.state == "active"  # suggested, never applied


def test_tasks_count_toward_the_block_once_per_day(s):
    s.demo.apply("normal_readiness")
    action = next(a for a in s.store.plan(ATHLETE).actions if a.option_id == "planned_power_speed")
    for _ in range(2):
        assert s.goals.update_task(ATHLETE, TaskUpdate(action_id=action.id, status="done"), "t") == {action.id: "done"}
    assert s.development.blocks(ATHLETE)[0].adherence.done == 8
    assert s.goals.update_task(ATHLETE, TaskUpdate(action_id=action.id, status="open"), "t") == {}
    assert s.development.blocks(ATHLETE)[0].adherence.done == 7
    with pytest.raises(NotAllowed):
        s.goals.update_task(ATHLETE, TaskUpdate(action_id="nope", status="done"), "t")


def test_pain_in_a_debrief_removes_training(s):
    def debrief(game, pain):
        return s.goals.save_debrief(ATHLETE, Debrief(game=game, effort=7, fatigue=4, pain=pain, went_well="defense", work_on="finishing"), "t")
    s.demo.apply("normal_readiness")
    s.engine.ingest(ATHLETE, [], as_of=datetime.fromisoformat("2027-07-09T20:00:00-04:00"))
    games = s.goals.awaiting_debrief(ATHLETE)
    assert len(games) == 2
    plan = debrief(games[0], True).plan
    assert any("Athletic trainer" in r.audience for r in plan.assessment.reviews)
    assert "training" in plan.assessment.blocked_tags
    assert s.goals.awaiting_debrief(ATHLETE) == games[1:]
    with pytest.raises(NotAllowed):
        debrief(games[0], False)


def test_reported_pain_leaves_no_physical_work_in_the_plan(s):
    for scenario in ("normal_readiness", "changing_conditions", "retest_fair"):
        s.demo.reset()
        s.demo.apply(scenario)
        _, now = s.store.athlete(ATHLETE)
        plan = s.engine.ingest(ATHLETE, [SourceEvent(event_id="p", source="daily_checkin", observed_at=now, payload={"pain": "reported"})]).plan
        assert not {t for a in plan.actions for t in a.tags} & {"training", "activation", "skill_low", "jump", "sprint", "cut"}
        assert plan.load_used == 0


def stage(s):
    return next(x.id for x in progress(s.journeys[0], s.development, ATHLETE).stages if x.status == "current")


def test_journey_runs_from_start_to_adaptation(s):
    assert stage(s) == "plan"
    assert progress(s.journeys[0], s.development, ATHLETE).waiting_on  # in season, with a block still open
    s.demo.apply("retest_fair")
    s.development.decide(ATHLETE, "vertical_power_1:2027-06-07", "retire", "t")
    block = s.development.start(ATHLETE, "acceleration_2", "t")
    assert stage(s) == "train"
    for day in (1, 5, 8, 12, 15, 19, 22, 26):
        s.store.add_record(ATHLETE, "task", block.start + timedelta(days=day), "t",
                           {"option_id": "planned_power_speed", "title": "x", "status": "done"})
    end = block.planned_end + timedelta(days=1)
    s.engine.ingest(ATHLETE, [], as_of=end)
    assert stage(s) == "retest"
    s.engine.ingest(ATHLETE, [
        SourceEvent(event_id="c", source="daily_checkin", observed_at=end, payload={"sleep_hours": 8, "fatigue_1_to_10": 2}),
        SourceEvent(event_id="t", source="performance_test", observed_at=end, payload={"test": "sprint_10yd", "seconds": 1.67},
                    device={"protocol": "sprint-10yd-v1"})])
    assert stage(s) == "adapt"
    assert s.development.decide(ATHLETE, block.id, "retire", "t").response.verdict == "improved"
    assert progress(s.journeys[0], s.development, ATHLETE).cycle == 3


def test_every_passport_fact_says_how_far_to_trust_it(s):
    s.demo.apply("changing_conditions")
    facts = {f.label: f.verification for f in s.passport.view(ATHLETE).facts}
    assert facts["Vertical jump"] == "test_admin_verified"
    assert facts["Left/right loading asymmetry"] == "device_generated"
    assert facts["Sleep"] == "self_entered"
    assert facts["Vertical jump vs. baseline"] == "system_derived"


def test_achievement_goes_under_review_when_its_evidence_is_disputed(s):
    def find():
        return next(a for a in s.passport.achievements(ATHLETE) if a.id.startswith("change:"))
    assert find().status == "valid" and find().visibility == "private"
    test = next(t for t in s.development.tests(ATHLETE) if t.metric == "sprint_10yd_s" and t.value == 1.73)
    s.goals.dispute(ATHLETE, test.event_id, test.metric, True, "t")
    assert find().status == "under_review"
    with pytest.raises(NotAllowed):
        s.passport.choose(ATHLETE, find().id, "t", visibility="family")
    s.goals.dispute(ATHLETE, test.event_id, test.metric, False, "t")
    s.passport.choose(ATHLETE, find().id, "t", visibility="family")
    assert find().visibility == "family"


def test_stadium_rewards_recovery_not_training_through_fatigue(s):
    plan = s.demo.apply("changing_conditions").plan
    before = {a.id for a in s.passport.achievements(ATHLETE)}
    for a in plan.actions:
        s.goals.update_task(ATHLETE, TaskUpdate(action_id=a.id, status="done"), "t")
    new = [a.title for a in s.passport.achievements(ATHLETE) if a.id not in before]
    assert new == ["Chose recovery"]
