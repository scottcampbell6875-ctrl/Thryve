"""Builds every service once, from policy files."""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import ai
from .access import Access, Sessions, private_metrics
from .actions import Advisor
from .ai import AI, Permit
from .brief import Briefs
from .checkin import CheckinReader
from .coaches import CoachRegistry
from .copilot import Article, Copilot, load_copilot, load_knowledge
from .demo import Demo
from .development import Development, load_development
from .engine import Engine
from .events import NOTIFY, EventBus, notify
from .goals import Goals
from .integrations import Integrations
from .sessions import Workouts, load_library
from .journeys import JourneySpec, load_journeys
from .models import Person
from .narrator import Narrator
from .passport import PassportService
from .policy import load_policy
from .scheduler import Scheduler
from .settings import demo_mode
from .profile import build_snapshot
from .state import AthleteState, build_state, finished_loads
from .store import Store, VersionConflict

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Services:
    engine: Engine
    development: Development
    goals: Goals
    advisor: Advisor
    journeys: list[JourneySpec]
    passport: PassportService
    copilot: Copilot
    knowledge: list[Article]
    access: Access
    sessions: Sessions
    narrator: Narrator
    briefs: Briefs
    checkin: CheckinReader
    demo: Demo
    scheduler: Scheduler
    events: EventBus
    integrations: Integrations
    workouts: Workouts
    demo_mode: bool

    @property
    def store(self) -> Store:
        return self.engine.store

    @property
    def ai(self) -> AI:
        return self.narrator.ai

    def permit(self, person: Person, athlete_id: str) -> Permit:
        """Only the athlete's own requests can use a model. A guardian's copy is filtered and always uses the template."""
        mine = person.role == "athlete"
        details = {"ai.wording": "Finished text, without name or private signals", "ai.understanding": "Typed words, without name or contact details"}

        purposes = {"ai.wording": "ai_wording", "ai.understanding": "ai_understanding"}

        def sent(action: str) -> bool:
            """Asked right before each outbound call, inside one transaction: consent as it stands now, then the limit."""
            with self.store.transaction():
                if not mine or not self.access.consented(athlete_id, purposes[action]):
                    return False
                if self.store.ai_sent_since(athlete_id, datetime.now(timezone.utc) - timedelta(days=1)) >= ai.ATHLETE_LIMIT:
                    return False
                self.store.add_audit(athlete_id, person.id, person.role, action, True, details[action])
            return True

        return Permit(wording=mine and self.access.consented(athlete_id, "ai_wording"),
                      understanding=mine and self.access.consented(athlete_id, "ai_understanding"),
                      sent=sent)

    def athlete_state(self, athlete_id: str) -> AthleteState:
        athlete, clock = self.store.athlete(athlete_id)
        log, records = self.store.observations(athlete_id), self.store.records(athlete_id)
        snapshot = build_snapshot(athlete, log, clock, self.engine.policy)
        usual_loads = {o.id: o.load for c in self.engine.coaches.all() for n in c.spec.needs for o in n.options if o.load}
        loads = finished_loads(records, lambda v: self.store.plan(athlete_id, v), clock, usual_loads)
        # Test history is development data: without that consent it is not used to estimate ability.
        tests = self.development.tests(athlete_id) if self.access.consented(athlete_id, "development") else []
        return build_state(snapshot, log, records, self.engine.policy, tests, loads, event_sequence=self.store.last_event(athlete_id))

    def check_revision(self, athlete_id: str, if_match: str | None) -> None:
        """Optimistic concurrency. Call inside the writing transaction with the caller's If-Match. Refused when the
        athlete's state has changed, whether from new data or from time passing.
        """
        if if_match is None or if_match.strip() == "*":
            return
        expected = if_match.strip().removeprefix("W/").strip('"')
        current = self.athlete_state(athlete_id).revision
        if expected != current:
            raise VersionConflict(expected, current)

    def forget_text(self) -> None:
        self.narrator.forget()
        self.briefs.forget()


def build_services(database: str | None = None, narrator: Narrator | None = None) -> Services:
    policies = ROOT / "policies"
    policy = load_policy(policies)
    engine = Engine(Store(database or os.getenv("THRYVE_DB", ":memory:")), policy, CoachRegistry.from_folder(policies / "coaches", policy))
    development = Development(engine, load_development(policies, policy))
    goals = Goals(development)
    advisor = Advisor(development, goals)
    narrator = narrator or Narrator(AI.from_environment())
    narrator.ai.trace = engine.store
    knowledge = load_knowledge(ROOT / "knowledge")
    topics = load_copilot(ROOT / "knowledge" / "copilot.yaml", knowledge)
    is_demo = demo_mode()
    if not is_demo:
        engine.store.now = lambda: datetime.now(timezone.utc)  # real athletes live in real time
    demo = Demo(engine, ROOT / "scenarios", development)
    services = Services(
        engine=engine, development=development, goals=goals, advisor=advisor,
        journeys=load_journeys(policies / "journeys", development),
        passport=PassportService(development, private_metrics(policy)),
        copilot=Copilot(topics, knowledge, development, goals, advisor, narrator.ai),
        knowledge=knowledge, access=Access(engine.store), sessions=Sessions(engine.store), narrator=narrator,
        briefs=Briefs(development, narrator.ai), checkin=CheckinReader(engine, topics, narrator.ai),
        demo=demo, scheduler=Scheduler(engine, demo if is_demo else None), events=EventBus(engine.store),
        integrations=Integrations(), workouts=Workouts(engine, load_library(policies / "exercises.yaml")), demo_mode=is_demo)
    services.events.subscribe("notifications", NOTIFY, notify, engine.store.clear_notifications)
    if is_demo and not engine.store.ever_used():
        services.demo.reset()
    for athlete_id in engine.store.athletes():  # a plan made under older rules must not stay current
        plan = engine.store.plan(athlete_id)
        if not engine.access.consented(athlete_id, "coaching"):
            engine.store.set_review(athlete_id, None)  # consent comes first here too
        elif plan is None or plan.rules != engine.rules()[0]:
            engine.reevaluate(athlete_id)
    return services
