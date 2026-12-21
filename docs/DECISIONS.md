# Engineering decisions

My recommendation for each of the sixteen questions in §17 of the technical brief, plus a few that came up while building. "Cost to reverse" is what it would take to change after real families use the product.

| # | Question | Recommendation | Cost to reverse |
|---|---|---|---|
| 1 | Canonical schema | One observation format, with metrics defined as data | **Very high** |
| 2 | Storage | Postgres and object storage first | Medium |
| 3 | Event pattern | Ordinary tables plus an append-only measurement log | High |
| 4 | Athlete context for AI | Built per question, after the access check | Low |
| 5 | Rules, statistics, ML or LLM | The simplest method that works | Low |
| 6 | Model gateway | A thin internal interface, one provider | Low |
| 7 | Build or buy | Buy common services, build the athlete record and loop | Medium |
| 8 | Wearable contract | Vendor code ends at the adapter | Medium |
| 9 | Raw data retention | Keep originals briefly, keep results and their origin | **Very high** for anything not kept |
| 10 | Versioning | Version everything that can change a result | **Very high** |
| 11 | Evaluation gates | Block release on any safety or privacy failure | Low |
| 12 | Minimum dataset for learned models | Must beat the simple rule on new athletes | Low |
| 13 | Identity and tenancy | The athlete owns the record, organizations are linked to it | **Very high** |
| 14 | Day-one security | Consent, one access check, audit, encryption, erasure | **Very high** |
| 15 | Team and cuts | Four to five senior people, cut breadth before safety | Medium |
| 16 | Hardest to reverse | Identity and consent, then the observation format | – |

## 1. Canonical schema

**Decision.** Every input becomes an observation: metric, value, unit, time observed, time received, source, device, protocol, quality, and rule version. Metrics are rows in a catalog, not columns. Sport and position live in configuration.

**Why.** A new sport, device or test adds catalog entries, not a migration.

**Trade-off.** Queries are less direct than with one column per metric, so current values need a summary table. The catalog needs an owner or it fills with near duplicates.

**In the prototype.** `policies/metrics.yaml`, `app/models.py`. The three re-tests were added this way.

## 2. Storage

**Decision.** Postgres for people, consent, plans and observations. Object storage for raw files. Vector search only when reviewed content is too large for simple lookup. A warehouse only when analysts need one, fed with de-identified data.

**Why.** Every additional store is another place where access, erasure and backups must be right. Expected volume fits Postgres. See the estimate in [ARCHITECTURE.md](ARCHITECTURE.md).

**Trade-off.** High-frequency sensor streams would not fit. They go to object storage, and only derived values enter the database.

**What the prototype does instead, and why it must change.** One SQLite connection behind one lock. Simple and correct for one process, but one slow plan blocks every other athlete, and history is read into memory. The move: Postgres with athlete-scoped transactions, foreign keys, indexes on athlete and time, a materialized current state per athlete, and planning done by background workers. The prototype already has the database refuse rows for an athlete who does not exist.

## 3. Event pattern

**Decision.** Append-only log for measurements, consent, blocks and learning records. Ordinary tables for accounts, content and billing. A queue between intake and evaluation.

**Why.** History must be provable for measurements and consent. Full event sourcing for everything would add cost with little benefit.

**Trade-off.** Two styles in one codebase, and erasure needs a deliberate exception. In the prototype, the database refuses deletion unless an erasure request exists for that athlete.

## 4. Athlete context for AI

**Decision.** Check access and consent, choose a topic, then collect only the facts that topic needs. The model receives finished facts and never queries the database.

**Why.** Sending a whole profile leaks private data, costs more and makes answers harder to check.

**Trade-off.** Questions outside known topics get "I don't know". That list of unanswered questions is useful product input, if collected with consent.

## 5. Rules, statistics, ML or LLM

| Work | Method |
|---|---|
| Safety limits, consent, eligibility steps | Rules |
| Change, baseline, adherence | Simple statistics. Personal baselines (median and robust spread) are built and shown as information only |
| Understanding typed words | Rules first, then a language model that picks from a fixed list |
| Phrasing, summaries, guided interviews | Language model |
| Safety screening of messages | Rules and a trained classifier |
| Movement features from raw signals | ML, in the research pipeline first |
| Individual response | Rules now, statistics as history grows, ML only after decision 12 |

