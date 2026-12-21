"""Signed readings from devices and services. See app/integrations.py for the signature."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from ..devices import registered
from ..engine import IngestResult
from ..integrations import BadSignature
from ..models import SourceEvent
from ..services import Services
from ..store import UnknownAthlete
from .deps import services

router = APIRouter(prefix="/api")

UNTRUSTED_CLAIMS = ("verified_by", "submitted_by")  # an integration speaks for its device, not for a person


class IntegrationBatch(BaseModel):
    athlete_id: str = Field(min_length=1, max_length=120)
    device_id: str = Field(min_length=1, max_length=120)   # inside the signed body: the device speaks for itself
    events: list[SourceEvent] = Field(min_length=1, max_length=100)


@router.post("/integrations/events", tags=["integrations"])
async def integration_events(request: Request, s: Services = Depends(services)) -> IngestResult:
    """Readings from a connected device or service, signed with that integration's key."""
    body = await request.body()
    h = request.headers
    try:
        source = s.integrations.verify(h.get("x-thryve-source"), h.get("x-thryve-timestamp"), h.get("x-thryve-signature"), body,
                                       h.get("x-thryve-key-id"))
    except BadSignature as exc:
        raise HTTPException(401, str(exc)) from None
    try:
        batch = IntegrationBatch.model_validate_json(body)
    except ValidationError:
        raise HTTPException(422, "The body must be {athlete_id, device_id, events: [source events]}.") from None
    if wrong := sorted({e.source for e in batch.events if e.source != source}):
        raise HTTPException(403, f"This integration may only send {source} readings, not {', '.join(wrong)}. Nothing was recorded.")
    actor = f"integration:{source}:{batch.device_id}"
    events = [e.model_copy(update={"device": {**{k: v for k, v in e.device.items() if k not in UNTRUSTED_CLAIMS},
                                              "integration": source, "device_id": batch.device_id}}) for e in batch.events]
    result = await run_in_threadpool(_accept, s, batch, source, actor, events)  # the store blocks: keep it off the event loop
    if result == "unknown":  # the same answer whether the athlete does not exist or the device is not theirs
        raise HTTPException(403, "This device is not registered to this athlete. Nothing was recorded.")
    if result == "no_consent":
        raise HTTPException(403, "Daily coaching is off for this athlete, so no readings are accepted.")
    return result


def _accept(s: Services, batch: IntegrationBatch, source: str, actor: str, events: list[SourceEvent]) -> IngestResult | str:
    """Registration, consent, audit entry and readings in one transaction, so a consent withdrawn a moment
    earlier wins. A refusal is still audited: it commits and the caller returns 403.
    """
    with s.store.transaction():
        try:
            known = registered(s.store, batch.athlete_id, source, batch.device_id)
        except UnknownAthlete:
            known = False
        if not known:
            return "unknown"
        if not s.access.consented(batch.athlete_id, "coaching"):
            s.store.add_audit(batch.athlete_id, actor, "integration", "observations.write", False, "Daily coaching is off.")
            return "no_consent"
        s.store.add_audit(batch.athlete_id, actor, "integration", "observations.write", True, f"{len(events)} events")
        return s.engine.ingest(batch.athlete_id, events)
