"""The closed loop: fair tests, honest responses, cautious adaptation."""
from datetime import datetime, timedelta

import pytest
from conftest import ATHLETE, build

from app.development import NotAllowed
from app.models import SourceEvent

JUMP = "vertical_jump_in"


def at(text):
    return datetime.fromisoformat(f"{text}:00-04:00")


def send(demo, source, payload, when, device=None):
    return demo.engine.ingest(ATHLETE, [SourceEvent(event_id=f"{source}-{when}-{payload}", source=source, payload=payload,
                                                    observed_at=when, device=device or {})], as_of=when)


def jump(demo, inches, when, protocol="vertical-jump-v1", sleep=8, fatigue=2):
    send(demo, "daily_checkin", {"sleep_hours": sleep, "fatigue_1_to_10": fatigue}, when - timedelta(minutes=5))
    return send(demo, "performance_test", {"test": "vertical_jump", "inches": inches}, when, {"protocol": protocol})


def current(demo):
    return next(b for b in demo.development.blocks(ATHLETE) if b.spec.id == "vertical_power_1")


def sessions(demo, days):
    for d in days:
        demo.engine.store.add_record(ATHLETE, "task", at(f"2027-07-{d:02}T17:00"), "t",
                                     {"option_id": "planned_power_speed", "title": "x", "status": "done"})


def test_tired_jump_is_protective_today_but_not_a_training_verdict(demo):
    demo.apply("normal_readiness")
    plan = demo.apply("changing_conditions").plan
    assert any(s.id == "jump_drop_large" for s in plan.assessment.signals)
    block = current(demo)
    assert [t.value for t in block.response.set_aside] == [28]
    assert "Only 5 hours of sleep" in block.response.set_aside[0].reasons
    assert block.response.verdict != "declined"
    gap = next(g for g in demo.development.gaps(ATHLETE) if g.metric == JUMP)
    assert gap.current == 32 and "28 in is not used" in gap.unknown[-1]


def test_fair_retest_closes_the_loop(demo):
    for s in list(demo.scenarios)[:4]:  # up to the re-test; scenario 5 adds an asymmetry limit on purpose
        demo.apply(s)
    block = current(demo)
    assert block.status == "ready_for_review" and block.response.final
    assert (block.response.verdict, block.response.change) == ("improved", 1.5)
    assert "does not prove" in block.response.statement
    assert any("games" in c for c in block.response.confounders)
    entry = demo.development.decide(ATHLETE, block.id, "progress", "t")
    assert entry.next_block == "vertical_power_2"
    gap = next(g for g in demo.development.gaps(ATHLETE) if g.metric == JUMP)
    assert gap.suggestion.id == "vertical_power_2" and not gap.blockers
    with pytest.raises(NotAllowed, match="already closed"):
        demo.development.decide(ATHLETE, block.id, "retire", "t")
    demo.development.start(ATHLETE, "lateral_1_short", "t")
    plan = demo.engine.store.plan(ATHLETE)
    assert "planned_lateral_block" in {a.option_id for a in plan.actions}


@pytest.mark.parametrize("inches, verdict, decision", [
    (33.5, "improved", "progress"), (34.5, "improved", "retire"), (33.0, "no_clear_change", "modify"),
    (32.0, "no_clear_change", "modify"), (31.0, "no_clear_change", "modify"), (30.5, "declined", "modify")])
def test_change_must_exceed_measurement_error(demo, inches, verdict, decision):
    sessions(demo, [6, 9, 13])
    jump(demo, inches, at("2027-07-24T10:00"))
    block = current(demo)
    assert (block.response.verdict, block.advice.decision) == (verdict, decision)


@pytest.mark.parametrize("kw, why", [
    ({"sleep": 5}, "sleep"), ({"fatigue": 8}, "Fatigue"), ({"protocol": "vertical-jump-v2"}, "method"),
    ({"protocol": None}, "not recorded")])
def test_unfair_final_test_is_inconclusive(demo, kw, why):
    sessions(demo, [6, 9, 13])
    jump(demo, 36, at("2027-07-24T10:00"), **kw)
    r = current(demo).response
    assert r.verdict == "inconclusive" and not r.final
    assert why in " ".join(r.set_aside[-1].reasons)


def test_test_without_checkin_is_not_comparable(demo):
    send(demo, "performance_test", {"test": "vertical_jump", "inches": 36}, at("2027-07-24T10:00"), {"protocol": "vertical-jump-v1"})
    assert not demo.development.tests(ATHLETE)[-1].comparable