**Trade-off.** Less impressive at first than a model for everything, but each part can be tested and explained.

**The order to add learning in.** Personal baselines first (built). Then time-series features and sensor uncertainty, anomaly detection, longitudinal response analysis, and finally individual response prediction with calibrated uncertainty. Each step informs the deterministic engine. None may override a safety limit, and none may relax one without expert approval and a validation study.

## 6. Model gateway

**Decision.** One internal interface that handles consent, redaction, logging without content, limits, output checks and fallback. One provider behind it.

**Prototype.** Built in `app/ai.py`, with six tasks and evaluation cases for the model itself.

**Why.** The controls are worth owning. Supporting several providers at once is not, because each needs its own evaluation.

**Trade-off.** Changing provider takes an evaluation run, not just a setting. The product keeps working without a model because plain answers are complete on their own.

## 7. Build or buy

| Buy | Build |
|---|---|
| Sign-in, payments, email and push, error monitoring, feature flags, hosting, key management | Athlete record, consent rules, coordination, development loop, safety evaluation set, knowledge approval |

**Why.** Build what makes Thryve different or what it cannot safely hand over.

**Trade-off.** Vendors see some data. Analytics and support tools get internal ids only, and every vendor needs a data agreement that covers minors.

## 8. Wearable contract

**Decision.** An adapter takes a vendor payload and returns observations. It must supply units, time, device, firmware, quality and whether a value is the vendor's or Thryve's. No other code may know the vendor. Recorded payloads are contract tests.

**Why.** Changing vendor becomes one file. Vendor scores stay separate from measurements Thryve can explain.

**Trade-off.** Vendor-specific features are lost unless added to the catalog. Two devices measuring "the same" thing are separate until a study shows that they agree.

**In the prototype.** `app/adapters.py`.

## 9. Raw data retention

**Proposed starting point.** Legal counsel and the biomechanics lead should set the final periods.

| Data | Keep |
|---|---|
| Test results, observations, plans, learning records | While the account exists |
| Original payloads | 12 months, then the derived values and a fingerprint of the original |
| High-frequency sensor files | 90 days, longer only with research consent |
| Video | Not stored in V1 |
| Copilot questions | Not stored |
| Audit log | Set by counsel |

**Why.** Raw data allows recalculation with a better method, but it is also the most sensitive and expensive to hold.

**Trade-off.** Features invented later cannot be calculated for data already deleted.

## 10. Versioning

**Decision.** Version schemas, protocols, rules, knowledge, derived features and models. Store the versions with every result. A new version never overwrites an old result. Two versions are compared only when marked equivalent.

**Why.** Otherwise a change in method looks like a change in the athlete.

**Trade-off.** Some history will not be comparable, and the product must say so.

**In the prototype.** Results from a different protocol version are set aside automatically.

## 11. Evaluation gates

**Decision.** Four steps before any AI feature affects an athlete: the fixed evaluation set, expert review, running silently beside the current version, then gradual release with a way to switch off.

**Why.** Each step finds a different type of failure. During this prototype, all the original Copilot tests passed while fresh wording still got past the safety screens. A test set written by the author of the rules is not enough.

**Trade-off.** Slower releases for AI features. Other features are not held back.

## 12. Minimum dataset for learned models

**Decision.** No learned model influences training until all of these are true:

- One written question, such as "which of two blocks suits this athlete?"
- Fair tests before and after, with recorded adherence
- A sample size from a power calculation based on the test's measurement error
- Accuracy measured on athletes the model has never seen
- Results checked for each sex, age group, position and level
- A clear improvement over the simple rule
- Consent that covers this use

**Why.** Growth, season and skill all change results. Without fair tests and adherence, a model learns noise.

**Trade-off.** Learned personalization comes later. The learning records that V1 collects are what make it possible.

## 13. Identity and tenancy

