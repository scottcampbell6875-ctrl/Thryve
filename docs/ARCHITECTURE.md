# Architecture

How the prototype works and why. Related documents:

- [OPERATIONS.md](OPERATIONS.md): threats, security controls, failures, alerts, backup, tests and capacity
- [EDGE_CASES.md](EDGE_CASES.md): unusual cases, what the app does, and the test for each
- [DECISIONS.md](DECISIONS.md): choices for production, with trade-offs and cost to reverse
- [V1_PRD.md](V1_PRD.md): the proposed first release

## Built and planned

| Built, with tests | Planned |
|---|---|
| Daily loop, goal ranking, coordination, final check, replay | Expert-approved thresholds |
| An optimizer that proves the best combination for one day | Planning across a rolling week |
| Development loop: fair tests, blocks with their own prescriptions, results | Validated, calibrated models of how one athlete responds |
| Personal baselines and an athlete state, information only | Using either to add caution, after validation and expert approval |
| Consent, access checks, audit chain, export, erasure | Real sign-in, encryption at rest, row-level security |
| Copilot, check-in in plain words, weekly brief, model gateway | Trained safety classifier, people who respond |
| Simulated devices through adapters, signed integration endpoint | Real device connections, raw file storage |
| Domain events through an outbox, delivered in the app | A shared queue and workers |
| A scheduler in the app, and a health check that turns red when it stalls | Alerts wired to it, backups |

## Two loops on one record

```
                     append-only observations
                      │                    │
   DAILY LOOP: what should I do today?    DEVELOPMENT LOOP: is it working?
   snapshot → what is known?              fair-test check → gaps → training block
   → signals and limits                   → adherence → response → next decision
   → coaches propose                      → learning history
   → goals set the value  ◄───────────────── gaps and past results
   → optimizer chooses inside the limits
   → final check
   → versioned plan
                      │                    │
                      └── a block's session enters the daily plan as an ordinary coach option
                          so the daily limits can always shorten or remove it

goals, tasks, plan and gaps → next best action → Home, Copilot, journey
every change → domain event → outbox → notifications
```

## Components

| Part | Files | Responsibility |
|---|---|---|
| Web app | `web/` | Shows what the API returns. Holds no rules |
| Request checks and routes | `app/guard.py`, `app/routes/`, `routes/deps.py` | Valid request, rate limits, signed-in person, access check |
| Errors | `app/errors.py`, `app/main.py` | Services raise `NotFound`, `Forbidden`, `NotAllowed` or `Invalid`; one handler turns every refusal into `{detail, code}` |
| Services | `app/services.py` | Wires the store, engine and features together for the routes |
| Access and privacy | `app/access.py`, `app/privacy.py` | Consent, roles, sharing, export, erasure |
| Input | `app/adapters.py`, `app/integrations.py`, `app/trust.py` | Turns each source's message into standard readings. Checks signed device messages. Ranks how far a source is trusted |
| Daily loop | `app/profile.py`, `assessment.py`, `coaches.py`, `priorities.py`, `coordinator.py`, `optimizer.py`, `validator.py`, `engine.py` | Profile, limits, proposals, goal value, the chosen day, final check, replay |
| Sources that disagree | `app/fusion.py` | Weighs readings of one thing from several sources |
| Time | `app/scheduler.py` | Re-plans when time passes and nobody asks |
| Development loop | `app/development.py`, `prescription.py` | Fair tests, gaps, blocks, results, the block's session for today |
| Learning, information only | `app/baselines.py`, `state.py` | What is usual for this athlete, and an estimate of their state with its doubt |
| Events | `app/events.py` | Delivers domain events from the outbox to subscribers |
| Athlete features | `app/goals.py`, `actions.py`, `journeys.py`, `passport.py` | Goals, next actions, journeys, Passport |
| Setup and sessions | `app/onboarding.py`, `sessions.py`, `devices.py`, `sources.py` | Profile creation and onboarding, guided training sessions, device registration, the data sources view |
| Derived features | `app/features.py` | Trends and sustained shifts, and which of them may add caution |
| Demo | `app/demo.py`, `scenarios/` | Simulated history, scenarios and the demo clock |
| Language | `app/copilot.py`, `checkin.py`, `brief.py`, `narrator.py` | Understands and words. Calls Claude only through `app/ai.py` |
| Storage | `app/store.py`, `history.py` | Append-only history, transactions, fast reads |
| Checks shared by tests | `app/invariants.py` | The architectural invariants every plan must keep |
| Settings | `app/settings.py`, `key.py` | Private settings, and the API key from the computer's credential store |
| Rules | `policies/`, `knowledge/` | Thresholds, coaches, tests, blocks, weights, approved answers |

