"""Where a reading may come from, and how far it is trusted.

Each source has one ingestion channel. A person can only send readings that are theirs to give (sleep, meals,
how a game felt, a self-timed test). Sensor and service readings arrive only through their integration, so
nobody can type a wearable reading that clears a wearable warning. A lower-trust reading does not replace a
higher-trust one that still stands.

ILLUSTRATIVE: in production the channel table is part of the reviewed policy.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Literal

from .models import Observation

Channel = Literal["self_report", "self_test", "schedule", "device", "camera_service", "coach_system"]

CHANNELS: dict[str, Channel] = {
    "daily_checkin": "self_report",
    "nutrition_log": "self_report",
    "mental_checkin": "self_report",
    "training_log": "self_report",
    "performance_test": "self_test",   # a person may enter one; only a test administrator can verify it
    "schedule": "schedule",
    "pressure_wearable": "device",
    "skill_tracking": "device",
    "camera_biomechanics": "camera_service",
    "training_plan": "coach_system",
}
FROM_PEOPLE = {"self_report", "self_test", "schedule"}
HOLD_WITHOUT_EXPIRY = timedelta(days=14)  # how long a verified reading outranks a self-entered one, for readings that never expire

SELF_ENTERED, INTEGRATION, VERIFIED = 1, 2, 3
TRUST_WORDS = {SELF_ENTERED: "self-entered", INTEGRATION: "from a connected source", VERIFIED: "verified by a test administrator"}


def person_may_send(source: str) -> bool:
    """Unknown sources are let through here, so the adapter can reject them with its own message."""
    return CHANNELS.get(source, "self_report") in FROM_PEOPLE


def trust(o: Observation) -> int:
    if o.device.get("verified_by"):
        return VERIFIED
    if o.device.get("submitted_by") and CHANNELS.get(o.source) not in ("self_report", "schedule"):
        return SELF_ENTERED  # a person typed in what a device or an administrator normally measures
    return INTEGRATION  # a connected source, or a person's own report of themselves, which nobody else can give
