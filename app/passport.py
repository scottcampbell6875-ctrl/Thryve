"""Athlete Passport and Stadium.

The Passport shows every fact with how far it can be trusted. Stadium turns evidence into achievements,
which go under review if that evidence is disputed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from .development import Development
from .errors import NotAllowed, NotFound
from .models import Strict
from .onboarding import details as profile_details

Verification = Literal["self_entered", "imported", "device_generated", "test_admin_verified", "system_derived", "externally_verified"]
DEVICES = {"pressure_wearable", "camera_biomechanics"}
SELF_REPORTED = {"daily_checkin", "nutrition_log", "mental_checkin", "training_log"}


class PassportFact(Strict):
    label: str
    value: Any
    unit: str = ""
    verification: Verification
    source: str
    observed_at: datetime | None = None
    event_id: str | None = None
    metric: str | None = None
    disputed: bool = False
    private: bool = False


class Achievement(Strict):
    id: str
    title: str
    detail: str
    issuer: str
    evidence: str
    verification: Verification
    awarded_at: datetime
    status: Literal["valid", "under_review", "withdrawn"]
    visibility: Literal["private", "family"]


class Passport(Strict):
    name: str
    facts: list[PassportFact]
    achievements: list[Achievement]


def verification(source: str, device: dict[str, Any]) -> Verification:
    if device.get("submitted_by"):  # set by the server for anything typed into the app
        return "self_entered"
    if device.get("verified_by"):
        return "test_admin_verified"
    if source in DEVICES:
        return "device_generated"
    return "self_entered" if source in SELF_REPORTED else "imported"


class PassportService:
    def __init__(self, development: Development, private: set[str]):
        self.development = development
        self.store = development.store
        self.private = private

    def view(self, athlete_id: str) -> Passport:
        athlete, now = self.store.athlete(athlete_id)
        policy = self.development.engine.policy
        disputed = self.development.disputed(athlete_id)
        me = profile_details(self.store, athlete_id)  # includes edits made in setup and on the Profile page
        facts = [
            PassportFact(label="Age", value=me.age, verification="self_entered", source="profile"),
            PassportFact(label="Sport", value=f"{me.sport}, {me.position.lower()}", verification="self_entered", source="profile"),
            PassportFact(label="Height", value=f"{me.height_in // 12} ft {me.height_in % 12} in", verification="self_entered", source="profile"),
            PassportFact(label="Weight", value=me.weight_lb, unit="lb", verification="self_entered", source="profile"),
        ]
        latest = {}
        for o in self.store.observations(athlete_id):
            if o.observed_at <= now and o.metric not in ("games", "planned_session") and o.quality == "good":
                if o.metric not in latest or o.observed_at >= latest[o.metric].observed_at:
                    latest[o.metric] = o
        for name, spec in policy.metrics.items():
            if o := latest.get(name):
                facts.append(PassportFact(
                    label=spec.label, value=o.value, unit=spec.unit, verification=verification(o.source, o.device), source=o.source,
                    observed_at=o.observed_at, event_id=o.event_id, metric=name, disputed=(o.event_id, name) in disputed,
                    private=name in self.private))
        change = self.development.engine.snapshot(athlete_id).readings.get("vertical_jump_change_pct")
        if change:
            facts.append(PassportFact(label=change.label, value=change.value, unit=change.unit, verification="system_derived", source="thryve"))
        return Passport(name=athlete.display_name, facts=facts, achievements=self.achievements(athlete_id))

    # Stadium -----------------------------------------------------------------------------

    def achievements(self, athlete_id: str) -> list[Achievement]:
        """Calculated from evidence, newest first. Records only hold the athlete's own choices."""
        dev = self.development
        now = self.store.clock(athlete_id)
        choices: dict[str, dict] = {}
        for r in self.store.records(athlete_id, "achievement"):
            choices[r.body["id"]] = {**choices.get(r.body["id"], {}), **r.body}
        disputed = dev.disputed(athlete_id)
        found: list[Achievement] = []

        def add(key: str, title: str, detail: str, evidence: str, at: datetime, tests=(), proof: Verification = "system_derived"):
            choice = choices.get(key, {})
            review = any((t.event_id, t.metric) in disputed for t in tests)
            found.append(Achievement(
                id=key, title=title, detail=detail, issuer="Thryve", evidence=evidence, awarded_at=at, verification=proof,
                status="withdrawn" if choice.get("withdrawn") else "under_review" if review else "valid",
                visibility=choice.get("visibility", "private")))

        # A dispute marks a test as not comparable, so judge the tests without that one reason here.
        fair: dict[str, Any] = {}
        for t in dev.tests(athlete_id):
            if t.metric not in fair and (t.comparable or ((t.event_id, t.metric) in disputed and len(t.reasons) == 1)):
                fair[t.metric] = t
        if len(fair) == len(dev.policy.protocols):
            firsts = sorted(fair.values(), key=lambda t: t.observed_at)
            checked = all(t.verified_by for t in firsts)
            add("full_baseline", "Full baseline", "A fair first result in every test.", f"{len(firsts)} tests, same methods every time",
                firsts[-1].observed_at, firsts, "test_admin_verified" if checked else "self_entered")
        for entry in dev.learning(athlete_id):
            share = entry.done / entry.planned if entry.planned else 0
            if share >= 0.75 and entry.response.final:
                add(f"finished:{entry.block_id}", "Finished what you planned", entry.title,
                    f"{entry.done} of {entry.planned} planned sessions recorded", entry.decided_at, proof="self_entered")
            r = entry.response
            if r.verdict == "improved" and r.final:
                add(f"change:{entry.block_id}", "A clear change", f"{r.after.title}: {r.before.value:g} to {r.after.value:g} {entry.unit}",
                    "Larger than the test's own variation", entry.decided_at, [r.before, r.after],
                    "test_admin_verified" if r.before.verified_by and r.after.verified_by else "self_entered")
        for plan_day in sorted({r.at.date() for r in self.store.records(athlete_id, "task") if self._recovered(athlete_id, r, now)}):
            first = next(r for r in self.store.records(athlete_id, "task") if r.at.date() == plan_day and self._recovered(athlete_id, r, now))
            add(f"recovery:{plan_day}", "Chose recovery", "Followed the recovery plan on a day that needed it.", first.body["title"],
                first.at, proof="self_entered")
        return sorted(found, key=lambda a: a.awarded_at, reverse=True)

    def _recovered(self, athlete_id: str, record, now: datetime) -> bool:
        if record.at > now or record.body["status"] != "done" or not record.body.get("plan_version"):
            return False
        plan = self.store.plan(athlete_id, record.body["plan_version"])
        action = next((a for a in plan.actions if a.id == record.body["action_id"]), None)
        return bool(action and plan.assessment.band == "protect" and "recovery" in action.tags)

    def choose(self, athlete_id: str, achievement_id: str, actor: str, **choice: Any) -> list[Achievement]:
        with self.store.transaction():
            current = next((a for a in self.achievements(athlete_id) if a.id == achievement_id), None)
            if current is None:
                raise NotFound("Achievement not found")
            if choice.get("visibility") == "family" and current.status != "valid":
                raise NotAllowed("Only a valid achievement can be shared.")
            clock = self.store.clock(athlete_id)
            self.store.add_record(athlete_id, "achievement", clock, actor, {"id": achievement_id, **choice})
            return self.achievements(athlete_id)
