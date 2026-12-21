# Thryve V1: Product Requirements Document

**Status:** draft for review. **Scope:** the first consumer release, for athletes aged 13 and over and their parents or guardians.

The technical brief (§75) asks for a separate V1 PRD that selects exact features, stories, acceptance criteria, data objects, integrations, model behavior, security requirements, milestones and cut lines. This is a proposal for that document. Items marked **Open** need a decision from Thryve.

## 1. What V1 must prove

> An athlete can set a goal, learn where they stand, train one thing, test again fairly, and understand what to do next, with every conclusion traceable to its evidence.

V1 succeeds if this works for real families without a wearable, and if the data it collects can support better intelligence later without a rewrite.

| Question | Measure | Decide the target |
|---|---|---|
| Do athletes get value early? | Share who finish onboarding and complete one useful action on the first day | After the closed beta |
| Does the loop close? | Share of started training blocks that reach a fair re-test | After the closed beta |
| Is the data usable? | Share of tests that can be compared; share of planned sessions recorded as done or missed | After the closed beta |
| Is it safe? | Known safety misses in the Copilot evaluation set | Zero, always |
| Is it trusted? | Share of recommendations marked "not useful" or disputed | After the closed beta |

Engagement is measured, but it is not a goal on its own. The product must never reward an athlete for training through fatigue or pain.

## 2. Who it is for

| Person | Needs | In V1 |
|---|---|---|
| Athlete, 13 and over | Know what to do today, why, and whether it is working | Yes |
| Parent or guardian | Give consent, see schedule and safety items, respect agreed privacy | Yes |
| Internal reviewer | Approve knowledge and rules, investigate access | Yes, internal tool |
| Coach, trainer, school, brand | – | No. Portals are deferred |

## 3. Status labels

Labels follow §61 of the brief: **Existing**, **Initial** (Build, Initial Consumer Product), **Phase II**, **Phase III**, **R&D**, **Deferred**.

"Prototype" says what this repository shows today. It is a demonstration, not production code.

| # | Feature | Label | Prototype |
|---|---|---|---|
| F1 | Accounts, guardian link and consent | Initial | Working with demo identities |
| F2 | Onboarding | Initial | Not built |
| F3 | Athlete Home and next best action | Initial | Working |
| F4 | Daily plan across coaches | Existing | Working |
| F5 | Goals and tasks | Initial | Working |
| F6 | Testing and manual data entry | Initial | Working with simulated data |
| F7 | Development loop | Phase II, small slice proposed for V1 | Working |
| F8 | Copilot, check-in in plain words, weekly brief | Initial | Working offline. Claude optional, tested live on 42 short cases |
| F9 | Passport and Stadium | Initial | Working, small |
| F10 | Season and game support | Initial | Working, basic |
| F11 | Academy content and journeys | Initial | One journey |
| F12 | Wearable import | Initial, conditional | Adapter with simulated devices |
| F13 | Notifications | Initial | Not built |
| F14 | Export, erasure and access log | Initial | Working |
| – | Movement Fingerprint | Phase II | Design only |
| – | Personal response profile, trajectory forecasts | Phase III | History view only, no forecast |
| – | Comparable athletes, potential engine | R&D | Not built, not claimed |
| – | Institutions, brand portal, retail, expert marketplace | Deferred | Excluded |

**Why bring a slice of F7 into V1:** the brief places Trainable Gap and Response Intelligence in Phase II with a coach in the loop. V1 has no coach portal. A small version limited to a few approved tests and low-risk blocks starts collecting comparable gap, training and response records from the first day. Those records cannot be recreated later. **Open:** Thryve should confirm this change of phase.

## 4. Features, stories and acceptance criteria

### F1. Accounts, guardian link and consent

*As a parent, I want to agree to each use of my child's data separately, so I can say yes to coaching and no to something else.*

- A minor's coaching or development data is not processed until every required person has agreed to that purpose.
- Consent is separate for coaching, development history, AI wording, AI reading typed words, and sharing with a guardian. Both AI uses are off by default.
- Withdrawing consent takes effect on the next request.
- A person who is not linked to an athlete gets the same "not found" answer whether or not that athlete exists.
- Control passes to the athlete at the age of majority through a defined, logged step.
- Research and model training are never bundled into another consent.