## Data model

| Data | Holds | Can it change? |
|---|---|---|
| Event | The original message from a person or device | Never |
| Observation | One reading: value, source, quality, when it was observed and when it arrived | Never |
| Record | A goal, task, block, consent, dispute or achievement change | Never. Current state is worked out from the list |
| Plan | One version of the day, its reasons, and what it was made from | Never. A change is a new version |
| Rule set | The full rules and coach files behind a plan, by fingerprint | Never |
| Domain event | One change, in a fixed envelope, with a gap-free sequence per athlete | Never. Its outbox row records delivery |
| Audit entry | Who did what, when, whether it was allowed, and the hash of the previous entry | Never |
| Notification | An athlete's or guardian's update feed, built from domain events | Rebuilt from the events |
| Athlete, person | Profile, links, the athlete's clock and next review time | Yes |
| Model call | Task, prompt version, result, time, tokens and cost. No text and no athlete | Added only |

How profiles and setup are stored, and the PostgreSQL design for production, are in [DATABASE.md](DATABASE.md).

Everything about an athlete is deleted only by a confirmed erasure, including their domain events and delivery state. Rule sets stay, because they hold no personal data.

## Access boundary

Every request for athlete data passes the same boundary:

```
signed session → linked to this athlete? → role allowed? → consent active? → shared with guardian? → audit → data
```

The answer is no unless every step says yes. Another athlete's data returns "not found", so the reply does not reveal that they exist.

**What is outside it:**

| Path | Why, and what protects it |
|---|---|
| The scheduler, `Engine.tick` | No person is asking. It checks coaching consent itself and writes its own audit entry |
| Startup, after a rule change | Same consent check. Not audited |
| `/api/integrations/events` | Devices, not people. Each message is signed with the source's key, and nothing arrives while coaching consent is off |
| `/api/demo/*` | Plays simulated data. Scenarios and time need a signed-in person and coaching consent. Reset needs neither. Not in the app when `THRYVE_DEMO_MODE=off` |
| `POST /api/profiles` | Creates a new athlete, so there is no athlete to check yet. Rate-limited, validated, capped in number, and gone when demo mode is off |
| `/api/people`, `POST /api/session` | Demo sign-in, so the list of people is public. Also gone when demo mode is off. An identity provider replaces both |
| `/api/review/*` | Reviewers only. People and athletes appear as codes |
| `/api/campus`, `/api/health` | No athlete data |

Before that boundary, `app/guard.py` checks the request itself. It must come from this site, stay under 256 KB, be JSON that can be stored, and stay within the caller's rate limit. Each request is logged with a reference, the route pattern, status and time. Athlete ids, names and content are never logged, because erasure does not reach log files. The security controls are listed in [OPERATIONS.md](OPERATIONS.md#security-controls).

## Main decisions

### Safety and privacy core

#### 1. Rules decide, the language model understands and explains

Training limits for a minor must be explicit, testable and repeatable. Signals, limits and conflict resolution are deterministic. Claude is used only where language is the problem: understanding what an athlete typed, and wording finished facts.

**Claude has no place to write an instruction.** The app copies every time, title, instruction and headline from the checked plan. Claude returns only a reason for each action, by its id. Those reasons, and all other wording, then pass two checks:

1. Fixed rules refuse new numbers, new activities, medical or clearance wording, and phrases that loosen an instruction, such as "optional" or "push through".
2. A second request compares the meaning with the approved text. Anything but a clear yes means that the coach's own words are shown.

The second check is also a model, so it can be wrong. That is acceptable only because the worst case is a misleading reason beside a correct instruction.

*Trade-off:* advice is limited to the options experts have written. That is the right limit until there is evidence to support more.

#### 2. Limits can only tighten

Blocked activities are combined and caps take the lowest value. Tests worsen each input step by step and confirm that the limits and the scheduled load never loosen. During development this test caught a real policy error: 10% asymmetry blocked high-intensity work, but 15% did not.

Time is the other way limits could loosen. Decision 3 covers it.

#### 3. Unknown is not normal, and silence is not recovery

