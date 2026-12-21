"""Export and erasure."""
from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

from .access import ADULT_AGE
from .errors import Forbidden
from .models import Person
from .store import Store


def export(store: Store, athlete_id: str) -> dict[str, Any]:
    """Everything held about the athlete, in one portable file."""
    athlete, clock = store.athlete(athlete_id)
    return {"format": "thryve-export-1", "exported_at": datetime.now(timezone.utc).isoformat(), "simulated_clock": clock.isoformat(),
            "athlete": athlete.model_dump(mode="json"),
            "linked_people": [{"name": p.name, "role": p.role} for p in store.people() if athlete_id in p.athletes],
            **store.raw_rows(athlete_id)}


def erasure_status(store: Store, athlete_id: str) -> str | None:
    """The role that has asked for erasure and is waiting for the other person to confirm."""
    requests = store.records(athlete_id, "erasure")
    return requests[-1].body["role"] if requests and requests[-1].body["open"] else None


def request_erasure(store: Store, athlete_id: str, person: Person) -> str | None:
    """A receipt once the data is gone, or None while waiting for a second person.

    For a minor, the athlete and a guardian must both ask.
    """
    with store.transaction():  # so that two requests at the same moment are still taken one after the other
        return _request_erasure(store, athlete_id, person)


def _request_erasure(store: Store, athlete_id: str, person: Person) -> str | None:
    athlete, clock = store.athlete(athlete_id)
    waiting = erasure_status(store, athlete_id)
    if athlete.age >= ADULT_AGE:
        if person.role != "athlete":
            raise Forbidden("Only the athlete can erase an adult's account.")
    elif waiting is None or waiting == person.role:
        if waiting is None:
            store.add_record(athlete_id, "erasure", clock, person.id, {"role": person.role, "open": True})
        return None
    receipt = secrets.token_hex(8)  # random, so it cannot be traced back to the athlete
    store.erase(athlete_id, receipt)
    return receipt


def cancel_erasure(store: Store, athlete_id: str, person: Person) -> None:
    with store.transaction():
        if waiting := erasure_status(store, athlete_id):
            clock = store.clock(athlete_id)
            store.add_record(athlete_id, "erasure", clock, person.id, {"role": waiting, "open": False})
