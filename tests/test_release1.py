"""The assessment scenarios must still give the saved golden plans."""
import json

import pytest
from conftest import ATHLETE, ROOT, build

from app.coordinator import NOT_APPLICABLE

SAVED = json.loads((ROOT / "tests" / "golden" / "release1_plans.json").read_text(encoding="utf-8"))


def comparable(plan, saved):
    """Ignores the rule version, options that do not apply, and parts added since, so the engine may grow."""
    plan = {k: v for k, v in plan.items() if k in saved and k not in ("policy_version", "content_hash")}
    plan["assessment"] = {k: v for k, v in plan["assessment"].items() if k in saved["assessment"]}
    keys = {k for a in saved["actions"] for k in a}
    plan["actions"] = [{k: v for k, v in a.items() if k in keys} for a in plan["actions"]]
    plan["decisions"] = [{**d, "rejected": [r for r in d["rejected"] if r["reasons"] != [NOT_APPLICABLE]]} for d in plan["decisions"]]
    return plan


@pytest.mark.parametrize("name", SAVED)
def test_plan_is_unchanged(name):
    demo = build()
    plan = demo.engine.store.plan(ATHLETE) if name == "seed" else demo.apply(name).plan
    assert comparable(plan.model_dump(mode="json"), SAVED[name]) == comparable(SAVED[name], SAVED[name])
    assert not plan.validation.fallback