**Decision.** The athlete is the root of the record. A school, club or coach is linked by a grant with a purpose, scope and end date. Every row carries an athlete id. No organization field is added until it is needed.

**Why.** The brief wants a record that follows the athlete for years. If an organization owns the record, portability and consent must be rebuilt later.

**Trade-off.** A future institutional product must work through grants, which is harder to sell to a buyer who expects ownership.

## 14. Day-one security

**Decision.** The twelve requirements in [V1_PRD.md](V1_PRD.md#8-security-privacy-and-safety-requirements).

**Why.** Consent that was not recorded at collection cannot be added later. Access checks added to finished routes miss some of them.

**Trade-off.** Roughly the first month shows little on screen.

## 15. Team and cuts

**Decision.** Technical lead, backend and data engineer, AI engineer, product engineer, and a part-time platform and security owner. Contract a product designer, sports scientist, dietitian, mental performance specialist, safeguarding adviser and lawyer.

**Cut first:** avatar and immersive campus, wearable, depth in Leadership and NIL. Full order in the PRD.

**Trade-off.** The campus vision arrives in stages. The alternative is ten shallow buildings and no working loop.

## 16. Hardest to reverse

1. **Who owns the record, and what was agreed.** Wrong ownership or missing consent cannot be repaired by code.
2. **What is recorded with a measurement.** A result without its protocol, conditions and device can never be compared fairly.
3. **Version history.** If it is missing, old decisions cannot be explained.

The web framework, database, cloud and model provider are all cheaper to change than these three.

## 17. Decisions made while building

Questions the brief did not ask, which came up once the prototype ran.

| Question | Decision | Why | Cost to reverse |
|---|---|---|---|
| Optimizer | Exact branch and bound built in; OR-Tools CP-SAT optional | A day has fewer than ten needs, so an exact search is instant and needs no native dependency. CP-SAT is the path for multi-day and squad planning | Low: both read the same problem |
| Weights in the objective | In `policies/optimizer.yaml`, illustrative | They encode coaching judgment, which experts must set and approve | Low |
| Safety in the objective | Never. Hard limits remove options before the search | A weight can be outbid; a constraint cannot | High if done wrong, so not done |
| Conflicting safety evidence | Stays unresolved; cautious reading stands | Averaging a warning away is the failure that hurts athletes | Medium |
| Re-planning | Synchronous in the request; reactions through the outbox | A safety limit must not wait in a queue | Low: the events already exist |
| Event store | SQLite tables with an outbox now; a managed broker in production | Same envelope and idempotency keys, so the move changes transport, not meaning | Medium |
| Adaptation | Parameter changes inside expert-approved bounds; at a bound a coach reviews | Learning may tune a block; it may not invent one | Low |
| Language for results | "Changed during", with the kind of evidence and its probability; never "caused by" | A single athlete is not a controlled trial | Low |
| Where fusion runs | When the snapshot is built, before any rule | A conflict found after the limits were set cannot protect anyone | Low |
| Event identity | Unique per athlete; event id derived from athlete and key | Local keys repeat across athletes by design | Medium once data exists, so done now with a migration |
| A dead letter | Keeps its place until retried or explicitly skipped | Order is a promise; breaking it silently is worse than waiting | Low |
| State identity | A hash of the computed state, plus data revision and `valid_until` | Time changes the state without new data | Low |
| Consent boundary | Development consent covers block sessions and test-based estimates; daily coaching covers the daily plan | Each purpose names what it processes, and the code checks it where the processing happens | Low |
| Device authorization | Device-to-athlete registration as append-only records; one athlete per device | A signature proves who sent a request, not for whom it may write | Medium |
| Learned features in decisions | Only approved ones, only to add caution, bounded, with a minimum effect size | A statistically clear shift is not yet evidence of risk | Low |
| Optimality claim | Proven for the stated scope: hard limits plus the timeline's fixed windows, one day at a time | An honest scope is more useful than a broad claim | Low |
| Refusals | One error shape, `{detail, code}`, from one handler; services raise domain errors (`app/errors.py`) | Clients handle one shape, and routes stop translating exceptions one by one | Low |
