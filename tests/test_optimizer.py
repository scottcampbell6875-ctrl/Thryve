"""The optimizer: proven best combinations, CP-SAT agreement and the trade-off view."""
import itertools
import json
from datetime import timedelta

import pytest
from conftest import ATHLETE
from fastapi.testclient import TestClient
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app import optimizer as opt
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


# ---- Optimizer ------------------------------------------------------------------------------------------

def brute_force(problem):
    best = float("-inf")
    for picks in itertools.product(*[[None, *row] for row in problem.needs]):
        used, have, ok, value = 0, problem.provided, True, 0.0
        for c in picks:
            if c is None:
                continue
            if not c.requires <= have:
                ok = False
                break
            used += c.load
            have = have | c.provides
            value += c.value
        if ok and used <= problem.budget:
            best = max(best, value)
    return round(best, 6)


@st.composite
def problems(draw):
    needs = []
    for i in range(draw(st.integers(1, 5))):
        row = []
        for k in range(draw(st.integers(0, 3))):
            needs_fuel = draw(st.booleans()) and i > 0
            row.append(opt.Candidate(need=i, option_id=f"o{i}{k}", rank=k, load=draw(st.sampled_from([0, 40, 100, 180, 270, 315])),
                                     value=round(draw(st.floats(-2, 20, allow_nan=False)), 3), requires=frozenset({"fueled"} if needs_fuel else ()),
                                     provides=frozenset({"fueled"} if draw(st.booleans()) else ())))
        needs.append(row)
    return opt.Problem(needs=needs, budget=draw(st.sampled_from([0, 120, 240, 300, 500])))


@FAST
@given(problems())
def test_the_optimizer_finds_the_best_combination(problem):
    best, greedy = opt.solve(problem), opt.greedy(problem)
    assert best.objective == pytest.approx(brute_force(problem))
    assert best.objective >= greedy.objective - 1e-9
    assert best.used <= problem.budget
    have = problem.provided
    for c in best.picks:
        if c:
            assert c.requires <= have
            have |= c.provides


@pytest.mark.skipif(not opt.cpsat_available(), reason="OR-Tools is optional")
@settings(max_examples=25, deadline=None)
@given(problems())
def test_cp_sat_agrees_with_the_built_in_solver(problem):
    exact, cpsat = opt.solve(problem), opt.solve_cpsat(problem)
    assert cpsat.objective == pytest.approx(exact.objective, abs=1e-3)
    assert [c and c.option_id for c in cpsat.picks] == [c and c.option_id for c in exact.picks]


def test_the_reviews_example_where_one_need_at_a_time_loses():
    """Performance A alone uses the whole budget; B and skill work C together are worth more."""
    problem = opt.Problem(needs=[
        [opt.Candidate(0, "performance_a", 0, 300, 70.0), opt.Candidate(0, "performance_b", 1, 150, 60.0)],
        [opt.Candidate(1, "skill_c", 0, 150, 55.0)]], budget=300)
    greedy, best = opt.greedy(problem), opt.solve(problem)
    assert (greedy.objective, [c and c.option_id for c in greedy.picks]) == (70.0, ["performance_a", None])
    assert (best.objective, [c.option_id for c in best.picks]) == (115.0, ["performance_b", "skill_c"])


def test_every_scenario_plan_is_proven_optimal_and_explains_its_values(s):
    for name in s.demo.scenarios:
        plan = s.demo.apply(name).plan
        o = plan.optimization
        assert o.proven_optimal and o.objective >= o.greedy_objective and o.used <= o.budget
        assert all(v.total == pytest.approx(v.benefit + v.goal - v.load_cost - v.uncertainty, abs=0.01) for v in o.options)
        assert {v.option_id for v in o.options if v.chosen} <= {a.option_id for a in plan.actions} | {
            d.chosen for d in plan.decisions if d.chosen}


def test_what_if_shows_the_trade_off_under_another_budget(s, app):
    s = app.state.services
    s.demo.apply("normal_readiness")
    client = signed_in(app, "athlete")
    today = client.get(f"/api/athletes/{ATHLETE}/optimizer").json()
    assert today["optimal"] >= today["greedy"] and today["budget"] == 500
    tight = client.get(f"/api/athletes/{ATHLETE}/optimizer", params={"budget": 120}).json()
    assert tight["optimal"] >= tight["greedy"] and tight["optimal"] <= today["optimal"]
    assert signed_in(app, "guardian").get(f"/api/athletes/{ATHLETE}/optimizer").status_code == 403


def test_the_open_blocks_session_is_not_traded_away_for_a_rounding_gain(demo):
    for name in list(demo.scenarios)[:4]:
        demo.apply(name)
    block = next(b for b in demo.development.blocks(ATHLETE) if b.status == "ready_for_review")
    demo.development.decide(ATHLETE, block.id, "progress", "t")
    demo.development.start(ATHLETE, "lateral_1_short", "t")
    plan = demo.engine.store.plan(ATHLETE)
    assert "planned_lateral_block" in {a.option_id for a in plan.actions}


def test_a_guardian_never_sees_the_value_breakdown(app):
    signed_in(app, "athlete").post("/api/demo/scenarios/changing_conditions")
    plan = signed_in(app, "guardian").get(f"/api/athletes/{ATHLETE}/plans/latest").json()
    assert plan["optimization"] is None and "composure" not in json.dumps(plan).lower()
