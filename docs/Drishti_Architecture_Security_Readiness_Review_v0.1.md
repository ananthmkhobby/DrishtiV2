# Drishti: architecture, security, scale and production-readiness review (v0.1)

Written from reading the code and running it, not from the design documents. Every finding names where it was seen. Items marked **fixed** were fixed while writing this review; the rest are open. "Not verified" means I did not run it.

## 1. Verdict

**Ready for a pilot** with a few families on one server that someone watches. **Not ready for an open public launch.** The product logic is strong and well tested (1,040+ backend tests). The gaps are about running it safely for children's data at scale: automatic data retention, account deletion and export, secrets and environment defaults, in-process state, and the absence of CI, monitoring and frontend tests.

The five that matter most, in order:

1. The 30-day photo promise is not enforced automatically (S2).
2. The safety checks are skipped unless `ENVIRONMENT` is set (S1).
3. There is no way for a parent to delete their account or export their data (S3).
4. The parent dashboard re-reads a child's entire history every 10 seconds, which will get slower every month (C1).
5. Several features keep their state in one process's memory, so a second server instance or a restart breaks them (C2).

## 2. What is already solid (checked)

- **Auth is layered.** Guardian, tablet and per-child "station" tokens each reach only their own routes. A deleted or inactive family's tokens stop working. Another family cannot read a station, an attempt photo, a display or a device (tests exist for each).
- **Unsafe production config refuses to start**, but only outside development (see S1): default JWT secret, `SKIP_AUTH`, and a wildcard CORS origin are all rejected.
- **The WhatsApp webhook verifies its signature**, and registration is locked until the parent's first WhatsApp message.
- **Uploads have size limits** and the second-screen events are schema-checked (no HTML ever reaches the TV page).
- **Children's names are kept out of AI prompts** by design and by the consent text. Not verified by an automated test (see S9).
- **A health endpoint, request ids and Docker, Fly and Railway deployment files exist.** Database backups and restore were not checked.

## 3. Security

| ID | Severity | Finding (where) | What to do |
|---|---|---|---|
| S1 | High | `environment` defaults to `"development"`, and `validate_runtime_settings` returns immediately for development ([config.py](../backend/app/config.py) lines 29, 201). Forget to set `ENVIRONMENT` in production and every safety check is skipped. | Fail closed: default to production, and make development an explicit opt-in. Add a startup log line stating the mode. |
| S2 | High | Photos are promised for 30 days (consent text, `photo_retention_days`), but deletion is only a manual endpoint `POST /family/privacy/purge-photos`. Nothing runs it ([adventure.py](../backend/app/routers/adventure.py) line 153; no scheduler in `main.py`). | A daily job that purges expired photos and logs the count. Test it. This is a promise to parents about children's images. |
| S3 | High | A parent can erase what was learned about a child (`DELETE /children/{id}/data`) but cannot delete the whole account or download their data. | Account deletion (cascade, then a confirmation on WhatsApp) and a data export. Needed for India's DPDP Act. |
| S4 | Medium, **fixed** | Tablet tokens were stateless and lasted 180 days, so "Unlink" only forgot the token on that tablet. | Added a device registry, per-tablet removal, rename, and "sign out every tablet" (also covers tablets linked the old way). 5 new tests. |
| S5 | Medium | Lockouts and rate limits live in process memory: the PIN guard (5 wrong tries, 1 minute), WhatsApp login codes, signup limits, buddy-call limits ([family.py](../backend/app/routers/family.py) line 241, [onboarding.py](../backend/app/routers/onboarding.py) line 40). They reset on restart and are per worker. A Redis option exists for the shared limiter only. | Move these to the shared store. Consider a longer PIN lock after repeated lockouts. |
| S6 | Medium | No security headers anywhere (no CSP, frame-ancestors, nosniff, HSTS), and sign-in tokens sit in browser `localStorage`, so any script injection would expose them. | Add headers at the edge or in Next, with a strict CSP. Keep tokens short-lived for guardians (they are 24 h now). |
| S7 | Medium | `/docs`, `/redoc` and `/openapi.json` are always on ([main.py](../backend/app/main.py) lines 68-70). | Turn them off in production. |
| S8 | Medium | Secrets are plain `.env` values; one Twilio token was pasted into a chat. | Rotate it. Use the host's secret store in production. |
| S9 | Medium | Child photos and typed answers go to OpenAI. The "no names go out" promise has no automated test. | A test that fails if a child's name appears in any outgoing prompt; confirm the OpenAI data terms for children's images. |
| S10 | Low | Street "real friends" lets children meet. It is ghost-by-default and fixed phrases only, but needs a legal and child-safety review before launch. | Review before any public launch. |

## 4. Scalability and reliability

