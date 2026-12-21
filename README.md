# Thryve: Adaptive Athlete Intelligence Engine

A working prototype that answers two questions from one athlete record:

1. **What should this athlete do today?** Several coaches propose actions. The athlete's goals decide what matters most, shared limits decide what is safe, and the plan updates when something changes.
2. **Is the training working?** Fair tests are compared before and after a training block, and the result decides the next step.

All data is simulated. All rules are illustrative, not scientifically validated and not medical guidance.

## Run it

Needs Python 3.11 or newer. On Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File run.ps1
```

On macOS or Linux:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt && .venv/bin/python -m app
```

Open http://127.0.0.1:8000 and choose a demo person. After setup it runs with no network connection, except the API reference at `/docs`, which loads its page from the internet.

| Check | Command on Windows |
|---|---|
| All tests | `.venv\Scripts\python -m pytest` |
| Mutation check: break 24 safety lines, count the ones the tests catch | `.venv\Scripts\python tools\mutate.py` |
| Load check of the main paths | `.venv\Scripts\python tools\loadtest.py` |
| Optional exact CP-SAT solver | `.venv\Scripts\pip install -r requirements-optimizer.txt`, then set `THRYVE_SOLVER=cpsat` |
| Copilot and wording evaluations | `.venv\Scripts\python -m app.evals` |
| Build a clean ZIP to share | `.venv\Scripts\python tools\package.py` |
| Evaluations of the model itself. Needs a key and costs money | `.venv\Scripts\python -m app.evals --live` |

On macOS or Linux, use `.venv/bin/python`.

## The five scenarios

| | What enters the system | What happens |
|---|---|---|
| 1. Normal readiness | Good recovery, six days before the tournament | Keeps the planned plyometric and speed session. Shortens the skills session because both together exceed the shared budget |
| 2. Changing conditions | All the supplied fatigue, movement, wearable and nutrition data, 24 hours before game one | Food first, then low-impact activation and short stationary shooting. No jumping, sprinting or cutting. The 28-inch jump protects the athlete today but is not used to judge training |
| 3. Schedule change | Two games moved into the next 12 hours | Removes all training. Plans fueling, warm-up and recovery around both games. Flags the team coach, guardian and athletic trainer |
| 4. Re-test day | A rested re-test after the training block | Shows a clear improvement, what else could explain it, and the next decision |
| 5. Sensors disagree | Insole says 17% left/right asymmetry, camera 6%, the athlete feels normal | The sources are weighed by reliability, but a safety warning is never averaged away: no jumping, and a person is asked to look |

**Play** lets simulated time run. Readings expire, games come closer, and the plan updates by itself. **+6 h** moves time once.

The first three come from the assessment. I added the fourth, and the training history before July 2027, to show the full loop, and the fifth to show sensor fusion.

## What is included