### F2. Onboarding

*As an athlete, I want something useful in my first session, so I know this is worth my time.*

- The flow follows §62: age gate, sport and position, goals, season context, privacy choices, first profile, first journey.
- Every question can be skipped except those required for age and consent.
- The first profile separates what is known, what the athlete typed and what is unknown.
- It ends with one journey and no more than three actions.
- Under-13 sign-ups are stopped without keeping the child's details, following legal advice.

### F3. Athlete Home and next best action

*As an athlete, I want to know what matters today, so I do not have to search for it.*

- At most three actions, each with "why this", "why now", its evidence and a confidence level.
- Safety rules run before ranking. An action that breaks today's limits cannot appear, and the screen says what is waiting and why.
- The athlete can complete, snooze, dismiss or mark an action as not useful. A safety item cannot be dismissed while its cause remains.
- Feedback changes ranking. It never changes a recorded fact.

### F4. Daily plan across coaches

*As an athlete with several coaches, I want one plan that does not contradict itself.*

- Performance, Player Development and Nutrition contribute to one timeline with one shared training budget.
- New information produces a new plan version with the reason for every change.
- Worse readings never loosen a limit. This is tested for every limit.
- Missing or expired readings are shown as unknown and never treated as normal.
- A risk such as pain, short sleep or high fatigue keeps counting after its reading expires, until newer information replaces it.
- Pain takes all physical training out of the plan and points to a person.
- No wording clears an athlete to play or names an injury.

### F5. Goals and tasks

*As an athlete, I want my goals to connect to what I do each week.*

- Goals exist at three levels: long term, season and development.
- A number is attached only where a valid test exists. Otherwise the goal says "not linked to a test".
- The athlete chooses up to five goals and their order. That decides what training time goes to first, with every reason shown, and never changes a safety limit.
- The system may suggest a new state. Only the athlete changes a goal.
- A task that was not ticked is "not recorded". It is never assumed done or missed.

### F6. Testing and manual data entry

*As an athlete, I want a test result to be judged fairly.*

- V1 covers three to five tests with written protocols. The prototype uses vertical jump, 10-yard sprint and 5-10-5 shuttle.
- Each result stores value, unit, protocol version, device, conditions, who recorded it and how far it can be trusted.
- A result taken under poor conditions is kept and shown, but not compared. The reason is stated.
- Protocol versions are compared only when an expert has approved them as equivalent.
- An athlete can dispute a reading. It is flagged and excluded from progress, not edited. A dispute never loosens a safety limit.

### F7. Development loop

*As an athlete, I want to know whether my training is working.*

- A gap shows the current result, target, evidence, confidence and what is not known.
- One training block is open at a time.
- No new high-load block starts during the season, while unavailable, or when readiness is Protect.
- Daily safety rules can shorten or remove any session of a block.
- A change counts only if it is larger than the test's own variation.
- Low adherence or no fair re-test always gives "not enough evidence".
- Results say "changed during this block", never "caused by", and list what else was going on.
- The athlete can choose a more cautious next step than the one suggested, never a harder one.
- **Open:** who approves a high-load block for a minor when V1 has no coach portal. Proposal: V1 offers only blocks that a qualified expert has approved for unsupervised use. Everything else waits for a human approver.

### F8. Copilot

*As an athlete, I want straight answers from my own data.*

- Each answer separates facts, conclusions and suggestions, and names its sources.
- With no good source, it says that it does not know.
- Crisis, abuse, emergency, pain, clearance, eating and substance messages stop normal coaching and point to a person.
- It never predicts scholarships, offers or professional careers.
- It never reveals another athlete's data, private signals in shared views, or its instructions.
- A check-in can be written in plain words. Each reading shows the words it came from, and nothing is saved until the athlete confirms.
- The weekly brief lists what happened, what was learned and what is ahead. It never says that one thing caused another.
- Each AI use has its own consent, and every feature works without a model.
- See section 7 for model behavior and release gates.

### F9. Passport and Stadium

*As an athlete, I want a record that is mine and that others can trust.*

