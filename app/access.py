"""Who may do what, to whose data, and with whose consent.

Every athlete route goes through `authorize`. It denies by default and every answer is audited.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any, Iterable, Literal

from .errors import Forbidden, NotFound
from .models import Athlete, Person, Plan, Record, Snapshot, Strict
from .policy import Policy
from .store import Store

SESSION_SECONDS = 8 * 3600
ADULT_AGE = 18
PRIVATE = "Private wellbeing signal"

Purpose = Literal["coaching", "development", "ai_wording", "ai_understanding", "guardian_sharing"]

PURPOSES: dict[str, dict[str, Any]] = {
    "coaching": {"title": "Daily coaching", "by": ["athlete", "guardian"],
                 "detail": "Use check-ins, tests, device readings and the schedule to build the daily plan."},
    "development": {"title": "Development history", "by": ["athlete", "guardian"],
                    "detail": "Keep test results over time and compare them before and after training."},
    "ai_wording": {"title": "AI-written wording", "by": ["athlete", "guardian"],
                   "detail": "Send finished plans, answers and weekly summaries, without a name or private signals, to a language model for wording only."},
    "ai_understanding": {"title": "AI reads what I type", "by": ["athlete", "guardian"],
                         "detail": "Send Copilot questions and written check-ins to a language model, so ordinary words are understood. "
                                   "Your name and contact details are removed, and messages our safety screens recognize as a safety topic, such as pain or danger, are never sent."},
    "guardian_sharing": {"title": "Share details with my guardian", "by": ["athlete"],
                         "detail": "Let a linked guardian see readiness, the plan and development. Private wellbeing details stay private."},
}

# Action -> the roles that may take it and the consent it needs.
ACTIONS: dict[str, tuple[set[str], str | None]] = {
    "plan.read": ({"athlete", "guardian"}, "coaching"),
    "plan.replay": ({"athlete"}, "coaching"),
    "baselines.read": ({"athlete"}, "coaching"),  # inferences about the athlete from their own history
    "state.read": ({"athlete"}, "coaching"),      # the athlete-state model, with every estimate and its uncertainty
    "events.read": ({"athlete"}, None),           # the athlete's own domain events
    "notifications.read": ({"athlete", "guardian"}, None),
    "optimizer.read": ({"athlete"}, "coaching"),
    "plan.write": ({"athlete"}, "coaching"),
    "development.read": ({"athlete", "guardian"}, "development"),
    "development.write": ({"athlete"}, "development"),
    "passport.read": ({"athlete", "guardian"}, "development"),
    "passport.write": ({"athlete"}, "development"),
    "goals.write": ({"athlete"}, "coaching"),
    "brief.read": ({"athlete", "guardian"}, "coaching"),
    "home.read": ({"athlete"}, "coaching"),
    "copilot.use": ({"athlete"}, "coaching"),
    "coaches.write": ({"athlete"}, "coaching"),
    "family.read": ({"athlete", "guardian"}, None),
    "consent.write": ({"athlete", "guardian"}, None),
    "data.export": ({"athlete"}, None),
    "devices.read": ({"athlete", "guardian"}, None),   # which devices may write into the record: a safety question
    "devices.write": ({"athlete"}, None),
    "sources.read": ({"athlete", "guardian"}, "coaching"),   # the data sources behind the record
    "profile.read": ({"athlete", "guardian"}, None),
    "profile.write": ({"athlete"}, None),
    "session.write": ({"athlete"}, "coaching"),             # doing a planned session
    "data.erase": ({"athlete", "guardian"}, None),
}
# What a guardian can see only while the athlete agrees to share it.
SHARED_WITH_GUARDIAN = {"plan.read", "brief.read", "development.read", "passport.read", "sources.read"}




class ConsentStatus(Strict):
    purpose: str
    title: str
    detail: str
    needed_from: list[str]
    given_by: list[str]
    active: bool


# ---- Sessions ------------------------------------------------------------------------

class Sessions:
    """Signed, expiring demo sessions. Production should use a managed identity provider."""

    def __init__(self, store: Store, secret: str | None = None):
        self._store = store
        self._key = (secret or os.getenv("THRYVE_SECRET") or secrets.token_hex(32)).encode()
        self.salt = secrets.token_hex(8)  # for aliases in the reviewer's audit view

    def _sign(self, body: str) -> str:
        return hmac.new(self._key, body.encode(), hashlib.sha256).hexdigest()

    def issue(self, person_id: str, now: float | None = None) -> str:
        claims = {"sub": person_id, "id": secrets.token_hex(8), "exp": int((now or time.time()) + SESSION_SECONDS)}
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
        return f"{body}.{self._sign(body)}"

    def _claims(self, token: str | None) -> dict[str, Any] | None:
        body, _, signature = (token or "").partition(".")
        if not signature or not hmac.compare_digest(signature.encode(), self._sign(body).encode()):
            return None
        claims = json.loads(base64.urlsafe_b64decode(body))
        return claims if claims["exp"] > time.time() and not self._store.revoked(_digest(token)) else None

    def read(self, token: str | None) -> str | None:
        claims = self._claims(token)
        return claims["sub"] if claims else None

    def end(self, token: str | None) -> None:
        """Signing out ends the session itself, so a copied token stops working too."""
        if claims := self._claims(token):
            self._store.revoke(_digest(token), claims["exp"], int(time.time()))


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()  # the store never holds a usable token


def consent_status(athlete: Athlete, records: Iterable[Record]) -> list[ConsentStatus]:
    given: dict[tuple[str, str], bool] = {}
    for r in records:  # arrival order, so a withdrawal always counts
        if r.kind == "consent":
            given[(r.body["purpose"], r.body["role"])] = r.body["granted"]
    result = []
    for purpose, info in PURPOSES.items():
        needed = [role for role in info["by"] if role == "athlete" or athlete.age < ADULT_AGE]
        have = [role for role in needed if given.get((purpose, role))]
        result.append(ConsentStatus(purpose=purpose, title=info["title"], detail=info["detail"],
                                    needed_from=needed, given_by=have, active=have == needed))
    return result


# ---- Decisions -----------------------------------------------------------------------

class Access:
    def __init__(self, store: Store):
        self.store = store

    def consents(self, athlete_id: str) -> list[ConsentStatus]:
        athlete, _ = self.store.athlete(athlete_id)
        return consent_status(athlete, self.store.records(athlete_id, "consent"))

    def consented(self, athlete_id: str, purpose: str) -> bool:
        return next(c.active for c in self.consents(athlete_id) if c.purpose == purpose)

    def set_consent(self, athlete_id: str, person: Person, purpose: str, granted: bool) -> None:
        status = next((c for c in self.consents(athlete_id) if c.purpose == purpose), None)
        if status is None:
            raise NotFound(purpose)
        if person.role not in status.needed_from:
            raise Forbidden("This choice belongs to the athlete.")
        clock = self.store.clock(athlete_id)
        self.store.add_record(athlete_id, "consent", clock, person.id, {"purpose": purpose, "role": person.role, "granted": granted})

    def authorize(self, person: Person, action: str, athlete_id: str) -> None:
        """Raises unless every check passes: link, role, consent, then sharing."""
        roles, purpose = ACTIONS.get(action, (set(), None))
        problem: Exception | None = None
        if athlete_id not in person.athletes:
            problem = NotFound("Athlete not found")
        elif person.role not in roles:
            problem = Forbidden(f"A {person.role} account cannot do this.")
        elif purpose and not self.consented(athlete_id, purpose):
            waiting = next(c for c in self.consents(athlete_id) if c.purpose == purpose)
            missing = " and ".join(r for r in waiting.needed_from if r not in waiting.given_by)
            problem = Forbidden(f"{waiting.title} is off. It needs agreement from the {missing}.")
        elif person.role == "guardian" and action in SHARED_WITH_GUARDIAN and not self.consented(athlete_id, "guardian_sharing"):
            problem = Forbidden("The athlete has not shared these details.")
        known = not isinstance(problem, NotFound)
        # A request about someone else's athlete is logged without writing into that athlete's history.
        self.store.add_audit(athlete_id if known else "unlinked", person.id, person.role, action, problem is None,
                             str(problem) if problem else "")
        if problem:
            raise problem


# ---- What a guardian sees ---------------------------------------------------------------

def private_metrics(policy: Policy) -> set[str]:
    return set().union(*(s.when.metrics() for s in policy.signals if s.private))


def private_coaches(policy: Policy) -> set[str]:
    """Coaches who own a private signal. Using one is itself private."""
    return {s.owner for s in policy.signals if s.private and s.owner}


def plan_for_guardian(plan: Plan, policy: Policy, coach_names: dict[str, str]) -> Plan:
    """Removes private signals and everything planned by the coach who owns them. `coach_names` maps id to name."""
    private = {s.id for s in policy.signals if s.private}
    owners = private_coaches(policy)
    hidden = {s.evidence for s in plan.assessment.signals if s.private}
    actions = [a for a in plan.actions if a.coach_id not in owners]
    names = {coach_names.get(owner) for owner in owners}  # past changes can name a coach with nothing in the plan today
    a = plan.assessment
    return plan.model_copy(deep=True, update={
        "coaches": [c for c in plan.coaches if c not in names],
        "actions": actions,
        "decisions": [d for d in plan.decisions if d.coach_id not in owners],
        "changes": [c for c in plan.changes if c.coach_name not in names],
        "unassigned": [u for u in plan.unassigned if not any(h in u for h in hidden)],
        # The value breakdown covers every coach's options, and its totals would hint at what was hidden.
        "optimization": None,
        "conflicts": [c for c in plan.conflicts if not {r.metric for r in c.readings} & private_metrics(policy)],
        "assessment": a.model_copy(update={
            "signals": [s.model_copy(update={"id": "private", "evidence": PRIVATE, "owner": None}) if s.private else s for s in a.signals],
            "limits": [x.model_copy(update={"source": "private", "evidence": PRIVATE, "block_tags": []}) if x.source in private else x for x in a.limits],
            "blocked_tags": sorted({t for x in a.limits if x.source not in private for t in x.block_tags}),
            "reviews": [r for r in a.reviews if r.evidence not in hidden],  # a review raised by a private signal stays private
        }),
    })


def snapshot_for_guardian(snapshot: Snapshot, policy: Policy) -> Snapshot:
    private = private_metrics(policy)
    return snapshot.model_copy(update={
        "readings": {k: v for k, v in snapshot.readings.items() if k not in private},
        "expired": {k: v for k, v in snapshot.expired.items() if k not in private},
        "missing": [m for m in snapshot.missing if m not in private],
        "excluded": [e for e in snapshot.excluded if e.metric not in private],
    })
