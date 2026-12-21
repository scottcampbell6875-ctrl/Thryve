"""Which device may write for which athlete.

A signed request (app/integrations.py) proves which integration sent it, not that it may write for the athlete
it names. That needs a registration of the (source, device) pair to the athlete. Registrations are athlete
records of kind "device", so they are append-only, audited, exported, erased and replayable like any other.
A device belongs to one athlete at a time and must be released before someone else can register it.
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from .models import Record
from .store import Store


class Device(BaseModel):
    source: str
    device_id: str
    active: bool
    since: datetime
    by: str


def devices(records: list[Record]) -> list[Device]:
    latest: dict[tuple[str, str], Record] = {}
    for r in records:
        if r.kind == "device":
            latest[(r.body["source"], r.body["device_id"])] = r
    return [Device(source=s, device_id=d, active=r.body["active"], since=r.at, by=r.actor) for (s, d), r in latest.items()]


def registered(store: Store, athlete_id: str, source: str, device_id: str) -> bool:
    return any(d.active and d.source == source and d.device_id == device_id for d in devices(store.records(athlete_id, "device")))


class DeviceTaken(Exception):
    pass


def link(store: Store, athlete_id: str, source: str, device_id: str, at: datetime, actor: str) -> Device:
    with store.transaction():
        if athlete_id not in (owners := store.device_owners(source, device_id)) and owners:
            raise DeviceTaken("This device is registered to someone else. It must be released there first.")
        store.add_record(athlete_id, "device", at, actor, {"source": source, "device_id": device_id, "active": True})
    return Device(source=source, device_id=device_id, active=True, since=at, by=actor)


def release(store: Store, athlete_id: str, source: str, device_id: str, at: datetime, actor: str) -> bool:
    """Revokes the registration: from now on the device's readings for this athlete are refused."""
    with store.transaction():
        if not registered(store, athlete_id, source, device_id):
            return False
        store.add_record(athlete_id, "device", at, actor, {"source": source, "device_id": device_id, "active": False})
    return True