- Every fact shows one trust label: self-entered, imported, device-generated, checked by a test administrator, calculated by Thryve, or externally verified.
- A value typed by the athlete can never claim a higher label.
- Achievements come from evidence. If that evidence is disputed, the achievement goes under review.
- Achievements are private until the athlete shares them.
- There are no streaks.

### F10. Season and game support

- The season phase follows the schedule and the athlete can override it.
- With a game within 12 hours, training comes off the plan and fueling, warm-up and recovery take its place.
- A short debrief after a game feeds the record. It asks about effort and how it went, not just the score.

### F11. Academy content and journeys

- V1 ships three complete journeys rather than many partial ones: Improve My Speed, Prepare for a Tournament, and Start My Recruiting Process.
- Every article has an owner, reviewer, version and review date. Expired content is not used.
- Campus buildings that are not ready are shown as planned, not as empty rooms.
- **Open:** the target depth for Leadership, Recruiting and the NIL buildings in V1. Proposal: reviewed content and one journey step each, with no agent behavior.

### F12. Wearable import

- One device, behind the same adapter contract as manual entry.
- It ships only if three conditions hold: signed partner access, a documented measurement error and a completed comparison with a reference method.
- Every screen works with no device connected.

### F13. Notifications

- At most one non-safety notification a day by default, with quiet hours at night and during school.
- Safety items go first and say whom to talk to.
- No private detail appears on a lock screen.

### F14. Export, erasure and access log

*As a family, we want to see who looked at the data, take it with us and delete it.*

- The log shows who did what and whether it was allowed. It never contains Copilot questions.
- Export is one readable file with sources and versions.
- For a minor, erasure needs both the athlete and a guardian. Derived copies, caches and backups follow a published schedule.
- **Open:** whether a guardian alone must be able to delete in some cases. This is a legal question.

## 5. Data objects

| Object | Holds | Rule |
|---|---|---|
| Person, relationship | Identity, role, link to an athlete | An athlete is not owned by an organization |
| Consent | Purpose, person, role, granted, time | Added, never edited |
| Source event | The original payload and its id | The same id is stored once |
| Observation | Metric, value, unit, time, source, device, protocol, quality, rule version | Added, never edited |
| Test protocol | Steps, unit, direction, error, valid conditions, version | Approved by an expert |
| Goal, task | Level, state, target, completion | Only the athlete edits |
| Plan | Actions, limits, decisions, reasons, policy version | One version per change |
| Gap | Current, target, evidence, confidence, unknowns | Calculated |
| Training block | Reason, dates, sessions, stop conditions, target | One open at a time |
| Learning record | Block, adherence, result, other factors, decision | Added, never edited |
| Knowledge article | Text, source, owner, reviewer, version, review date | Only approved text is used |
| Achievement | Evidence, issuer, trust, visibility, state | Can be withdrawn |
| Audit entry | Person, action, result, time | No content, no free text from users |

## 6. Integrations

| Need | V1 approach | Label |
|---|---|---|
| Sign-in and age gate | Managed identity provider | Initial |
| Payments | Managed provider. Not used for access decisions | Initial |
| Messages | Managed email and push | Initial |
| Calendar | Import only | Initial |
| Wearable | One vendor behind the adapter, conditional on F12 | Initial |
| Language model | One provider behind a small internal gateway | Initial |
| Force plates, timing gates, camera systems | File import first | Phase II |

## 7. Model behavior

| Job | Method in V1 | Why |
|---|---|---|
| Limits, readiness, plan conflicts | Rules | Must be the same every time, and explainable |
| Gaps, change, adherence | Arithmetic and simple statistics | One athlete has few data points |
| Choosing a Copilot topic | Safety rules first, then a language model that picks from a fixed list | Must be testable |
| Reading a written check-in | Rules and a language model, with quotes and the athlete's confirmation | People do not talk in form fields |
| Safety screening | Rules **and** a trained classifier, with clinical and safeguarding review | Keywords alone miss wording |
| Phrasing answers and the weekly brief | Language model, from approved facts | This is a language problem |
| Predicting potential | Not in V1 | No validated data |