def test_low_adherence_is_inconclusive_however_big_the_change(demo):
    # 6 of 12 planned sessions: one of the seven seeded days is taken back
    demo.engine.store.add_record(ATHLETE, "task", at("2027-06-29T18:00"), "t",
                                 {"option_id": "planned_power_speed", "title": "x", "status": "open"})
    jump(demo, 38, at("2027-07-24T10:00"))
    block = current(demo)
    assert block.adherence.done == 6 and block.response.cause == "low_adherence"
    assert block.response.verdict == "inconclusive" and block.advice.decision == "modify"


def test_mid_block_result_cannot_stand_in_for_the_final_one(demo):
    sessions(demo, [6, 9, 13])
    jump(demo, 36, at("2027-07-05T10:00"))
    assert current(demo).response.verdict == "improved" and not current(demo).response.final
    demo.engine.ingest(ATHLETE, [], as_of=at("2027-07-24T10:00"))
    assert current(demo).response.cause == "no_fair_test"


def test_unrecorded_sessions_are_never_assumed_done(demo):
    demo.engine.ingest(ATHLETE, [], as_of=at("2027-07-24T10:00"))
    a = current(demo).adherence
    assert a.done == 7 and a.planned == 12 and a.done + a.held + a.unrecorded == 12


def test_athlete_can_be_more_cautious_but_not_less(demo):
    sessions(demo, [6, 9, 13])
    jump(demo, 32, at("2027-07-24T10:00"))
    block = current(demo)
    assert block.advice.options == ["modify", "retire"]
    with pytest.raises(NotAllowed):
        demo.development.decide(ATHLETE, block.id, "progress", "t")
    assert demo.development.decide(ATHLETE, block.id, "retire", "t").next_block is None


def test_only_stopping_is_allowed_before_the_end(demo):
    demo.apply("normal_readiness")
    block = current(demo)
    with pytest.raises(NotAllowed):
        demo.development.decide(ATHLETE, block.id, "progress", "t")
    demo.development.decide(ATHLETE, block.id, "retire", "t")
    assert current(demo).status == "closed"
    assert "planned_power_speed" not in {a.option_id for a in demo.engine.store.plan(ATHLETE).actions}


def test_new_block_waits_for_season_and_open_block(demo):
    with pytest.raises(NotAllowed, match="still running.*next game"):
        demo.development.start(ATHLETE, "acceleration_2", "t")


@pytest.mark.parametrize("scenario", ["normal_readiness", "changing_conditions", "schedule_change"])
def test_a_block_never_changes_the_daily_limits(scenario):
    with_block, without = build(), build()
    without.development.decide(ATHLETE, current(without).id, "retire", "t")
    a, b = with_block.apply(scenario).plan, without.apply(scenario).plan
    assert a.assessment == b.assessment
    assert a.load_used <= a.assessment.max_load


def test_dispute_flags_but_keeps_the_reading(demo):
    demo.apply("changing_conditions")
    before = demo.engine.store.observations(ATHLETE)
    plan = demo.engine.store.plan(ATHLETE)
    last = [t for t in demo.development.tests(ATHLETE) if t.metric == JUMP][-1]
    demo.engine.store.add_record(ATHLETE, "dispute", plan.as_of, "t", {"event_id": last.event_id, "metric": JUMP, "open": True})
    flagged = [t for t in demo.development.tests(ATHLETE) if t.metric == JUMP][-1]
    assert "looks wrong" in flagged.reasons[-1]
    assert demo.engine.store.observations(ATHLETE) == before
    assert demo.engine.reevaluate(ATHLETE).plan.assessment == plan.assessment  # a dispute cannot loosen today's limits


def test_past_blocks_were_judged_by_the_same_rules(demo):
    by_id = {e.block_id.split(":")[0]: e for e in demo.development.learning(ATHLETE)}
    assert by_id["acceleration_1"].response.verdict == "improved"
    assert by_id["lateral_1"].response.cause == "low_adherence"
    assert demo.development.not_measured(ATHLETE) == ["Finishing ability"]


def test_season_follows_the_schedule_and_the_athlete(demo):
    assert demo.development.season(ATHLETE).mode == "in_season"
    demo.apply("retest_fair")
    assert demo.development.season(ATHLETE).mode == "postseason"
    demo.engine.store.add_record(ATHLETE, "season", at("2027-07-24T10:00"), "t", {"mode": "unavailable"})
    assert demo.development.season(ATHLETE).set_by == "athlete"
    assert all("unavailable" in " ".join(g.blockers) for g in demo.development.gaps(ATHLETE))
