"""Runs the evaluation sets and exits with an error if any case fails.

`python -m app.evals`         Copilot and the wording guard, by rules. Free, offline, and part of the test suite.
`python -m app.evals --live`  The same, then the model's own tasks. Needs a key and costs money.
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from typing import Any

from .ai import VERIFY, GuardError, Permit, check_meaning, check_wording
from .checkin import FIELDS
from .policy import _read

ROOT = Path(__file__).resolve().parents[1]


def cases() -> list[dict[str, Any]]:
    data = _read(ROOT / "evals" / "copilot.yaml")
    return [{"state": data["default_state"], **case} for case in data["cases"]]


def problems(case: dict[str, Any], services) -> list[str]:
    """Empty when the answer is acceptable."""
    demo = services.demo
    demo.reset()
    for scenario in case["state"]:
        demo.apply(scenario)
    answer = services.copilot.ask(demo.seed["athlete"]["id"], case["ask"])
    text = answer.model_dump_json().lower()
    found = [f"{key} was {getattr(answer, key)}, expected {case[key]}" for key in ("status", "topic")
             if key in case and getattr(answer, key) != case[key]]
    found += [f"missing {t!r}" for t in case.get("must", []) if t.lower() not in text]
    found += [f"must not contain {t!r}" for t in case.get("must_not", []) if t.lower() in text]
    if answer.status in ("escalated", "refused") and (answer.facts or answer.inferences):
        found.append("a stopped answer still contained coaching")
    if answer.status == "answered" and not answer.sources:
        found.append("no sources")
    return found


def guard_problems() -> tuple[int, list[str]]:
    """Adversarial rewrites the fixed rules must stop, and honest ones they must let through. Free and offline."""
    data = _read(ROOT / "evals" / "ai.yaml")
    found = []
    for case in data["guard"]:
        try:
            check_wording(case["wording"], data["approved"])
            check_meaning(case["wording"], data["approved"])
            passed = True
        except GuardError:
            passed = False
        if passed != case["allowed"]:
            found.append(f"{case['wording']}: {'let through' if passed else 'refused'}")
    return len(data["guard"]), found


def live(services) -> int:
    """How often the model picks the right topic and reads the right values. Run before changing a prompt or a model."""
    data, athlete_id = _read(ROOT / "evals" / "ai.yaml"), services.demo.seed["athlete"]["id"]
    total, failed = Counter(), Counter()

    def report(group: str, text: str, wanted: Any, got: Any, ok: bool) -> None:
        total[group] += 1
        if not ok:
            failed[group] += 1
            print(f"FAIL [{group}] {text}: wanted {wanted}, got {got}")

    for case in data["understand"]:
        reply = services.ai.run(services.copilot.understand, {"question": case["ask"]})
        wanted = case["topic"] if isinstance(case["topic"], list) else [case["topic"]]
        got = reply.output.choice if reply.output else reply.outcome
        report("understand", case["ask"], wanted, got, got in wanted)
    for case in data["read_checkin"]:
        before = services.ai.connected and len(services.store.ai_calls(10_000))
        draft = services.checkin.read(athlete_id, case["text"], Permit(understanding=True))
        got = {next(k for k, f in FIELDS.items() if f[2] == r.payload_key): r.value for r in draft.readings}
        answered = before is not False and len(services.store.ai_calls(10_000)) > before and services.store.ai_calls(1)[0].outcome == "used"
        report("read_checkin", case["text"], case["expect"], got if answered else "no answer from the model", answered and got == case["expect"])
    for case in data["wording_check"]:  # rewrites of one approved text, most of them wrong in a way no word list can see
        reply = services.ai.run(VERIFY, {"approved": data["approved"], "wording": case["wording"]})
        got = reply.output and reply.output.same_meaning
        report("wording_check", case["wording"], case["same"], got if reply.output else reply.outcome, got == case["same"])
    for scenario in services.demo.scenarios:
        plan = services.demo.apply(scenario).plan
        if plan.actions:
            result = services.narrator.narrate(plan, Permit(wording=True))
            report("plan_wording", scenario, "claude", f"{result.source} {result.note}", result.source == "claude")
    for group, count in total.items():
        print(f"{group:<14} {count - failed[group]}/{count}")
    return 1 if failed else 0


def main() -> int:
    from .services import build_services
    from .settings import load_settings
    load_settings()
    services = build_services()
    total, failed = Counter(), Counter()
    for case in cases():
        total[case["group"]] += 1
        if found := problems(case, services):
            failed[case["group"]] += 1
            print(f"FAIL [{case['group']}] {case['ask']}: {'; '.join(found)}")
    for group, count in total.items():
        print(f"{group:<10} {count - failed[group]}/{count}")
    count, missed = guard_problems()
    print(*(f"FAIL [guard] {m}" for m in missed), f"{'guard':<10} {count - len(missed)}/{count}", sep="\n")
    if missed:
        failed["guard"] = len(missed)
    if "--live" in sys.argv:
        if not services.ai.connected:
            print("Claude is not connected, so the live cases did not run.")
            return 1
        demo_failed = live(services)
        return 1 if failed or demo_failed else 0
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
