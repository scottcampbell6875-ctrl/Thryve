# Operations, security and scale

How Thryve can fail, how it is protected and tested, and what it needs before real athletes use it. **Built** means it works in this prototype and has a test. **Planned** means design only.

## Threat model

The most sensitive assets are a minor's health signals, their typed words, and the plan itself, because a wrong plan can cause harm.

| Threat | Protection today | Still needed |
|---|---|---|
| Someone signs in as the athlete | None. Sign-in is a list of demo people | Managed identity provider, device checks |
| A linked adult looks at or controls too much | Sharing is the athlete's choice, private signals are hidden, and the athlete sees who looked | Legal input on rights by age, and a way to unlink an unsafe adult |
| Another user guesses an athlete id | One access check on every athlete route. The reply is "not found" | Row-level security in the database |
| An athlete submits false readings to get harder training | Baselines need a test administrator. Typed values never get a higher trust label | Checks for unlikely changes |
| Instructions hidden in typed words | The model picks from fixed lists, and the athlete confirms readings | Wider attack tests |
| Private data leaks through the model provider | Separate consent, names removed, and words that match a safety screen are never sent | Provider agreement, retention terms |
| Someone edits history | Triggers refuse update, delete and replace. The audit log is a hash chain, so `/review/audit/verify` shows a change or removal made around the app | A person with the database file can still remove the triggers and rewrite the whole chain. Needs restricted access and signed log exports |
| A changed rule file loosens safety | Every plan stores a fingerprint of its rules. Tests check that limits only tighten | Expert approval before release, signed releases |
| Keys or files are stolen | The API key is in the computer's encrypted credential store, not in the project. The submission builder stops if it finds a secret | Encryption at rest, a secret manager, key rotation |
| Demo doors are left open | `THRYVE_DEMO_MODE=off` removes them from the app | Make off the default once real sign-in exists |
| A fault in planning code gives an unsafe plan | Separate code checks every plan and withdraws a bad one | Alert on every withdrawal |
| A forged device message | Integrations sign each message with a per-source key, within 5 minutes. A source can send only its own kind of data | Per-partner keys in a secret manager |
| A genuine integration writes for the wrong athlete | The signed body names the device, which must be registered to that athlete; one athlete per device; release revokes at once; each write audited with the device | Device attestation and partner contracts |
| Too many requests | 256 KB limit per request. Rate limits per caller, answered with 429 and Retry-After. Daily model call and cost limits | Limits shared across servers, and protection against floods at the gateway |

## Security controls

Built and tested in `tests/test_security.py`:

- **Signed integrations.** Devices and partner systems post to `/api/integrations/events`. Each request carries HMAC-SHA256 over "timestamp.body" with a per-source key, within 5 minutes. Every failure gives the same answer. A source can only send its own kind of data, and nothing arrives while coaching consent is off.
- **Device authorization.** The signed body names the device; it must be registered to the athlete named (`GET/POST/DELETE /athletes/{id}/devices`). Unknown athlete and unregistered device get the same 403. Keys carry an id (`X-Thryve-Key-Id`) so they can be rotated, and can be revoked (`THRYVE_INTEGRATION_REVOKED`).
- **Rate limits.** Token buckets per caller, set in `app/guard.py`: 600 requests a minute, 120 writes a minute, and 20 sign-ins a minute per address. Over the limit the answer is 429 with Retry-After. The buckets live in memory in one process.
- **Audit chain.** Each audit entry stores the hash of the previous one. `/review/audit/verify` shows a change or removal made around the app.
- **Headers.** The app adds Permissions-Policy, cross-origin isolation headers, `object-src 'none'`, and HSTS when served over HTTPS.

## What happens when something fails

| Failure | Result | State |
|---|---|---|
| Claude is slow, down or wrong | Written rules and plain text are used. Calls pause for a minute after three failures in a row | Built |
| Check-ins stop | Known risks keep counting, and the missing check-in adds a flag | Built |
| A sensor sends bad data | The reading is refused, or stored and not used. The reason is shown | Built |
| A change fails halfway | Everything in it is undone | Built |
| One athlete's record breaks the scheduler | That athlete is skipped and logged. Others continue | Built |
| The server restarts | Data is kept if a database file is set. Plans made under other rules are remade | Built |
| A plan fails its final check | It is withdrawn. The athlete sees rest and a request to talk to the coach | Built |
| The scheduler stops | Plans go out of date. **This is the most dangerous silent failure.** `/api/health` turns 503 "degraded" after three missed passes | Built: the signal. Planned: an alert on it |
| A notification handler fails | Retried with backoff from 2 seconds to 5 minutes. After 5 attempts it becomes a dead letter, and the athlete's later events continue | Built |
| The database is lost | Everything is lost | Planned: backups below |
| A review flag is ignored | Nothing happens | Planned: owner, deadline and escalation |

