"""Mutation testing for the safety-critical code.

Each mutant breaks one line the way a real bug would, in a scratch copy, and runs the tests that cover it.
A mutant that survives means a bug of that shape could ship unnoticed.

    python tools/mutate.py            run every mutant, four at a time
    python tools/mutate.py --list     show the mutants

The list is limited to lines that guard safety, privacy or integrity. General tools take hours here.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COPY = ("app", "policies", "tests", "scenarios", "knowledge", "evals", "web")

# (file, original text, mutated text, tests to run, what a surviving mutant would mean)
MUTANTS = [
    ("app/coordinator.py", "if option.rpe > a.max_rpe:", "if option.rpe > a.max_rpe + 1:",
     "tests/test_engine.py tests/test_release1.py tests/test_properties.py tests/test_optimizer.py", "effort over the cap is allowed"),
    ("app/coordinator.py", "if option.load and self.load_used + option.load > a.max_load:",
     "if option.load and self.load_used + option.load > a.max_load + 100:",
     "tests/test_engine.py tests/test_release1.py tests/test_properties.py tests/test_optimizer.py", "the shared budget can be overrun"),
    ("app/coordinator.py", "if option.per_week is not None and len(done) >= option.per_week:",
     "if option.per_week is not None and len(done) > option.per_week:", "tests/test_blocks_clock_and_model_calls.py", "a block runs too often"),
    ("app/coordinator.py", "if hit := [TAG_WORDS.get(t, t) for t in limit.block_tags if t in option.marks]:",
     "if hit := [TAG_WORDS.get(t, t) for t in limit.block_tags if t in option.tags]:",
     "tests/test_engine.py tests/test_intelligence.py tests/test_release1.py", "a limit on an activity class is ignored"),
    ("app/profile.py", "elif trust(o) > trust(current):", "elif trust(o) < trust(current):",
     "tests/test_final_check_and_trust.py", "a self-entered reading overwrites a verified one"),
    ("app/adapters.py", "MIN_SIGNAL_QUALITY = 0.7", "MIN_SIGNAL_QUALITY = 0.0",
     "tests/test_engine.py tests/test_edge_cases.py", "a low-quality signal is used"),
    ("app/fusion.py", "    if group.safety_critical:", "    if False:",
     "tests/test_state_and_fusion.py", "a safety warning is averaged away"),
    ("app/optimizer.py", "if used + c.load <= problem.budget and c.requires <= have:", "if c.requires <= have:",
     "tests/test_optimizer.py", "the optimizer ignores the budget"),
    ("app/optimizer.py", "problem.budget and c.requires <= have:", "problem.budget:",
     "tests/test_optimizer.py", "the optimizer ignores prerequisites"),
    ("app/events.py", "if self.store.was_handled(name, event.athlete_id, event.event_id):", "if False:",
     "tests/test_events.py", "an event is handled twice"),
    ("app/services.py", "        if expected != current:", "        if False:",
     "tests/test_events.py tests/test_identity_order_and_consent.py", "a write based on an old state is accepted"),
    ("app/state.py", 'exclude={"revision", "evaluated_at", "as_of"}', 'exclude={"revision", "evaluated_at", "as_of", "competition", "valid_until"}',
     "tests/test_identity_order_and_consent.py", "time passing leaves the state revision unchanged"),
    ("app/assessment.py", "        if c.status != \"unresolved\" or group is None or group.while_unresolved is None:",
     "        if True:", "tests/test_identity_order_and_consent.py tests/test_state_and_fusion.py", "a conflict's warning never reaches the limits"),
    ("policies/signals.yaml", "when: {metric: camera_asymmetry_pct, op: gte, value: 15}", "when: {metric: camera_asymmetry_pct, op: gte, value: 150}",
     "tests/test_identity_order_and_consent.py", "a camera warning alone does nothing"),
    ("app/store.py", "if self._all(\"SELECT 1 FROM domain_events WHERE athlete_id=? AND key=?\", athlete_id, key):",
     "if self._all(\"SELECT 1 FROM domain_events WHERE key=?\", key):", "tests/test_identity_order_and_consent.py", "one athlete's events swallow another's"),
    ("app/events.py", "                if status == \"dead\":\n                    if ordered:\n                        blocked.add(athlete_id)",
     "                if status == \"dead\":\n                    if False:\n                        blocked.add(athlete_id)", "tests/test_identity_order_and_consent.py", "a later event overtakes a dead letter"),
    ("app/engine.py", "            if self.sessions and history else None", "            if self.sessions else None",
     "tests/test_identity_order_and_consent.py", "the block runs without development consent"),
    ("app/engine.py", "            development = self.development_from(development) if development and self.development_from else None",
     "            development = None", "tests/test_identity_order_and_consent.py", "replay uses today's prescriptions"),
    ("app/optimizer.py", "            if combination(picks) not in problem.forbidden:", "            if True:",
     "tests/test_identity_order_and_consent.py tests/test_optimizer.py", "a combination the timeline cannot hold is chosen again"),
    ("app/integrations.py", "if abs(self._clock() - stamp) > WINDOW_SECONDS:", "if False:",
     "tests/test_security.py", "an old signed request can be replayed"),
    ("app/integrations.py", "if not hmac.compare_digest(expected.encode(), signature.encode()):", "if False:",
     "tests/test_security.py", "any signature is accepted"),
    ("app/state.py", "gain = var / (var + r)", "gain = 1.0",
     "tests/test_state_and_fusion.py", "one test result replaces the ability estimate"),
    ("app/guard.py", "urlsplit(origin).netloc != headers.get(\"host\")", "urlsplit(origin).netloc == headers.get(\"host\")",
     "tests/test_api.py tests/test_edge_cases.py", "another site can make changes"),
    ("app/access.py", "elif person.role not in roles:", "elif False:",
     "tests/test_access.py", "a role does what it may not"),
]


def run(mutant: tuple, workdir: Path) -> tuple[str, bool, float]:
    path, old, new, tests, meaning = mutant
    target = workdir / path
    text = target.read_text(encoding="utf-8")
    if text.count(old) != 1:
        return meaning, False, -1.0  # the code moved: the mutant must be updated
    began = time.perf_counter()
    target.write_text(text.replace(old, new), encoding="utf-8")
    try:
        result = subprocess.run([sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *tests.split()],
                                cwd=workdir, capture_output=True, text=True, timeout=900,
                                env={**__import__("os").environ, "THRYVE_RATE_LIMIT": "off"})
        killed = result.returncode != 0
    finally:
        target.write_text(text, encoding="utf-8")
    return meaning, killed, time.perf_counter() - began


def main() -> int:
    if "--list" in sys.argv:
        for path, old, _, _, meaning in MUTANTS:
            print(f"{path}: {meaning}")
        return 0
    workers = 4
    with tempfile.TemporaryDirectory() as scratch:
        dirs = []
        for i in range(workers):
            d = Path(scratch) / f"w{i}"
            for name in COPY:
                shutil.copytree(ROOT / name, d / name, ignore=shutil.ignore_patterns("__pycache__"))
            dirs.append(d)
        jobs = [(m, dirs[i % workers]) for i, m in enumerate(MUTANTS)]
        # one worker directory per thread at a time, so two mutants never share a copy
        groups = [[j for j in jobs if j[1] == d] for d in dirs]
        with ThreadPoolExecutor(workers) as pool:
            results = [r for batch in pool.map(lambda g: [run(m, d) for m, d in g], groups) for r in batch]
    killed = sum(k for _, k, s in results if s >= 0)
    for meaning, k, seconds in results:
        status = "stale" if seconds < 0 else "killed" if k else "SURVIVED"
        print(f"{status:9} {seconds:6.1f}s  {meaning}")
    print(f"\nMutation score: {killed} of {len(results)} killed ({killed / len(results):.0%}).")
    return 0 if killed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