Readings expire. Expired, missing and low-quality readings are reported and never used as proof that something is fine. A missing check-in adds a flag.

**How the athlete is and how much is known are two separate answers.** Readings are grouped in `policies/evidence.yaml`, because they do not matter equally:

| Group | Importance | Enough |
|---|---|---|
| Sleep and fatigue | Critical | Both |
| Movement: jump, first step, loading or ground contact | Critical | Any one |
| Food and fluids | Important | Any one |
| Recent training | Important | One |

If a critical group is missing, the athlete cannot be *Ready*. The day becomes *Unconfirmed*, with moderate work only, and the plan asks for what is missing. A missing important group only lowers confidence. One jump test a week is enough for movement, because Thryve should be useful without a wearable. The plan also lists risks that were never resolved, and whether a person has to look.

**A risk that a reading showed does not end when the reading expires:**

| Risk | Ends when |
|---|---|
| Pain | Someone reports that it has gone |
| Short sleep, high fatigue, uneven loading, longer ground contact | A newer reading replaces it |
| A drop in jump or first step | It expires after 7 days. Its limits also rule out the re-test, so holding it would never let the athlete show improvement |
| A missed meal, low fluids, a heavy session, a past game | Time passes |

*Trade-off:* an athlete who stops checking in stays limited until the next check-in. That takes seconds to fix, and the other mistake could hurt someone.

**Open question for experts:** today the athlete can say that pain has gone. Whether a qualified person should confirm it first is a medical and legal decision, not an engineering one.

#### 4. A second piece of code checks the finished plan

`app/validator.py` takes no part in making a plan. It works out the limits again from the readings and checks six things: approved actions only, limits, human decisions, budget, order and time. It also has one rule written in code, that nothing physical is planned while pain is reported, so a mistake in a rule file cannot remove it.

It repairs nothing. A plan with one problem is withdrawn. The athlete sees rest and a request to talk to the coach, and the error is logged.

*Trade-off:* a small fault costs a whole day's plan. Both parts also read the same rule files, so this catches faults in code, not a badly chosen threshold. Experts have to catch those.

#### 5. Each coach sees only what it declares

A coach's file lists the readings it may use, and loading fails if its rules use anything else. Recruiting stress is private: it removes pressure drills, but other coaches see only "private wellbeing signal". If the coach who owns a signal is switched off, the plan says that the signal is not covered. A guardian is not shown that a coach was switched on or off, because that could reveal the private signal.

### Planning the day

#### 6. Coaches propose ranked options, and hard limits come first

Coaches do not negotiate with each other. Each returns its preferred action and fallbacks. An option is a candidate for the day only if it passes every hard limit:

1. Blocked activities and the effort cap. A game warm-up skips the effort cap and the training budget, because it is part of playing. Blocked activities still apply
2. The shared training budget
3. Prerequisites, such as food before training
4. A timeline that cannot overlap, where nothing starts before the thing it depends on
5. A training block's weekly limit and spacing

Adding a coach does not add a pairwise integration with every other coach, and every rejected option leaves a reason. Which of the remaining candidates make up the day is decision 8.

#### 7. The athlete's goals decide what training is worth

Safety decides what is allowed. Goals decide what is worth doing with it. For each goal, `app/priorities.py` adds up a few visible points from `policies/goals.yaml`:

| What counts | Source |
|---|---|
| The athlete's own order | Their chosen goals |
| Distance to the target | The last fair test, in units of its error |
| What the last training block did | Learning history |
| A close deadline, or a close game for a game skill | Goal date and schedule |

- Only training needs trade places. Food, sleep, game-day work and every limit come first and never move.
- Training that serves none of the athlete's goals gets a small maintenance share.
- A goal that no coach can train is listed as such. The app does not pretend to work on it.
- Without consent for development history, only the order and the schedule count.

A test changes the goals in every assessment scenario and confirms that no limit changes.

*Trade-off:* the points are examples, like the thresholds. They are shown with their reasons so that they can be argued with.

#### 8. An optimizer chooses the day, inside the hard limits

`app/optimizer.py` turns every candidate from decision 6 into a value:

> value = benefit + goal alignment − load cost − uncertainty

Benefit falls with the need's priority and the option's rank among the options that apply today. Goal alignment comes from decision 7. An open block's session counts 1.5 times, so a rounding gain never trades away the training the athlete committed to. Every weight is in `policies/optimizer.yaml` and is illustrative.

