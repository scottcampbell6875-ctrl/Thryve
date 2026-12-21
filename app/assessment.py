"""Turns a snapshot into signals, a readiness band and the limits shared by every coach.

Limits only tighten: blocked tags are a union and caps take the minimum. A signal marked `hold` keeps
counting after its reading expires, until a newer reading replaces it. When a critical group of readings
is missing the band is Unconfirmed, not ready, and hard work waits.
"""
from __future__ import annotations

from .models import Assessment, EvidenceStatus, Limit, Review, Signal, Snapshot
from .policy import Policy, SignalRule


def assess(snapshot: Snapshot, policy: Policy) -> Assessment:
    values = snapshot.values()
    last_known = {name: r.value for name, r in snapshot.expired.items()} | values
    fired = []
    unresolved = []
    for rule in policy.signals:
        if rule.when.holds(values):
            fired.append((rule, rule.evidence.format_map(values)))
        elif rule.hold and rule.when.holds(last_known):
            fired.append((rule, f"{rule.evidence.format_map(last_known)} ({_since(rule, snapshot)})"))
            unresolved.append(fired[-1][1] if not rule.private else "Private wellbeing signal")
    fired += _from_conflicts(snapshot, policy, {r.review.audience for r, _ in fired if r.review})

    counts = {level: sum(rule.severity == level for rule, _ in fired) for level in ("high", "moderate")}
    band = next(b for b in policy.bands if b.matches(counts))
    evidence = known(snapshot, policy)
    critical = [e for e in evidence if e.missing and e.importance == "critical"]
    if critical and band.max_load > policy.evidence.unconfirmed.max_load:  # only ever toward more care
        band = policy.evidence.unconfirmed

    limits = [Limit(source=f"band:{band.id}", evidence=f"Readiness is {band.label}", max_load=band.max_load, max_rpe=band.max_rpe)]
    limits += [Limit(source=r.id, evidence=e, private=r.private, block_tags=r.block_tags, max_load=r.max_load, max_rpe=r.max_rpe)
               for r, e in fired if r.block_tags or r.max_load is not None or r.max_rpe is not None]
    features = {f.id: f for f in policy.features}
    for shift in snapshot.shifts:  # validated features only, and only ever tighter than the band, by a bounded amount
        f = features[shift.feature]
        limits.append(Limit(
            source=f"feature:{f.id}", evidence=f"{f.evidence}. {shift.statement}",
            max_rpe=max(1, band.max_rpe - f.max_rpe_reduction) if f.max_rpe_reduction else None,
            max_load=int(band.max_load * (100 - f.max_load_reduction_pct) / 100) if f.max_load_reduction_pct else None))
        fired.append((SignalRule.model_construct(id=f"feature_{f.id}", when=None, severity="context", evidence="", owner=None,
                                                 private=False, hold=False, block_tags=[], max_load=None, max_rpe=None,
                                                 review=None, follow_up=None), f"{f.evidence} (approved feature)"))

    reviews: list[Review] = [r.review.with_evidence(e) for r, e in fired if r.review]
    return Assessment(
        band=band.id, band_label=band.label, evidence=evidence, data_confidence=confidence(snapshot, evidence),
        critical_missing=[e.ask for e in critical], unresolved=unresolved, needs_human=bool(reviews),
        signals=[Signal(id=r.id, severity=r.severity, evidence=e, owner=r.owner, private=r.private) for r, e in fired],
        limits=limits, reviews=reviews,
        follow_ups=[r.follow_up for r, _ in fired if r.follow_up],
        max_load=min(x.max_load for x in limits if x.max_load is not None),
        max_rpe=min(x.max_rpe for x in limits if x.max_rpe is not None),
        blocked_tags=sorted({t for x in limits for t in x.block_tags}),
    )


def _from_conflicts(snapshot: Snapshot, policy: Policy, asked: set[str]) -> list[tuple[SignalRule, str]]:
    """Sources that disagree about a safety-critical thing: the cautious side's limits apply, whichever source
    raised the warning. Runs before coordination and the optimizer.
    """
    if policy.fusion is None:
        return []
    groups = {g.id: g for g in policy.fusion.phenomena}
    out = []
    for c in snapshot.conflicts:
        group = groups.get(c.phenomenon)
        if c.status != "unresolved" or group is None or group.while_unresolved is None:
            continue
        w = group.while_unresolved
        worried = ", ".join(f"{r.label} {_with_unit(r.value, policy.metrics[r.metric].unit if r.metric in policy.metrics else None)}"
                            for r in c.readings if r.concern)
        review = w.review if w.review and w.review.audience not in asked else None
        rule = SignalRule.model_construct(  # built from validated policy parts; it has no condition of its own
            id=f"conflict_{group.id}", when=None, severity=w.severity, evidence="", owner=None, private=False, hold=False,
            block_tags=w.block_tags, max_load=w.max_load, max_rpe=w.max_rpe, review=review, follow_up=None)
        out.append((rule, f"{w.evidence} ({worried})"))
    return out


def known(snapshot: Snapshot, policy: Policy) -> list[EvidenceStatus]:
    """Which parts of the picture are filled in. Readings differ in importance, so they are not just counted."""
    if policy.evidence is None:
        return []
    return [EvidenceStatus(id=g.id, label=g.label, importance=g.importance, enough=g.enough, ask=g.ask,
                           current=sum(m in snapshot.readings for m in g.metrics)) for g in policy.evidence.groups]


def confidence(snapshot: Snapshot, evidence: list[EvidenceStatus]) -> str:
    """No higher than the share of readings suggests, and lower when an important part is missing."""
    missing = {e.importance for e in evidence if e.missing}
    return "Low" if "critical" in missing else "Moderate" if missing and snapshot.confidence == "High" else snapshot.confidence


def _since(rule: SignalRule, snapshot: Snapshot) -> str:
    """A date, not an age, so the plan does not change every hour."""
    seen = max(snapshot.expired[m].observed_at for m in rule.when.metrics() if m in snapshot.expired).astimezone(snapshot.as_of.tzinfo)
    return f"last known on {seen:%B} {seen.day}, not updated since"


def _with_unit(value, unit: str | None) -> str:
    """17%, 8 h: a reading as a person would write it."""
    if not unit:
        return str(value)
    return f"{value:g}{unit}" if unit == "%" and isinstance(value, int | float) else f"{value} {unit}"
