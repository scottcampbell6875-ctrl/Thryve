"""The data sources behind the record: latest readings per source, warnings, provenance and confidence."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from .devices import Device
from .models import Assessment, Observation, Snapshot, Strict
from .policy import Policy
from .trust import CHANNELS

TITLES = {
    "camera_biomechanics": "Camera analysis", "pressure_wearable": "Wearable insoles", "daily_checkin": "Daily check-in",
    "performance_test": "Performance testing", "schedule": "Competition calendar", "nutrition_log": "Food log",
    "training_log": "Training log", "skill_tracking": "Shot tracker", "mental_checkin": "Mental check-in",
    "training_plan": "Team planning system", "thryve": "Worked out by Thryve",
}
# The reading each source leads with: the one people look for first.
LEAD = {"camera_biomechanics": "first_step_accel_change_pct", "pressure_wearable": "loading_asymmetry_pct", "daily_checkin": "fatigue",
        "schedule": "games", "mental_checkin": "recruiting_stress"}
SENSORS = {"device", "camera_service"}  # only a connected sensor can raise a source warning; the rest are received and still used
# channel -> how the reading reached us, and how far it is trusted
PROVENANCE = {
    "device": ("Connected device", "High"), "camera_service": ("Camera service", "High"), "coach_system": ("Team system", "High"),
    "schedule": ("Team calendar", "High"), "self_report": ("Reported by the athlete", "Moderate"), "self_test": ("Entered by hand", "Moderate"),
}
KIND = {"device": "device_verified", "camera_service": "device_verified", "coach_system": "imported", "schedule": "imported",
        "self_report": "manually_reported", "self_test": "manually_reported"}


class SourceReading(Strict):
    metric: str
    label: str
    value: Any
    unit: str
    observed_at: datetime | None
    current: bool
    warning: str | None


class SourceStatus(Strict):
    source: str
    title: str
    status: Literal["warning", "received", "stale", "waiting"]
    last_update: datetime | None
    provenance: str
    confidence: Literal["High", "Moderate", "Low"]
    simulated: bool
    kind: Literal["device_verified", "manually_reported", "test_verified", "imported", "calculated"]
    affects_plan: bool
    device_id: str | None
    readings: list[SourceReading]


def build(snapshot: Snapshot, assessment: Assessment | None, log: list[Observation], devices: list[Device],
          policy: Policy, simulated: bool, hidden: set[str] = frozenset()) -> list[SourceStatus]:
    active = {s.id: s.evidence for s in (assessment.signals if assessment else []) if s.severity != "context" and not s.private}
    warns: dict[str, str] = {}
    for rule in policy.signals:
        if rule.id in active:
            for metric in rule.when.metrics():
                warns.setdefault(metric, active[rule.id])
    verified = {(o.metric, o.observed_at) for o in log if o.device.get("verified_by")}
    grouped: dict[str, list[SourceReading]] = {}
    for current, readings in ((True, snapshot.readings), (False, snapshot.expired)):
        for r in readings.values():
            if r.metric in hidden or r.metric == "planned_session":
                continue
            grouped.setdefault(r.source, []).append(SourceReading(
                metric=r.metric, label=r.label, value=r.value, unit=r.unit, observed_at=r.observed_at, current=current,
                warning=warns.get(r.metric) if current else None))
    linked = {d.source: d for d in devices if d.active}
    out = []
    for source in sorted(set(grouped) | set(linked), key=lambda s: list(TITLES).index(s) if s in TITLES else 99):
        if source == "mental_checkin" and "recruiting_stress" in hidden:
            continue
        newest = lambda x: -(x.observed_at.timestamp() if x.observed_at else 0)  # noqa: E731
        rows = sorted(grouped.get(source, []), key=lambda x: (x.metric != LEAD.get(source), not x.current, newest(x), x.warning is None, x.label))
        channel = CHANNELS.get(source, "self_report")
        provenance, confidence = PROVENANCE.get(channel, ("Reported by the athlete", "Moderate"))
        kind = KIND.get(channel, "manually_reported")
        if source == "thryve":
            provenance, confidence, kind = "Calculated from the other sources", "High", "calculated"
        if any((x.metric, x.observed_at) in verified for x in rows):
            provenance, confidence, kind = "Checked by a test administrator", "High", "test_verified"
        if not rows:
            status = "waiting"
        elif channel in SENSORS and source != "thryve" and any(x.warning for x in rows):
            status = "warning"
        elif all(not x.current for x in rows):
            status, confidence = "stale", "Low"
        else:
            status = "received"
        times = [x.observed_at for x in rows if x.observed_at]
        out.append(SourceStatus(source=source, title=TITLES.get(source, source.replace("_", " ").capitalize()), status=status,
                                last_update=max(times) if times else None, provenance=provenance, confidence=confidence,
                                simulated=simulated, kind=kind, affects_plan=any(x.warning for x in rows), device_id=linked[source].device_id if source in linked else None, readings=rows))
    return out