An exact branch-and-bound search then picks at most one option per need, keeping prerequisites, inside the shared budget, and proves the answer is the best. When `ortools` is installed, `THRYVE_SOLVER=cpsat` (also `cp-sat` or `ortools`) runs the same problem through OR-Tools CP-SAT with one worker and a fixed seed. An unknown value stops the app at start-up instead of silently using the built-in solver. A second pass makes the choice among equal-value answers deterministic, so replay holds. Safety limits are never in the objective: an option that breaks one is not a candidate.

**Scheduling is part of the search.** The chosen combination is then placed on the day's timeline. If it does not fit, only *that combination* is cut off (a no-good cut) and the search runs again, so an option that did not fit beside one set of choices can still be chosen beside another. The first combination that fits is therefore the best one the timeline can hold. An earlier version banned the misfit option outright, which could lose the true best schedule. Each plan states exactly what the proof covers: every combination that keeps the hard limits and fits the timeline's fixed windows. Times inside a window are placed by rule, not optimized, and each day is optimized on its own. A full model with optional interval variables, no-overlap, precedence and multi-day frequency belongs in CP-SAT and is the next step.

**Why not one need at a time.** The earlier coordinator was greedy: it settled each need in priority order and never reopened a choice. With 300 units of training left (values made up, as in `tests/test_optimizer.py`):

| Option | Load | Value |
|---|---|---|
| Performance A, first in the queue | 300 | 70 |
| Performance B, its fallback | 150 | 60 |
| Skill work C | 150 | 55 |

Greedy takes A, which leaves no budget for C, for a value of 70. The optimizer takes B and C, which use the same 300 units, for 115.

Greedy is kept as the baseline (`method: greedy` in `policies/optimizer.yaml`), and every plan records both totals. **In all five scenarios they agree,** which is why the golden plans did not change. A day today has about two training choices, so the optimizer rarely matters yet. It is kept because it is cheap, proven correct by property tests against brute force, and it is the model that multi-day planning and validated session values will need. `GET /optimizer?budget=` shows what both would choose under another budget.

**Not yet:** multi-day planning. Weekly limits and spacing are already enforced across days, but each day is still optimized on its own. A rolling 7-day horizon is the next step and fits the same model.

#### 9. A training block changes the training

A block in `policies/interventions.yaml` is a prescription, not a label. Each has its own exercises with sets, reps and rest, a session length and effort, a weekly limit, a minimum spacing, and stop rules. While a block is open, `app/prescription.py` gives the daily engine that block's session:

- The session slot runs at the block's length and effort, and the plan shows its exercises.
- The coordinator does not offer it more often than the block allows, counting finished sessions, and the final check counts again.
- Stop rules are conditions, not sentences: a readiness signal (pain), a person asked to look, or Protect for several days in a row. The engine evaluates them on every plan. Any one pauses the session, says why, and the final check refuses a paused session that got through.
- The block reports planned load against the load its finished sessions actually carried.
- After a result, the next round adapts inside the block's approved bounds. An apparent decline makes it shorter and easier, and no clear change alters the exercises. At a bound, a coach must review. Adaptation never touches the daily limits.

- A block does not run on by default. Past its planned end and a grace period (`review_grace_days`, 7), its session pauses with "waiting for its review" until the athlete continues, changes or stops it.
- The block's session is development processing, so it runs only while development consent is active. Without it, daily coaching carries on with ordinary sessions.

Daily safety still wins. The block decides what the session is; readiness, the budget and the optimizer still decide whether it happens today. The block catalog is stored with each plan's rules, so a replayed plan gets the session that was prescribed then, even after the catalog changed.

#### 10. Sources that disagree are weighed, and a warning is never averaged away

`app/fusion.py` looks for one phenomenon measured by several sources, for example left/right loading from the insole, the camera, and "how do the legs feel". Each reading gets a reliability:

> R = quality × freshness × provenance × calibration × track record × directness

Quality is 1.0 for a good reading and 0.3 for a low one. Freshness decays with age. Provenance follows the channel: verified 1.0, connected 0.9, self-entered 0.6. Calibration is 1.0 when calibrated and 0.8 when unknown. Track record is the share of the last 42 days the source agreed with the cautious reading, and 0.8 with fewer than 3 readings. Directness is 1.0 for a direct measure, 0.7 for a related one and 0.6 for a subjective one.

