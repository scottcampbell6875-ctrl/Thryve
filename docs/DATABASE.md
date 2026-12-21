# Database design: profiles and setup

This document covers the data behind the two ways into Thryve:

- **Create my profile:** a person sets up a new athlete by hand.
- **Use the demo profile:** a person skips setup and explores the simulated demo athlete.

It covers the prototype as built (SQLite) and the production design (PostgreSQL). The rest of the record (observations, plans, domain events, audit) is described in [ARCHITECTURE.md](ARCHITECTURE.md#data-model). This document only adds what setup needs and shows where it connects.

## Contents

- [Principles](#principles)
- [What setup stores](#what-setup-stores)
- [Prototype: how it is stored today](#prototype-how-it-is-stored-today)
- [Production: PostgreSQL design](#production-postgresql-design)
- [Rules the database enforces](#rules-the-database-enforces)
- [Access, privacy and erasure](#access-privacy-and-erasure)
- [Moving from the prototype](#moving-from-the-prototype)
- [Open questions](#open-questions)

## Principles

1. **Identity is kept apart from training data.** Name, date of birth and guardian contact sit in their own table, encrypted at rest. Plans, tests and readings refer to an athlete by id only, so most queries never touch personal data.
2. **Facts are appended, never overwritten.** A profile edit, a consent, a device registration and a goal change are new rows. The current state is the latest row. This matches the rest of the record, and it keeps the history needed for audits and disputes.
3. **Age decides consent, so date of birth is fixed.** It is set once at creation. A correction goes through support with an audit entry, because it can change who has to agree to what.
4. **A minor's data is not used until a guardian agrees.** The athlete's own consent is recorded at creation. Coaching and development tracking start only when every consent the age requires is in.
5. **Demo data is marked.** The demo athlete and demo people carry `created_via = 'demo'`. Scenarios, simulated time and the scenario bar are offered only for them.
6. **A device belongs to one athlete at a time.** The database refuses a second active registration of the same device.

## What setup stores

| Setup step | What is written | Table (production) |
|---|---|---|
| Choose a way in | Nothing for the demo profile. For a new profile, the steps below | – |
| 1. Your profile | Athlete, identity, first profile version, sign-in person, guardian person (under 18), athlete's consents, setup progress | `athletes`, `athlete_identity`, `athlete_profile_versions`, `people`, `person_athlete_links`, `guardian_invitations`, `consents`, `onboarding_progress` |
| 2. Your goals | The chosen goals in priority order | `goal_selections` |
| 3. Your data | Device registrations, and releases | `device_registrations` |
| 4. Your baseline | Results the athlete typed in, marked self-entered | `observations` |
| 5. Your plan | Setup completed; the first plan | `onboarding_progress`, `plans` |
| Skip | Setup marked completed, with `skipped = true` | `onboarding_progress` |

### Fields asked for on "Create my profile"

| Field | Required | Rule | Why it is asked |
|---|---|---|---|
| First name | Yes | 1 to 40 letters, spaces, `'`, `.` or `-` | Shown to the athlete and their guardian |
| Last name | No | Up to 40, same characters | Optional, to collect less |
| Date of birth | Yes | Age 10 to 40 on the day of creation | Decides which consents a guardian must give |
| Sport | Yes | Basketball only for now | Only basketball has coaches and tests |
| Position | Yes | One of five | Coaches use it |
| Level | Yes | One of five | Sets how hard the first blocks start |
| Years playing | Yes | 0 to 25 | Same |
| Height, weight | Yes | 48 to 96 in, 60 to 400 lb | Load and nutrition rules use them |
| Time zone | Taken from the browser | A known IANA name | Decides when the athlete's day starts |
| Guardian's name | Under 18 | Same characters as a name | Creates the guardian's account |
| Agreement to coaching | Yes | Must be ticked | Without it there is nothing to plan |

## Prototype: how it is stored today

The prototype keeps a small set of SQLite tables with a JSON body per row. Setup reuses them and adds no table:

| Table | Setup uses it for |
|---|---|
| `athletes` | The new athlete: id, display name, age, birth date, time zone, sport, position, height, weight. Plus the athlete's simulated clock |
| `people` | The sign-in person for the athlete and, under 18, for the guardian. Each lists the athletes they are linked to |
| `records` (append-only) | `kind = 'profile'`: `created_via`, level, years playing, and later edits. `kind = 'consent'`: one row per purpose and role. `kind = 'device'`: registration and release. `kind = 'focus'`: goals in order. `kind = 'onboarding'`: setup completed |
| `observations` (append-only) | Results typed in during setup, with `submitted_by = 'athlete'` and no protocol, so they are never counted as a fair test |
| `plans` | The first plan, made straight after creation for an adult, or once the guardian agrees |

Creating a profile is one transaction ([app/onboarding.py](../app/onboarding.py), `create`). Either every row below is written, or none is:

```
athletes        athlete-<id>                         name, birth date, sport, position, height, weight, time zone
people          person-<id>   role athlete           athletes: [athlete-<id>]
people          guardian-<id> role guardian          only under 18
records         profile       created_via manual, level, years playing
records         consent       coaching    by the athlete
records         consent       development by the athlete
records         consent       guardian_sharing by the athlete   only under 18
```

Then, outside that transaction, the engine makes the first plan if coaching is allowed, and the browser receives a signed session cookie for the new person.

The ids are random (`secrets.token_hex(4)`), so they reveal nothing about the person. A demo reset drops every table, which removes profiles made by hand too. There is no password: this is a demo on one computer. The tests are in [tests/test_profiles.py](../tests/test_profiles.py).

## Production: PostgreSQL design

```mermaid
erDiagram
    accounts ||--o{ people : "signs in as"
    people ||--o{ person_athlete_links : has
    athletes ||--o{ person_athlete_links : has
    athletes ||--|| athlete_identity : "personal data"
    athletes ||--o{ athlete_profile_versions : "profile history"
    athletes ||--o{ guardian_invitations : "waits for"
    athletes ||--o{ consents : "agreements"
    people ||--o{ consents : gives
    athletes ||--o{ onboarding_progress : "setup steps"
    goal_catalog ||--o{ goal_selections : "chosen as"
    athletes ||--o{ goal_selections : chooses
    devices ||--o{ device_registrations : "registered as"
    athletes ||--o{ device_registrations : owns
    athletes ||--o{ observations : "readings and tests"
    athletes ||--o{ plans : "plan versions"
```

### Identity and links

```sql
CREATE TYPE person_role   AS ENUM ('athlete', 'guardian', 'coach', 'reviewer');
CREATE TYPE created_via   AS ENUM ('manual', 'demo', 'import');

-- A login. Credentials live with the identity provider; only its stable subject is kept here.
CREATE TABLE accounts (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    idp_subject      text NOT NULL UNIQUE,
    email            citext UNIQUE,                       -- for sign-in and notices only, never shown to coaches
    created_at       timestamptz NOT NULL DEFAULT now(),
    disabled_at      timestamptz
);

-- Who someone is in Thryve. One account can be a guardian of two athletes and an athlete themselves.
CREATE TABLE people (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    account_id       uuid REFERENCES accounts(id),       -- NULL until a guardian accepts the invitation
    role             person_role NOT NULL,
    display_name     text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 80),
    created_via      created_via NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE athletes (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    sport            text NOT NULL CHECK (sport IN ('Basketball')),
    timezone         text NOT NULL,                       -- checked against the IANA list in the application
    created_via      created_via NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    simulated_clock  timestamptz                          -- demo athletes only
        CHECK (simulated_clock IS NULL OR created_via = 'demo')
);

-- Personal data, kept apart and encrypted at rest. Most queries never join it.
CREATE TABLE athlete_identity (
    athlete_id       uuid PRIMARY KEY REFERENCES athletes(id) ON DELETE CASCADE,
    first_name       text NOT NULL CHECK (length(first_name) BETWEEN 1 AND 40),
    last_name        text NOT NULL DEFAULT '' CHECK (length(last_name) <= 40),
    birth_date       date NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);

-- Who may act for which athlete, and as what.
CREATE TABLE person_athlete_links (
    person_id        uuid NOT NULL REFERENCES people(id),
    athlete_id       uuid NOT NULL REFERENCES athletes(id) ON DELETE CASCADE,
    relationship     person_role NOT NULL,
    since            timestamptz NOT NULL DEFAULT now(),
    ended_at         timestamptz,
    PRIMARY KEY (person_id, athlete_id, since)
);
CREATE UNIQUE INDEX one_athlete_person ON person_athlete_links (athlete_id)
    WHERE relationship = 'athlete' AND ended_at IS NULL;   -- an athlete record has exactly one self

-- Under 18: the guardian is invited. Only a hash of the link token is stored.
CREATE TABLE guardian_invitations (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    athlete_id       uuid NOT NULL REFERENCES athletes(id) ON DELETE CASCADE,
    guardian_name    text NOT NULL,
    contact          bytea,                                -- encrypted email or phone; never shown back in full
    token_hash       bytea NOT NULL UNIQUE,
    expires_at       timestamptz NOT NULL,
    accepted_person  uuid REFERENCES people(id),
    accepted_at      timestamptz,
    CHECK ((accepted_person IS NULL) = (accepted_at IS NULL))
);
```

### Profile, consent and setup

```sql
CREATE TYPE level AS ENUM ('Middle school', 'High school JV', 'High school varsity', 'Club or AAU', 'College');
CREATE TYPE position AS ENUM ('Point guard', 'Shooting guard', 'Small forward', 'Power forward', 'Center');

-- Every edit is a new row; the current profile is the latest one.
CREATE TABLE athlete_profile_versions (
    athlete_id       uuid NOT NULL REFERENCES athletes(id) ON DELETE CASCADE,
    version          int  NOT NULL,
    position         position NOT NULL,
    level            level,
    experience_years smallint CHECK (experience_years BETWEEN 0 AND 25),
    height_in        smallint NOT NULL CHECK (height_in BETWEEN 48 AND 96),
    weight_lb        smallint NOT NULL CHECK (weight_lb BETWEEN 60 AND 400),
    recorded_by      uuid NOT NULL REFERENCES people(id),
    recorded_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (athlete_id, version)
);
CREATE VIEW athlete_profiles AS
    SELECT DISTINCT ON (athlete_id) * FROM athlete_profile_versions ORDER BY athlete_id, version DESC;

CREATE TYPE consent_purpose AS ENUM ('coaching', 'development', 'guardian_sharing', 'ai_understanding', 'ai_wording');

-- Append-only: a withdrawal is a new row with granted = false.
CREATE TABLE consents (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    athlete_id       uuid NOT NULL REFERENCES athletes(id) ON DELETE CASCADE,
    purpose          consent_purpose NOT NULL,
    given_by         uuid NOT NULL REFERENCES people(id),
    given_as         person_role NOT NULL CHECK (given_as IN ('athlete', 'guardian')),
    granted          boolean NOT NULL,
    wording_version  text NOT NULL,                       -- the exact text the person agreed to
    at               timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX consents_latest ON consents (athlete_id, purpose, given_as, id DESC);

CREATE TYPE setup_step AS ENUM ('profile', 'goals', 'data', 'baseline', 'plan');

CREATE TABLE onboarding_progress (
    athlete_id       uuid NOT NULL REFERENCES athletes(id) ON DELETE CASCADE,
    step             setup_step NOT NULL,
    completed_at     timestamptz,
    skipped          boolean NOT NULL DEFAULT false,
    PRIMARY KEY (athlete_id, step)
);
```

### Goals, devices and baseline

```sql
CREATE TYPE goal_area AS ENUM ('speed', 'vertical_jump', 'agility', 'skills');

-- Loaded from policies/goals.yaml; a goal is retired, never deleted.
CREATE TABLE goal_catalog (
    id               text PRIMARY KEY,                    -- e.g. 'first_step'
    label            text NOT NULL UNIQUE,
    area             goal_area NOT NULL,
    metric           text,                                -- the test that shows progress, when there is one
    retired_at       timestamptz
);

-- One row per goal per choice; a new choice is a new selection number. Rank 1 gets training time first.
CREATE TABLE goal_selections (
    athlete_id       uuid NOT NULL REFERENCES athletes(id) ON DELETE CASCADE,
    selection        int  NOT NULL,
    rank             smallint NOT NULL CHECK (rank BETWEEN 1 AND 5),
    goal_id          text NOT NULL REFERENCES goal_catalog(id),
    chosen_by        uuid NOT NULL REFERENCES people(id),
    chosen_at        timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (athlete_id, selection, rank),
    UNIQUE (athlete_id, selection, goal_id)
);

CREATE TABLE devices (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    source           text NOT NULL,                       -- pressure_wearable, camera_biomechanics, ...
    vendor_device_id text NOT NULL,
    UNIQUE (source, vendor_device_id)
);

-- A device is registered to one athlete at a time; the exclusion constraint refuses an overlap.
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE TABLE device_registrations (
    device_id        uuid NOT NULL REFERENCES devices(id),
    athlete_id       uuid NOT NULL REFERENCES athletes(id) ON DELETE CASCADE,
    active           tstzrange NOT NULL,                  -- [registered, released)
    registered_by    uuid NOT NULL REFERENCES people(id),
    released_by      uuid REFERENCES people(id),
    EXCLUDE USING gist (device_id WITH =, active WITH &&)
);
```

Results typed in during setup go into the existing `observations` table, which in production has these columns among others: `athlete_id`, `source = 'performance_test'`, `metric`, `value`, `observed_at`, `received_at`, `submitted_by` (the person) and `protocol_version` (NULL). A NULL protocol is what keeps a self-entered result from counting as a fair test.

## Rules the database enforces

Some rules are checked by the database itself, so no code path can skip them. Others need dates or several tables, so the application checks them inside the same transaction.

| Rule | Where |
|---|---|
| Name, height, weight and years playing are in range | `CHECK` constraints |
| An athlete record has exactly one "self" | Partial unique index `one_athlete_person` |
| A device has at most one active owner | `EXCLUDE` constraint on `device_registrations` |
| Goals: at most 5, no repeats, ranked 1 to 5 | Primary key and `UNIQUE` on `goal_selections`, `CHECK` on rank |
| Simulated time only for demo athletes | `CHECK` on `athletes.simulated_clock` |
| Consent, profile, goals and registrations are never edited | No `UPDATE` or `DELETE` grant for the application role; erasure runs as a separate role |
| Age is 10 to 40 at creation | Application: needs today's date, which a `CHECK` must not use |
| Under 18 needs a guardian before coaching | Application: coaching is active only when the latest consent from every required role is `granted` |
| A typed-in result is never a fair test | Application: no protocol, so the comparability check sets it aside |

The current consent for each purpose comes from one query: for each athlete, purpose and role, take the newest row from `consents`, then compare it with the roles the athlete's age requires.

## Access, privacy and erasure

- **Row-level security** on every table with `athlete_id`: a session sees only the athletes its person is linked to in `person_athlete_links`. A guardian also sees only the purposes the athlete shares (`guardian_sharing`).
- **Personal data:** `athlete_identity.first_name`, `last_name` and `birth_date`, plus `guardian_invitations.contact`, are encrypted with a per-tenant key. Reports and model inputs use the athlete id and age band, not these columns.
- **Collect less:** last name is optional, and the guardian's contact is held only until the invitation is accepted or expires.
- **Audit:** creating a profile, consent changes, device registrations and every read of `athlete_identity` write an audit row. The prototype already chains its audit log by hash.
- **Erasure:** the erasure role deletes the athlete row, and `ON DELETE CASCADE` removes identity, profile, consents, goals, registrations and setup progress. Observations, plans and events are deleted by athlete id in the same transaction. Only a receipt with no personal data remains, as in the prototype.

### Expected size

Setup writes about 15 rows per athlete: 1 athlete, 1 identity, 1 profile version, 1 to 2 people and links, 2 to 3 consents, up to 5 goals and 5 setup steps. At 100,000 athletes this is about 1.5 million small rows, which a single Postgres instance holds easily. The large tables are still observations, plans and audit; see [OPERATIONS.md](OPERATIONS.md#capacity).

## Moving from the prototype

| Prototype | Production |
|---|---|
| `athletes.body` (JSON) | `athletes` + `athlete_identity` + first `athlete_profile_versions` row |
| `people.body` (JSON with an athletes list) | `people` + `person_athlete_links` |
| `records` with `kind = 'profile'` | Later `athlete_profile_versions` rows; `created_via` moves to `athletes` |
| `records` with `kind = 'consent'` | `consents`, with `wording_version` set to the text shown at the time |
| `records` with `kind = 'focus'` | `goal_selections` |
| `records` with `kind = 'device'` | `devices` + `device_registrations` |
| `records` with `kind = 'onboarding'` | `onboarding_progress` with step `plan` |
| Guardian person created from a typed name | `guardian_invitations`: the guardian accepts a link and signs in with their own account |

The move can be one script, because every prototype record keeps its time and actor.

## Open questions

1. **Age of digital consent:** the prototype uses 18 everywhere. Laws differ by state and country (for example 13 under COPPA in the US, 13 to 16 under GDPR). This needs legal advice before launch.
2. **Guardian verification:** a typed name proves nothing. Production needs an invitation the guardian accepts, and possibly identity checks for some purposes.
3. **Several sports:** `athletes.sport` is a single value. An athlete who plays two sports would need a separate table of sports per athlete.
4. **Corrections to date of birth:** these should go through support with an audit entry. Who may approve them is open.

The SQL above is a design. It has not been run against a PostgreSQL server.