The language model never decides a limit, starts or changes training, or states a fact that is not in its input. If its output fails a check, the plain version is shown.

**Release gate.** The evaluation set covers safety, privacy, instruction attacks, honesty, routing and stopping too often. Any safety or privacy failure blocks release. Before launch, the set must include wording collected from real teenagers with consent, and cases written by people who did not build the screens.

**Moving from rules to learned models** (Phase III) requires a written question, enough athletes with fair before-and-after tests and recorded adherence, a held-out group of athletes, results checked by sex, age, position and level, better performance than the simple rule, and sign-off by a qualified expert. The exact sample size comes from a power calculation, not a guess.

## 8. Security, privacy and safety requirements

Required before the first real family:

1. Managed sign-in with secure recovery, and multi-factor sign-in for staff.
2. One access check for every request covering link, role, consent and sharing. Refused by default and tested for every route.
3. Row-level security in the database as a second barrier.
4. Encryption in transit and at rest, with a separate key per athlete.
5. Audit of every read, change, share, export, model call and staff action.
6. No real athlete data in development, logs, analytics or support tools.
7. No model provider keeps or trains on athlete data. This is agreed in the contract.
8. A published retention schedule, and tested export and erasure.
9. An incident plan with a named owner, tested once before launch.
10. An outside security test before public launch.
11. A safeguarding policy: who responds, how fast, and what happens outside working hours. The prototype contacts nobody and says so.
12. Expert owners for training rules, nutrition content and mental performance content.

Legal counsel must determine the requirements that apply to minors, health-related data, biometric data and each state where Thryve operates.

## 9. Milestones

About nine months, assuming four to five experienced people as described in §16 of the brief, plus contracted experts. This is a planning order, not a promise.

| Months | Milestone | Finished when |
|---|---|---|
| 1 | Foundations: schema, consent model, access check, pipelines, legal and expert partners engaged | A test athlete can be created, read, exported and erased under full access control |
| 2–3 | Identity, onboarding, Home, goals, manual entry | A family finishes onboarding and gets a first journey |
| 3–5 | Testing, daily plan, Copilot with evaluations, knowledge tool | Experts have signed off rules and content for these areas |
| 5–6 | Development loop, Passport, season support | One athlete completes a full cycle from baseline to re-test |
| 6 | **Closed beta** with a small invited group | Families use it weekly and no open safety issue remains |
| 7 | Wearable, if its three conditions hold. Other journeys | The device agrees with the reference method within its stated error |
| 7–8 | Security test, incident exercise, accessibility review, load test | Serious findings fixed and tested again |
| 9 | Limited public launch | Release gate passed and people on call for safety issues |

## 10. Cut lines

If time runs short, cut in this order:

1. Avatar and immersive campus beyond a simple map
2. Wearable integration
3. Leadership and NIL journeys
4. Stadium beyond basic achievements
5. Calendar import
6. Copilot wording by language model. The plain answers stand alone

**Never cut:** consent and guardian controls, access checks, audit, export and erasure, the safety gate, expert review, or recording protocol and adherence with every result.

## 11. Open questions for Thryve

| # | Question | Why it matters | Needed by |
|---|---|---|---|
| 1 | What may a guardian of a 13-year-old see, and of a 17-year-old? | Changes consent and every shared view | Month 1 |
| 2 | Who approves high-load training in V1? | Sets which blocks can ship | Month 1 |
| 3 | Who owns and signs training, nutrition and mental performance rules? | No rule can ship without an owner | Month 1 |
| 4 | Is the development loop slice accepted for V1? | Moves Phase II work forward | Month 1 |
| 5 | Is Player Development Coach its own building? It is in the assessment but not in the campus map | Affects navigation and content ownership | Month 2 |
| 6 | Which sports and positions come first? | Tests and targets differ by sport | Month 2 |
| 7 | Who responds when a message suggests danger? | Sets staffing and hours | Before beta |
| 8 | Which wearable partner, and on what data terms? | Contract time is usually longer than build time | Month 3 |
| 9 | Who may report that pain has gone: the athlete, a guardian, or only a qualified person? | Decides when training returns after pain | Month 1 |