If the phenomenon is **safety-critical** (`policies/fusion.yaml`), the conflict stays **unresolved**: the cautious reading stands, its limits stay, and the plan says that a person should look. Otherwise the conflict is settled toward the more reliable reading, and the rules still see both. Scenario 5 shows the first case: the insole says 17% asymmetry (R 0.84), the camera 6% (R 0.63), the athlete "normal" (R 0.41). The plan stays modified with no jumping, and a person is asked to look.

**Fusion comes before the safety rules, and works whichever source is worried.** Conflicts are worked out when the snapshot is built, so every assessment sees them before any coach proposes anything. The order is: observations, then fusion, then the assessment's limits, then the coaches and the optimizer, then the final check. An unresolved safety-critical conflict applies its own limits (`while_unresolved`: no jumping, sprinting, cutting or high intensity, and a review). This matters when the worried source has no rule of its own: sore legs against a normal insole still restrict the plan. The camera has its own asymmetry rules, matching the insole's. So the reverse of scenario 5 (insole 4%, camera 25%) blocks high-intensity work and asks for a review, instead of leaving the plan at Ready.

### Record, time and events

#### 11. Observations are append-only and the profile is calculated

Each observation keeps its source, device, quality, when it was observed and when it arrived. The profile is rebuilt for a point in time, so late data lands in the right place and a changed rule can be tested on old data.

**Replay.** Each plan stores how much history existed when it was made, and a fingerprint of every rule and coach file. The full text of those rules is kept too. `Engine.replay` uses both, so late data or an edited file cannot change the answer to "why did the plan say this?". The stored rules also carry the engine and feature-computation versions; a replay under different code logs a warning, because code itself is not stored. Plans made before this was added cannot be replayed.

SQLite triggers refuse updates and replacements, and refuse deletes unless an erasure request is recorded for that athlete.

Because the log only grows, the server keeps what it has already read and fetches only new rows. The saved copy belongs to one exact version of the log, so a new reading can never be answered with an old result. One process holds the database file, and a second one is refused, because it would not see the first one's copy.

*Trade-off:* this works for one server. With several, each athlete's work must go to one worker, or the copy must move to a shared table.

This is an immutable measurement log beside ordinary tables, not full event sourcing. Full event sourcing would add cost with little benefit for accounts, content or billing.

#### 12. Time is an input

A plan can become wrong when nothing new arrives: a check-in expires, a game comes closer, the day ends. Each evaluation therefore works out when the plan next needs review, using the expiry times and the game limits in the policy files. `Engine.tick(now)` re-plans only the athletes who are due and whose coaching consent is active. It skips the others until consent returns. A test walks five days in 15-minute steps and confirms that the assessment never changes before a review was due.

