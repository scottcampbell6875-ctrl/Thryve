"""Simulated data only. Turns scenario files into ordinary source events and athlete actions."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from .development import Development, load_development
from .engine import SYSTEM, Engine, IngestResult
from .goals import Goal, Goals
from .models import Athlete, Person, SourceEvent


class Demo:
    def __init__(self, engine: Engine, folder: Path, development: Development | None = None):
        self.engine = engine
        self.development = development or Development(engine, load_development(folder.parent / "policies", engine.policy))
        self.history = json.loads((folder / "history.json").read_text(encoding="utf-8"))
        self.people = json.loads((folder / "people.json").read_text(encoding="utf-8"))
        self.seed = json.loads((folder / "athlete.json").read_text(encoding="utf-8"))
        files = [json.loads(p.read_text(encoding="utf-8")) for p in folder.glob("[0-9]*.json")]
        self.scenarios = {s["id"]: s for s in sorted(files, key=lambda s: s["order"])}

    def reset(self) -> IngestResult:
        athlete = Athlete(**self.seed["athlete"])
        clock = datetime.fromisoformat(self.seed["clock"])
        store = self.engine.store
        with store.transaction():  # including the wipe, so no request ever sees an empty database
            store.wipe()
            self.engine.register(athlete, clock)
            for row in self.people["people"]:
                store.save_person(Person(**row))
            for row in self.people["consents"]:
                store.add_record(athlete.id, "consent", clock, row["actor"], {k: row[k] for k in ("purpose", "role", "granted")})
            for row in self.people.get("devices", []):  # the demo athlete's registered devices
                store.add_record(athlete.id, "device", clock, "person-athlete", {**row, "active": True})
            if os.getenv("THRYVE_DEMO_AI") == "on":  # for these invented people only; a real product must always ask
                for person in self.people["people"]:
                    for purpose in ("ai_understanding", "ai_wording") if person["role"] != "reviewer" else ():
                        store.add_record(athlete.id, "consent", clock, person["id"], {"purpose": purpose, "role": person["role"], "granted": True})
            self.engine.load_history(athlete.id, self._events("history", self.history["events"], clock))
            goals = Goals(self.development)
            for row in self.history["goals"]:
                goals.save(athlete.id, Goal(**row), "person-athlete", at=datetime.fromisoformat(self.history["steps"][0]["at"]))
            self._steps(athlete.id, self.history["steps"])
            return self.engine.ingest(athlete.id, self._events("seed", self.seed["events"], clock))

    def apply(self, scenario_id: str) -> IngestResult:
        scenario = self.scenarios[scenario_id]
        athlete_id = self.seed["athlete"]["id"]
        clock = self.engine.store.clock(athlete_id)
        step = scenario["clock"]
        now = datetime.fromisoformat(step["at"]) if "at" in step else clock + timedelta(hours=step["advance_hours"])
        with self.engine.store.transaction():
            result = self.engine.ingest(athlete_id, self._events(scenario_id, scenario["events"], now), as_of=now)
            self._steps(athlete_id, scenario.get("steps", []))
        return result

    def advance(self, hours: int) -> IngestResult:
        """Lets simulated time pass, the way a scheduler would in production."""
        athlete_id, store = self.seed["athlete"]["id"], self.engine.store
        with store.transaction():
            now = store.athlete(athlete_id)[1] + timedelta(hours=hours)
            before = store.plan(athlete_id).version
            self.engine.tick(now)
            if store.athlete(athlete_id)[1] < now:  # nothing was due, so the plan still stands
                store.set_clock(athlete_id, now)
            plan = store.plan(athlete_id)
            return IngestResult(events=[], plan_changed=plan.version != before, plan=plan)

    def hour_passes(self) -> bool:
        """One step of Play. False when it has to stop: the athlete is gone or coaching was switched off."""
        athlete_id = self.seed["athlete"]["id"]
        with self.engine.store.transaction():
            if athlete_id not in self.engine.store.athletes() or not self.engine.access.consented(athlete_id, "coaching"):
                return False
            self.advance(1)
            return True

    def _steps(self, athlete_id: str, steps: list[dict]) -> None:
        """Past athlete actions, replayed through the same rules the app uses."""
        for step in steps:
            at = datetime.fromisoformat(step["at"]) if "at" in step else None
            if step["do"] == "start":
                self.development.start(athlete_id, step["spec"], "person-athlete", at)
            elif step["do"] == "decide":
                self.development.decide(athlete_id, step["block"], step["decision"], "person-athlete", at)
            elif step["do"] == "session":
                for day in step["days"]:
                    self.engine.store.add_record(athlete_id, "task", datetime.fromisoformat(f"{day}T17:00:00-04:00"), "person-athlete",
                                                 {"option_id": step["option"], "title": step["title"], "status": "done"})

    @staticmethod
    def _events(prefix: str, rows: list[dict], now: datetime) -> list[SourceEvent]:
        return [SourceEvent(event_id=f"{SYSTEM}{prefix}:{now.isoformat()}:{i}", source=r["source"], payload=r["payload"],
                            device=r.get("device", {}),
                            observed_at=datetime.fromisoformat(r["at"]) if "at" in r else now - timedelta(minutes=r["minutes_ago"]))
                for i, r in enumerate(rows)]