## Monitoring and alerts (planned)

The prototype has `/api/health`, and a log line per request with no personal data. Starting targets, to be agreed with Thryve:

| Signal | Alert when |
|---|---|
| Plans overdue for review | Any is more than 10 minutes late |
| New reading to new plan | 95th percentile is above 5 seconds for 10 minutes |
| Server errors | Above 1% for 5 minutes |
| Safety stops in Copilot and check-ins | Sudden rise or drop, which can mean a broken screen |
| Pain reports without a review | Any is older than 24 hours |
| Share of athletes at each readiness level | Moves sharply after a rule release |
| Plans withdrawn by the final check | Any. It means a fault in the code or the rules |
| Dead letters in the event outbox | Any |
| `/api/health` answers 503 | Twice in a row |
| Model output refused by a check | Above 5% in an hour |
| Refused access by one account | 20 in an hour |

## Backup and restore (planned)

| | Proposed target |
|---|---|
| Data lost in the worst case | 5 minutes, with continuous log backup |
| Time to restore | 1 hour |
| Copies | A second region, encrypted |
| Proof | A restore test every month. A backup that has never been restored does not count |
| Erasure | Each athlete's data has its own key. Destroying the key makes backup copies unreadable |

After a restore, erasure requests made since the backup must be applied again before anyone can sign in.

## Test strategy

| Layer | What it proves | Where |
|---|---|---|
| Saved plans | The three assessment scenarios give the same plans after any change | `test_release1.py` |
| Safety holds | Worse input never loosens limits. Neither does silence. Pain stays until someone says it has gone | `test_engine.py`, `test_safety_holds_and_replay.py` |
| Goals, uncertainty, final check | Goals change plans and never limits. Too little data is never *Ready*. A broken coordinator gives rest | `test_intelligence.py`, `test_final_check_and_trust.py` |
| Optimizer | The best combination, proven against brute force, and CP-SAT agrees | `test_optimizer.py` |
| Blocks and adaptation | Each block runs its own session, frequency and stop rules, and adapts inside its bounds | `test_blocks_clock_and_model_calls.py`, `test_adaptation.py` |
| State and fusion | Estimates weigh tests by their error. A safety warning is never averaged away | `test_state_and_fusion.py` |
| Replay | Every stored plan can be made again, even after late data or a rule change | `test_safety_holds_and_replay.py`, `test_properties.py` |
| Events | Envelope, outbox, ordered and idempotent delivery, dead letters, stale writes refused | `test_events.py` |
| Access | Every athlete route against every role, another athlete and withdrawn consent | `test_access.py` |
| Security | Signing, rate limits, audit tampering and headers | `test_security.py` |
| Failure and edge cases | One test for each row in [EDGE_CASES.md](EDGE_CASES.md) | `test_edge_cases.py` and the files above |
| Copilot evaluations | Safety, privacy, instruction attacks, honesty, routing. Any safety miss fails the build | `evals/copilot.yaml` |
| Model boundary | What may be sent, what may come back, and what happens when it fails | `test_ai.py` |
| Wording attacks | Rewrites that loosen or change an instruction are refused | `evals/ai.yaml` |
| Live model | How well Claude understands everyday wording, and spots a changed meaning. Run by hand, because it costs money | `evals/ai.yaml` |

**Methods beyond examples,** in `test_properties.py` unless noted:

- **Property tests (Hypothesis).** The optimizer against brute force, and CP-SAT against the built-in solver (`test_optimizer.py`).
- **A metamorphic test.** More worrying evidence never loosens a limit.
- **Order and replay.** Arrival order does not change the plan, and every stored plan replays to the same decisions.
- **A stateful test.** A random sequence of days, check-ins, sessions and clock moves keeps every invariant.
- **Concurrency.** Concurrent writers keep one copy of each event.
- **Fault injection.** Rollback, failing handlers and dead letters (`test_events.py`).

`app/invariants.py` holds the architectural invariants: the effort cap and budget kept, nothing blocked, no overlap, no hard work while a person must look, the optimizer never below greedy, a safety conflict never resolved, the plan never newer than its state. Every scenario and golden plan is checked against them.