| ID | Severity | Finding | What to do |
|---|---|---|---|
| C1 | High | The parent dashboard refreshes every 10 s and calls `/independence` for every child. Each call loads that child's **entire** attempt history ([family.py](../backend/app/routers/family.py) `_child_attempts`). Cost grows every month of use. | Answer from stored summaries (the new monthly summaries are the start), cache for a minute, refresh on demand. |
| C2 | High | In-memory state: street presence and challenges (`town.py`), login codes, rate limits. Background work uses FastAPI `BackgroundTasks` (7 places), which is lost on restart and has no retry. | Redis for shared state; a real job queue for grading and AI work. Until then, run one process. |
| C3 | Medium | Everything AI depends on one provider. During this work the account ran out of credits and chat, voice, handwriting reading, the tutor and mistake circling all stopped at once. | Spend alerts, a circuit breaker, and a clear "my helper is resting" screen for the child instead of silence. |
| C4 | Medium | The TV screen long-poll asks the database about once a second per screen. Fine for hundreds of screens, not thousands. | Redis pub/sub or Postgres LISTEN/NOTIFY when it matters. |
| C5 | Medium | Photos sit on local disk (S3 is supported but off). | Object storage with expiry rules; this also makes S2 easier. |
| C6 | Medium | The local `dev.db` was built from the models, not by Alembic (no `alembic_version` table). 3 of 40 migrations rebuild tables from the **current** models, which is not a frozen history. Running all migrations on an empty PostgreSQL has not been verified. | Run the full migration chain against PostgreSQL in CI; freeze those three migrations. |

## 5. Frontend, quality and operations

- **No frontend tests at all** (no test runner in `package.json`). Only `tsc` and `eslint` run. The new mistake circle, the second screen and the stand mode were checked by hand in a browser.
- **No CI.** There is no `.github/workflows`; tests run only when someone runs them.
- **No monitoring or error reporting** (no Sentry, metrics or tracing). The AI outage above would have gone unnoticed in production.
- **A production build was not run** (`next build`) while the dev server was in use, so it is not verified. The frontend has been tested through the dev server only.
- **Phone-first checks done today** on the parent pages and the kid sign-in screens: four real defects found and fixed (five-tab bar wrapped, child card ran off the screen, greeting said "morning" with "evening", the mute button sat on top of content). Not every screen was walked (see the end of the report).

## 6. The data model

### What exists
- **Family and onboarding:** `teachers` (the family account: phone, place, terms accepted, WhatsApp verified), `children` (profile, PIN hash, consent and its version, interests, school code, street settings).
- **Homework and what happened:** `sessions` (a homework), `practice_questions` (with subject, topic, skill, difficulty), `practice_stations` (one child on one homework, camera mount), `practice_attempts` (every try: what was read, how it was judged, hint level, timings), `practice_attempt_summaries` (what is kept when old attempts are pruned), `practice_tutor_messages`.
- **Street learner model:** `learning_events` (append-only), `child_topic_state` (ability per topic), `child_learner_profile` (persistence, help-seeking, guessing).
- **Second screen and street:** `display_*`, `buddy`, `town` tables.

### What was missing, and what I built now

| Need | Before | Now |
|---|---|---|
| Device registration | Tablets were not recorded. | `devices` table: label, browser description, last used, removed. Link, list, rename, remove, sign out all. |
| Homework feeds the learner | Only the street wrote learning events. Homework left no long-term trace. | Every finished homework question becomes one learning event (once only) and moves the topic's ability. Done at the moment a question finishes, and again when the record is read. |
| Remembering for a year | Detailed attempts are pruned; nothing summarised them. | `learning_summaries`: one row per child, month, subject and topic, kept after the details are gone. |
| "What has this child covered?" | No such view. | `GET /children/{id}/learning-record`: topics with plain-word bands (new, needs practice, building, secure), how many alone or after help, how many needed revision, last seen, and **review due** for spaced review. A month timeline. |

Honest limits of what I built:
- **Topic names are free text** (the question's topic, its skill tag, or the homework title). "Fractions" and "Fractions and decimals" are different topics today. The record is only as clean as the labels.
- **The ability numbers are the street's simple model** applied to homework. The cut-offs for "secure" and the review gaps (7, 14, 30, 60 days) are my proposals; they have not been tuned on real children.
- **Not shown to parents yet:** the record exists as an API and is tested, but there is no screen for it.
- **Not run through Alembic on PostgreSQL.** The migration `0040` is written; the dev database was updated by hand.

### Still to design and build, in order
1. **A concept map** with prerequisites, owned by an educator. It replaces free-text topics and lets the planner know what to teach before what. Nothing downstream is reliable without it.
2. **Study sessions:** one row per sitting (device, mode such as phone-on-a-stand, start and end, time on task, camera mount, voice on or off). Today this context is spread across stations and attempts.
3. **A diagnostic:** a short entry test per subject that sets the starting ability, so the first week is not guesswork.
4. **The planner:** picks tomorrow's questions from the record (needs practice first, review-due next, then new), as set out in the v0.2 design.
5. **A feedback loop:** "was this hint helpful" from the child, parent ratings of explanations, and educator edits fed back into prompts and the question cache.
6. **Reports:** a monthly WhatsApp or PDF summary and a year-in-review built from `learning_summaries`.
7. **Retention policy in code:** photos 30 days (S2), detailed attempts N months, summaries and events for the life of the account, everything deleted on account deletion (S3).

## 7. Suggested order of work

1. S1, S2, S3, S7: small changes with large legal and safety value.
2. CI with the backend tests, a PostgreSQL migration run, `tsc`, `eslint` and `next build`.
3. Error reporting and a spend alert on the AI provider (C3).
4. C1 and a Redis-backed shared state (C2, S5), then a job queue.
5. Frontend tests for the child's learn page and the parent dashboard.
6. The concept map, study sessions and diagnostic, then the planner.