**One clock provider.** In the demo, each athlete has a simulated clock that moves only when the demo moves it. Outside demo mode, `build_services` gives the store the wall clock, and every "now" (a ticked task, a freshness check, the athlete's age, the distance to a game) comes from it, even for an athlete the scheduler has not visited. Simulated time cannot be sent from outside demo mode.

`app/scheduler.py` runs it in the background from the moment the app starts, once a minute. The health check returns 503 "degraded" if the scheduler should be running and has not finished a pass for three periods. Nothing is wired to that signal yet. In the demo, time is simulated and stands still. **Play** lets the same scheduler move it by an hour every two seconds, and the plan changes without a request. One thread is right for one process. [OPERATIONS.md](OPERATIONS.md#target-design) describes the design for many.

#### 13. An action happens completely or not at all

Every change that checks something first and then writes does both in one transaction. Examples are opening a goal, starting a block and confirming an erasure. If the app's own event is refused halfway, the whole action is undone.

**Optimistic concurrency.** The athlete state has a revision: a hash of the computed state. Data alone does not define the state. The same records give a different state when time passes, because a reading expires or a game comes closer. So the revision changes in both cases, and stays the same when nothing changed. The state also reports its data revision (observations plus records), the athlete's latest event sequence, the policy version, when it was evaluated and `valid_until`, the next moment it will change on its own. A write may send `If-Match: <state revision>`, the ETag of `GET /state`. If the state has moved on, the write is refused with 412 and the current ETag.

#### 14. Every change is a domain event, delivered through an outbox

Every observation, rejection, record and plan change appends an `AthleteEvent` to `domain_events` in the same transaction as the change:

- **Envelope:** event id, athlete, type, source, time observed and received, schema version, correlation id, and a gap-free sequence.
- **Outbox:** the transaction also writes a row to `outbox`, so a rolled-back change leaves no event behind.
- **Types:** ObservationReceived, ObservationRejected, AthleteStateUpdated, ReadinessChanged, RiskDetected, DataConflictDetected, RecommendationGenerated, RecommendationInvalidated, HumanReviewRequired, ScheduleChanged, TrainingCompleted, TaskUpdated, ConsentGranted and ConsentRevoked.

`app/events.py` delivers events to subscribers in a background thread:

- **Identity is per athlete.** Idempotency keys are unique per athlete (`UNIQUE (athlete_id, key)`), and the event id is derived from athlete and key. Before this, two athletes with the same local key ("plan:1") shared one slot and the second athlete's event was silently dropped. Schema 6 migrates older files.
- **Idempotency:** a `handled` table records which handler processed which event, keyed by handler, athlete and event id.
- **Order:** events are kept in order per athlete. Events behind a failing one wait.
- **Retries:** a failure is retried with backoff (2 s doubling to 5 min). Deadlines are wall-clock times, so they survive a restart. After 5 attempts the event becomes a dead letter, and **it keeps its place**: that athlete's later ordered events wait until a reviewer retries it or explicitly skips it. A retried event therefore never runs after a later one. Only types listed as independent (`ObservationRejected`) neither wait nor hold others back.
- **Recovery:** reviewers can retry dead letters, skip one with an explicit decision, and rebuild a projection from the history.

The first subscriber is the notifications projection, which writes the athlete's and the guardian's update feeds. The guardian feed holds schedule, safety and consent only.

**Why re-planning stays synchronous:** a new reading must change the plan before the request returns. A safety limit that waits in a queue could arrive after the athlete has trained. Events carry the reactions (notifications, and in production analytics, outreach and model features), not the safety decision.

### Language and the model

#### 15. Copilot answers from the record, not from a model

```
question → safety screens → topic (Claude if allowed, else keywords) → facts for that topic → approved, in-date knowledge → structured answer → optional wording
```

Screens for crisis, abuse, emergencies, pain, clearance, eating and substances run first and stop normal coaching. Answers separate facts, conclusions and suggestions, and name their sources. Questions are never stored. They go to a model only if the athlete and guardian agreed to that, and never when a screen already matched.

Claude chooses from a fixed list of topics and safety stops. It cannot write the answer at this step, so an instruction hidden in a question can at most select the wrong topic. It can add a safety stop, never remove one.

**Check-in in plain words** follows the same idea. Written rules read common phrases, and Claude can find more. Each reading must quote the athlete's own words, and a number must be in the quote. If the two disagree, the more careful value wins. Neither can report that pain has gone. Words that match a safety screen, such as pain, are read by rules only and never sent. The athlete confirms the list before anything is saved, and it then passes the same validation as any other check-in.

**The weekly brief** is counted from the record. Claude may turn it into a paragraph, which is refused if it adds a number, changes what a number measures, or says that one thing caused another.

*Trade-off:* it answers fewer questions than a chat model. Keyword screens are also only a minimum, and without a model they are the only screen. Fresh wording got past them during development even though every written test passed. Production needs a trained classifier, clinical and safeguarding review, and people who respond.

#### 16. One gateway for every model call

`app/ai.py` is the only code that calls Claude. Each job is a versioned task with its own prompt and output type.

| Control | What it does |
|---|---|
| Consent | Reading typed words and wording finished text are separate choices. Both people must agree |
| Consent at the last moment | Asked again right before every outbound call, including the verification call, inside one transaction |
| Less data | Names and contact details are removed from typed words. A guardian's copy never uses a model |
| Output check | The output must fit its type, then pass that job's own check. Otherwise it is dropped |
| Failure | Every job has a result without a model. After three failures in a row, calls pause for a minute |
| Call limits | A daily limit on all calls, and one for each athlete so that nobody can use everyone's share. Calls are reserved under a lock before they are sent, counting the ones still in flight. A wording job and its verification count as two |
| Cost limit | Each call's cost is reserved against a daily cap (`THRYVE_AI_DAILY_COST_USD`, default 5 USD) before it is sent |
| Prompt versions | Each prompt is identified by its version and a fingerprint of its instructions and output contract, so a changed prompt shows in the trace |
| Trace | Task, prompt version, model, result, time, tokens and cost. Never the text |
| Report | `/review/ai/report` shows, per prompt, calls, share used, p50 and p95 latency and cost, plus the offline adversarial evaluation of the output guards |

*Trade-off:* strict checks sometimes reject good wording. In the last live run, 1 of 4 plan explanations was refused. The plain version is always ready, so the cost is style, not safety.

### Learning: information first, decisions only when approved

#### 17. A result counts only if the test was fair

Each test has a protocol version and a typical measurement error. A result taken with little sleep, high fatigue, heavy training the day before or pain is kept and shown, but not compared. A change no larger than the error is "no clear change". Low adherence or no fair re-test is "not enough evidence".

In the assessment, the athlete's vertical jump falls from a baseline of 32 inches to 28. It was measured after five hours of sleep, with fatigue at 8 out of 10. That one result leads to two different conclusions. The daily loop uses it at once as a reason to protect the athlete. The development loop refuses to call it a training failure.

*Trade-off:* the product often says that it does not know yet. That is more useful than a wrong conclusion that changes someone's training.

#### 18. Personal baselines inform and never decide

`app/baselines.py` learns what is usual for this athlete: the median of the last six weeks of each numeric reading, and a robust spread that never falls below the measurement's typical error or the step of a whole-number scale. A reading more than 2.5 spreads away, with at least five earlier readings, is "unusually high" or "unusually low for you". In scenario 2, 5 hours of sleep is unusual against this athlete's usual 6.5 to 9.5, and 18% asymmetry against their 3.5 to 6.5%.

It is shown next to the plan, to the athlete only, because it is an inference about them. It never enters the plan. A learned estimate may one day add caution, but only after it is validated on real athletes and qualified people approve that use. It may never relax a rule.

#### 19. The athlete state is a model with its doubts kept

`app/state.py` builds an athlete state from the same records the plan uses. It keeps observed values, trends, estimates and uncertainty apart, across five domains: physical, recovery, psychological, nutrition and skill.

- **Tests:** a Kalman local-level filter weighs each fair result against the protocol's measurement error and gives an ability estimate ± 1 SD. Unfair tests stay out.
- **Daily reports:** an EWMA shows the drift.
- **Usual range:** median and MAD (median absolute deviation), as in decision 18.
- **Shifts:** a two-sided CUSUM compares the last 7 days with the athlete's own earlier level. It caps each day's effect and needs a run of 3, so one odd day is not a shift.
- **Also included:** training load (acute and chronic, as information only), competition, unresolved risks, conflicts and missing data.

`GET /state` returns the state with its revision as an ETag (decision 13). Only the athlete sees it, because it is an inference about them. Old evidence is not treated as precise: the Kalman band keeps widening from the last test to today, and confidence falls with it. Test history is development data, so without development consent the state shows no ability estimates.

*Trade-off:* these methods are standard, but every parameter is an example and none is validated on real athletes.

#### 20. A derived feature reaches a decision only when it is approved, and only to add caution

`policies/features.yaml` says what each derived feature may decide:

| Feature | Status | Effect |
|---|---|---|
| Sustained fatigue rise (CUSUM, at least 2 points) | May add caution | Effort cap 1 lower |
| Sustained sleep drop (CUSUM, at least 1 hour) | May add caution | Training budget 10% lower |
| Kalman ability estimates | Development only | Size gaps; never daily limits |
| EWMA trends, personal baselines | Information only | None |

The loader enforces the boundaries. Only an approved shift on a named metric and direction can change a plan. It must name its approver, its evidence and a minimum size of change, because a statistically clear shift of one point on a 10-point scale is not a reason to change training. Its effect is capped at 2 effort points or 25% of the budget. Nothing can loosen a limit. Like a held signal, an approved shift keeps acting until newer readings end it, so silence never loosens a limit. The State page shows each feature's status and whether it is acting today. The approvals in this repository are simulated; real ones name the validation study behind them.

## Moving to production

### Real sensors

- Each vendor gets an adapter that outputs the same canonical metrics. New metrics are added to the catalog with a unit, valid range and expiry.
- Raw files go to object storage, with only derived values in the database. Vendor metrics stay separate from metrics Thryve calculates.
- Record device, firmware and protocol versions. Do not compare readings across versions until they are shown to be comparable.
- The signed endpoint already checks signatures and event ids make retries safe. Production still needs a queue in front of it, retries and a place for failed messages.
- **Authentication is not authorization.** A valid signature proves which integration sent a request, not that it may write for the athlete it names. The signed body names the device, and the device must be registered to that athlete (`app/devices.py`; athletes manage this under Family and privacy). A device belongs to one athlete at a time. Releasing it revokes it at once, and every accepted write is audited with integration and device. Keys have ids, so a new key can be added before the old one is retired. A key can be revoked at start-up or at run time. Production adds per-partner keys in a secrets manager and device attestation.

### More coaches

- Most are a new policy file. The Mental Performance Coach in this repository is one.
- A coach can also be code, including a model-backed one. It still only proposes, and the same limits and the final check apply.
- Each coach needs its own test set covering correctness, scope, escalation and data leakage before release.

### Data security

The prototype has signed demo sessions, guardian links, consent by purpose, one access check, a chained audit log, export, and erasure that needs both athlete and guardian. Sign-in is a list of demo people with no password, so it does not protect real data. Before any real data:

- A managed identity provider, and a defined handover of control as the athlete comes of age. Legal counsel sets the actual requirements.
- Row-level security in the database as a second barrier behind the API check.
- Encryption in transit and at rest, with separate keys for sensitive categories.
- Backups and derived copies must also be erased. Encrypting each athlete's data with their own key makes this practical, because destroying the key makes every copy unreadable.
- Send the minimum to model providers. The prototype omits the name, athlete id and private signals, and needs separate consent before it sends anything. Training on athlete data needs separate, explicit consent.

### Athlete safety

- Policies are owned and approved by qualified experts, and every plan records the policy version that produced it.
- A changed policy is replayed against past data, then run in the background, then released gradually.
- Review flags need an owner, a deadline and an escalation path. Here they are only displayed.
- Pain takes physical training out of the plan until someone reports that it has gone. Copilot points to a person for pain, eating and crisis messages, but the prototype contacts nobody. Production needs a staffed response.
- Monitor for false reassurance as well as over-restriction. The product never clears an athlete to play.

### 100,000+ athletes

One server handled about 420 audited reads per second on a laptop, and 100,000 athletes could need about 580 at peak, plus 350 sensor events. Every read writes an audit row, so reading the app creates more writes than the sensors do. The first steps are therefore to move audit writes out of the read path and to use Postgres partitioned by athlete. Assumptions, measurements and the full order are in [OPERATIONS.md](OPERATIONS.md#capacity).

The choices that are hardest to reverse are listed in [DECISIONS.md](DECISIONS.md#16-hardest-to-reverse).

## Known limitations

- Thresholds have no scientific validation.
- The athlete can report that pain has gone without anyone checking.
- A drop in jump or first step stops limiting training after 7 days, even without a new test.
- Test errors, training blocks, optimizer weights, goal points, evidence groups and fusion factors are examples. No expert has reviewed them, and nobody has shown that they pick the best training.
- Claude has been tested live on only 42 short cases written by the author. That shows the connection works, not how well it understands real athletes. `python -m app.evals --live` repeats the test.
- Removing the athlete's name from typed words does not remove other people's names.
- Fixed wording rules catch only listed phrases, and the second check is itself a model. Neither proves that a sentence is true.
- Completion is what the athlete ticks. Nothing verifies it.
- The optimizer proves the best combination for the timeline's fixed windows, one day at a time. It does not optimize exact times or plan across days.
- The two approved features have simulated approvals. Their thresholds and effects are examples.
- Without a model, Copilot matches keywords, so unusual wording can reach the wrong topic or miss a safety screen.
- Ticking a meal counts as eating before training, but it does not update the nutrition readings.
- Signals such as poor sleep and high fatigue are counted separately although they overlap.
- Policies load at startup, so a rule change needs a restart.
- Signal quality counts only as good or low, both in the profile and in fusion. Outside the groups in `policies/fusion.yaml`, two devices that disagree at the same moment are settled by trust, then time, then arrival order.
- Personal baselines assume a stable athlete. A growth spurt or an injury changes what is usual, and the method does not detect that.
- A planned action whose time passes without a tick stays in the plan as it was. The app does not guess whether it was done.
- Each day is optimized on its own. Weekly limits are enforced, but the week is not planned.
- The scheduler and event delivery are threads in one process. The health check turns 503 when the scheduler stalls, but no alert is wired to it.
- Rate limits are kept in memory in one process. Several servers would need a shared store, such as Redis.
- Free-throw and shooting goals have training but no test yet, so progress toward them is not measured.
- Review flags are displayed but nobody is assigned to them.