**Mutation testing.** `tools/mutate.py` breaks 24 safety-relevant lines one at a time, in a scratch copy, and runs the tests that should notice. Latest run (2026-12-20): **24 of 24 caught**. Two new mutants first survived: a disabled camera rule (the conflict rule still blocked the plan, so a test now checks the camera's own signal) and a state revision that ignored time (the test only passed because a new plan also emitted events, so a test now moves the clock alone).

**Gaps:** browser checks are run by hand and are not in the repository. There is no long-running load test, no HTTP load harness and no outside security test. The same person wrote the screens and most of their tests, so an independent review is still needed: earlier reviews found problems that a passing test suite missed.

## Capacity

### What 100,000 athletes would create

These are assumptions, not measurements: 30 events per athlete per day, and the app opened 5 times a day with 10 requests each time.

| | Per day | Average | Peak at 10 times average |
|---|---|---|---|
| Events written | 3 million | 35 per second | 350 per second |
| Requests, each writing an audit row | 5 million | 58 per second | 580 per second |
| New data before indexes | about 0.8 GB of readings and 0.6 GB of audit | | |

**Reading the app creates more writes than the sensors do,** because every read of athlete data is audited.

### What one server does today

Measured over HTTP for 6 seconds per row, with a database file, one demo athlete, and the load generator on the same laptop (Intel i7-12700H, 32 GB, Windows 11, Python 3.12, SQLite 3.49).

| Load | Requests per second | Median | 95th percentile |
|---|---|---|---|
| 1 reader | 354 | 2.7 ms | 3.4 ms |
| 8 readers | 418 | 19 ms | 26 ms |
| 8 readers and 1 writer | 338 reads and 36 writes | 23 ms and 27 ms | 31 ms and 35 ms |

Eight readers get little more done than one. Requests wait for each other, because the server is one Python process and one lock covers all database work, including the audit row. This is below the assumed peak, so **one server is not enough for 100,000 athletes**. One athlete on a laptop also says nothing about a large database.

Time inside the engine, without HTTP, for one athlete already in memory. Median of 20 runs:

| Readings stored | New reading to new plan | Development view | Next actions | Copilot answer |
|---|---|---|---|---|
| 29 | 2.0 ms | 1.8 ms | 2.5 ms | 0.6 ms |
| 10,969, about a year | 2.6 ms | 2.0 ms | 2.6 ms | 0.6 ms |

Making a plan took 0.7 to 0.9 ms before goal ranking and the final check were added. The HTTP table above was measured before that change and has not been repeated, because the repository has no HTTP load harness.

Through the whole request pipeline, in one process without a network (`tools/loadtest.py`, 2026-12-20, same laptop; every snapshot runs sensor fusion and shift detection for approved features). Each check-in re-plans the athlete, fuses sources, optimizes with scheduling cuts, validates, and saves a plan with its domain events:

| Path | p50 | p95 | p99 | Per second |
|---|---|---|---|---|
| Check-in, then a full re-plan | 11 ms | 31 ms | 35 ms | 76 |
| Read the plan | 4.8 ms | 6.8 ms | 27 ms | 179 |
| Athlete state | 8.7 ms | 10 ms | 25 ms | 106 |
| What-if | 4.9 ms | 7.4 ms | 26 ms | 169 |
| Plan reads, 8 threads at once | 40 ms | 53 ms | 69 ms | 187 |

All 868 domain events were delivered, with none pending or dead. A profile of re-planning shows nine snapshots per plan (the extra ones check "Protect several days in a row" stop rules), and shift detection is about a sixth of their cost. Caching the earlier days' snapshots is the obvious next saving. Earlier runs on this machine varied by up to two times between sessions, so compare runs on one setting only.

The first view after a restart reads the whole record, about 120 ms for that year of data. The server keeps the 256 most recently used athletes in memory.

### Order of work

1. **Move audit writes out of the read path.** Put them in a durable queue and write them in batches. If the queue is unavailable, refuse the read, so nothing is ever unaudited.
2. **Postgres, partitioned by athlete.** One lock becomes one row lock per athlete, and several servers can run.
3. **Store a summary of current readings per athlete,** so a first visit does not read the whole log. The log stays for replay.
4. **A queue between ingest and evaluation,** in order per athlete. Combine bursts into one evaluation.
5. **Replace the scheduler thread with workers** that claim due athletes from the same indexed query.
6. **Model wording on demand,** saved by plan content. It is the slowest step, and no plan waits for it.

### Target design

Not built. This is where the steps above lead:

```
devices and apps → API gateway → ingest → raw files in object storage
   (sign-in, rate limits)          │
                                   ▼
                       event queue, partitioned by athlete
                                   │                    ▲
                                   ▼                    │ athletes whose review is due
                         planning workers ──────── scheduler
                         (this engine, unchanged)
                                   │
               ┌───────────────────┼───────────────────┐
               ▼                   ▼                   ▼
        Postgres by athlete   Redis: current      wording service
        plans, readings,      plan for fast       (Claude, on demand)
        consent, audit        reads
```

- **Partitioning by athlete** keeps each person's events in order without a global lock. The engine already works on one athlete at a time.
- **Replay makes retries safe.** The same events and rules always give the same plan, so a worker that crashes can start again.
- **Redis is only a copy.** If it is empty, the plan comes from Postgres. Withdrawn consent must clear it at once.
- **Planning does not wait for wording.**

Start as one service with today's module boundaries, and split out ingestion only when its load requires it. Repeat the measurement with realistic data after steps 1 and 2.
