"""Athlete profile details and first-run onboarding.

Use the demo athlete or create a profile by hand. A created profile gets its own sign-in and, under 18, a
guardian account whose consent coaching waits for. Edits are stored as records. Age is read-only after
creation because it decides which consents a guardian must give.
"""
from __future__ import annotations

import secrets
from datetime import date, datetime
from typing import Literal

from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, field_validator, model_validator

from .access import ADULT_AGE
from .errors import Invalid
from .models import Athlete, Person, Strict, age_on
from .store import Store

POSITIONS = ("Point guard", "Shooting guard", "Small forward", "Power forward", "Center")
LEVELS = ("Middle school", "High school JV", "High school varsity", "Club or AAU", "College")
STEPS = ("Your profile", "Your goals", "Your data", "Your baseline", "Your plan")
SPORTS = ("Basketball",)  # the only sport with coaches and tests so far
YOUNGEST, OLDEST = 10, 40
MAX_CREATED = 50  # a demo database, not a sign-up service
NAME = r"^[A-Za-zÀ-ÖØ-öø-ÿ' .-]*$"  # Latin letters with accents (not × or ÷), spaces, apostrophes, dots and hyphens


class NewProfile(Strict):
    """Everything needed to create an athlete by hand. Nothing here is guessed or filled in."""
    first_name: str = Field(min_length=1, max_length=40, pattern=NAME)
    last_name: str = Field("", max_length=40, pattern=NAME)
    birth_date: date
    sport: Literal[SPORTS]  # type: ignore[valid-type]
    position: Literal[POSITIONS]  # type: ignore[valid-type]
    level: Literal[LEVELS]  # type: ignore[valid-type]
    experience_years: int = Field(ge=0, le=25)
    height_in: int = Field(ge=48, le=96)
    weight_lb: int = Field(ge=60, le=400)
    timezone: str | None = Field(None, max_length=60)
    guardian_name: str | None = Field(None, max_length=80, pattern=NAME)
    agree_coaching: bool  # the athlete's own yes to daily coaching and development tracking

    @field_validator("first_name", "last_name", "guardian_name", mode="before")
    @classmethod
    def tidy(cls, value):
        """Spaces around and inside a name are tidied first, so a name of only spaces is refused as empty."""
        return " ".join(value.split()) if isinstance(value, str) else value

    @field_validator("first_name")
    @classmethod
    def has_a_letter(cls, name: str) -> str:
        if not any(c.isalpha() for c in name):
            raise ValueError("A first name needs at least one letter.")
        return name

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, name: str | None) -> str | None:
        try:
            return name and ZoneInfo(name).key
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Unknown time zone.") from None

    @model_validator(mode="after")
    def sensible(self) -> "NewProfile":
        if not self.agree_coaching:
            raise ValueError("Thryve can only make a plan with your agreement to daily coaching.")
        return self

    def age_on(self, day: date) -> int:
        return age_on(self.birth_date, day)


class Created(Strict):
    athlete: Person
    guardian: Person | None
    waiting_for_guardian: bool


class ProfileUpdate(Strict):
    position: Literal[POSITIONS] | None = None  # type: ignore[valid-type]
    level: Literal[LEVELS] | None = None  # type: ignore[valid-type]
    experience_years: int | None = Field(None, ge=0, le=25)
    height_in: int | None = Field(None, ge=48, le=96)
    weight_lb: int | None = Field(None, ge=60, le=400)


class ProfileDetails(Strict):
    name: str
    age: int
    sport: str
    position: str
    level: str | None
    experience_years: int | None
    height_in: int
    weight_lb: int
    created_via: Literal["demo", "manual"] = "demo"
    positions: list[str] = list(POSITIONS)
    levels: list[str] = list(LEVELS)
    sports: list[str] = list(SPORTS)


class Onboarding(Strict):
    completed: bool
    completed_at: datetime | None
    clock: datetime | None = None  # the athlete's current (simulated) time, for anything entered during setup
    steps: list[str] = list(STEPS)
    profile: ProfileDetails


def details(store: Store, athlete_id: str) -> ProfileDetails:
    athlete, _ = store.athlete(athlete_id)
    fields = {"position": athlete.position, "level": None, "experience_years": None,
              "height_in": athlete.height_in, "weight_lb": athlete.weight_lb}
    for r in store.records(athlete_id, "profile"):
        fields.update(r.body)
    return ProfileDetails(name=athlete.display_name, age=athlete.age, sport=athlete.sport, **fields)


def update(store: Store, athlete_id: str, change: ProfileUpdate, actor: str) -> ProfileDetails:
    body = change.model_dump(exclude_none=True)
    if body:
        clock = store.clock(athlete_id)
        store.add_record(athlete_id, "profile", clock, actor, body)
    return details(store, athlete_id)


def status(store: Store, athlete_id: str) -> Onboarding:
    done = store.records(athlete_id, "onboarding")
    return Onboarding(completed=bool(done), completed_at=done[-1].at if done else None, clock=store.athlete(athlete_id)[1],
                      profile=details(store, athlete_id))


def complete(store: Store, athlete_id: str, actor: str) -> None:
    if not store.records(athlete_id, "onboarding"):
        clock = store.clock(athlete_id)
        store.add_record(athlete_id, "onboarding", clock, actor, {"completed": True})


def create(store: Store, body: NewProfile, clock: datetime) -> Created:
    """A new athlete, their sign-in and, under 18, their guardian's. The athlete's own consents are recorded now;
    a guardian's are not, so coaching for a minor starts only when the guardian agrees."""
    age = body.age_on(clock.date())
    if not YOUNGEST <= age <= OLDEST:
        raise Invalid(f"Thryve is built for athletes aged {YOUNGEST} to {OLDEST}.")
    minor = age < ADULT_AGE
    if minor and not body.guardian_name:
        raise Invalid("Athletes under 18 need a parent or guardian on the account.")
    tag = secrets.token_hex(4)
    athlete_id = f"athlete-{tag}"
    name = f"{body.first_name.strip()} {body.last_name.strip()}".strip()
    athlete = Athlete(id=athlete_id, display_name=name, age=age, birth_date=body.birth_date, timezone=body.timezone,
                      sport=body.sport, position=body.position, height_in=body.height_in, weight_lb=body.weight_lb, goals=[])
    me = Person(id=f"person-{tag}", name=name, role="athlete", athletes=[athlete_id])
    guardian = Person(id=f"guardian-{tag}", name=body.guardian_name.strip(), role="guardian", athletes=[athlete_id]) if minor else None
    with store.transaction():  # the count and the write together, so two requests cannot both take the last place
        if sum(1 for p in store.people() if p.role == "athlete") > MAX_CREATED:
            raise Invalid("This demo already holds the most profiles it allows. Reset the demo to start again.")
        store.add_athlete(athlete, clock)
        store.save_person(me)
        if guardian:
            store.save_person(guardian)
        store.add_record(athlete_id, "profile", clock, me.id, {"created_via": "manual", "level": body.level,
                                                                "experience_years": body.experience_years})
        for purpose in ("coaching", "development", *(("guardian_sharing",) if minor else ())):
            store.add_record(athlete_id, "consent", clock, me.id, {"purpose": purpose, "role": "athlete", "granted": True})
    return Created(athlete=me, guardian=guardian, waiting_for_guardian=minor)