| Area | Status |
|---|---|
| Daily plan, three coaches and an optional fourth, decision trace, replay of any past plan | Working |
| Goal ranking, separate data confidence, final check of every plan, background scheduler | Working |
| Tests, gaps, training blocks with their own exercises, weekly limits and stop rules, adherence and load, results, learning history | Working |
| Personal baselines: what is unusual for this athlete, shown as information only | Working |
| Optimizer: best total value inside every hard limit and the day's timeline (no-good cuts), proven optimal within a stated scope, compared with one-need-at-a-time, what-if budget | Working. Multi-day planning is next |
| Sensor fusion before the safety rules, with a reliability score per source; a warning from any source restricts the plan, and safety conflicts stay unresolved | Working |
| Athlete state: five domains, Kalman estimates ± uncertainty that widens with age, EWMA trends, CUSUM shifts, a revision that changes with data and with time | Working |
| Feature registry: only approved, bounded features may add caution; the rest are information only | Working, with simulated approvals |
| Blocks adapt their length, effort, frequency, spacing or exercises inside approved bounds | Working |
| Domain events with per-athlete identity, transactional outbox, idempotent ordered delivery, dead letters that keep their place until retried or skipped, replay, update feeds | Working in one process |
| Signed device integrations with device-to-athlete registration, key rotation and revocation; rate limits, chained audit log, optimistic concurrency | Working |
| Home with next actions, goals, tasks, season, game debrief, one journey | Working |
| Sign-in: create a profile by hand (under 18 needs a guardian's agreement before any plan), or use the demo profile | Working |
| First-run setup: profile, goals in priority order, devices, baseline tests, then the first plan | Working |
| Guided sessions, one exercise at a time, with easier versions, skip reasons, a discomfort stop and a re-plan at the end | Working. Exercise instructions are illustrative |
| Progress against fair tests, in plain words | Working |
| Profile: details, data sources with status and provenance, Passport, family and privacy | Working |
| Copilot, as its own page and from a button on every other page, with approved knowledge, sources and safety screens | Working |
| Passport with trust labels, and evidence-based achievements | Working |
| Guardian link, consent by purpose, access checks, audit, export, erasure | Working with demo identities |
| Check-in in plain words, weekly brief | Working with written rules. Claude extends both |
| Claude: understands questions and check-ins, words plans, answers and the weekly brief | Optional, off without a key. Tested live on 42 short cases |
| Other product areas, real devices, push notifications | Planned. See the [V1 PRD](docs/V1_PRD.md) |

## Documents

- [Demo script](docs/DEMO_SCRIPT.md): the 12-minute and 5-minute walkthroughs, and likely questions
- [Architecture](docs/ARCHITECTURE.md): how it works, what is built and planned, the data model, known limits
- [Database design](docs/DATABASE.md): how profiles, setup, consent, goals and devices are stored today, and the PostgreSQL design for production
- [Operations](docs/OPERATIONS.md): threats, failures, alerts, backup, tests and capacity for 100,000 athletes
- [Edge cases](docs/EDGE_CASES.md): unusual cases by area, what the app does, and the test for each
- [Decisions](docs/DECISIONS.md): a recommendation for each engineering question in the technical brief
- [V1 PRD](docs/V1_PRD.md): proposed scope, acceptance criteria, milestones and open questions

## Where things are

| Path | What is there |
|---|---|
| `policies/` | Every threshold, limit, coach, test, training block and journey. Change behaviour here, not in code |
| `knowledge/`, `evals/` | Approved Copilot content and the cases that check it |
| `scenarios/` | Simulated people, history and events |
| `app/` | The backend. [Architecture](docs/ARCHITECTURE.md#components) maps each file to its job |
| `web/` | The web app, plain ES modules with no build step |
| `tests/`, `tools/` | Tests; mutation, load and packaging scripts |

## Optional: Claude

Everything works without a model. With one, Claude can:

| Job | Consent needed | Limit on it |
|---|---|---|
| Find the topic of a Copilot question when keywords miss it | AI reads what I type | Picks from a fixed list. It can add a safety stop, never remove one |
| Read a check-in written in plain words | AI reads what I type | Each reading must quote the athlete, who confirms it before it is saved |
| Explain the plan, word a Copilot answer or the weekly brief | AI-written wording | Instructions are copied from the plan, never written by Claude. Fixed rules, then a second request, check the meaning |

It never sets a limit or changes the plan. To use it:

1. Run `.venv\Scripts\python -m pip install -r requirements-ai.txt`.
2. Run `.venv\Scripts\python -m app.key set` and paste the key. It is not shown. It is kept in your computer's encrypted credential store, outside this folder, and used at every start. `app.key status` says where the key comes from, and `app.key remove` deletes it.
3. Turn on **AI reads what I type** and **AI-written wording** in **Profile → Family and privacy**, as the athlete and as the guardian. For a demo, `THRYVE_DEMO_AI=on` in `.env` does this for the two demo people.

If a call fails or its output breaks a check, the written rules and plain text are used. The reviewer's **Language model** panel shows each call and its result.

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `8000` | Server port |
| `THRYVE_DB` | in memory | SQLite file path. With a file, data is kept between restarts and only one app can use it at a time |
| `THRYVE_SECRET` | random | Signs sessions. Set it to keep people signed in after a restart |
| `THRYVE_NARRATOR` | `auto` | `template` never calls Claude. `claude` uses other Anthropic credentials when no key is set |
| `THRYVE_MODEL` | `claude-opus-5-5` | Model for every task |
| `THRYVE_DEMO_MODE` | `on` | `off` removes sign-in without a password, scenarios, simulated time and reset. Nobody can sign in until an identity provider is connected |
| `THRYVE_DEMO_AI` | `off` | `on` turns on both AI choices for the demo athlete and guardian at every start and reset |
| `THRYVE_AI_ATHLETE_LIMIT` | `60` | Most model calls for one athlete in 24 hours |
| `THRYVE_AI_DAILY_LIMIT` | `500` | Most model calls in 24 hours. After that, the app works as if no model were connected |

## Assumptions

- Scenario 1 is set six days before the tournament. High-intensity plyometrics the day before a game would not be a normal development session.
- Where the assessment gives a description instead of a number (elevated stress, limited hydration, increased ground contact, declining shooting), the system stores that description. It does not invent a measurement.
- Games last 90 minutes. Training load is minutes multiplied by perceived effort.

## Limits

This is a prototype for this machine only. Do not expose it or enter real athlete data. Sign-in has no password, nothing is encrypted at rest, no expert has approved the rules, and Copilot's safety screens can miss unusual wording. See [known limitations](docs/ARCHITECTURE.md#known-limitations).
