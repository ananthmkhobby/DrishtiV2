# Drishti – Data Model

Nine tables. Some names are older than the home product (`teachers` holds guardian accounts, `sessions`
holds tasks); they were kept so existing databases need no rename.

```
teachers (guardian account)
 ├── children
 └── sessions (one homework or concept)  ── child_id → children (null = every child in the family)
      ├── practice_questions
      └── practice_stations (one child on one task) ── child_id → children
           └── practice_attempts (one page photo or spoken answer, graded)
                practice_attempt_summaries (older attempts folded together)
misconceptions (shared library, used for grading and coaching cards)
```

---

## teachers – the guardian's account
| Column | Notes |
|---|---|
| `id`, `name`, `email` (unique), `password_hash` | login |
| `is_active` | an inactive account's tokens stop working at once |
| `link_code_hash`, `link_code_expires_at` | the single-use tablet link code (sha256 only) |
| `last_login_at`, `created_at`, `updated_at` | |

## children
| Column | Notes |
|---|---|
| `parent_id` → `teachers.id` | the guardian who owns this child |
| `name`, `grade`, `avatar` | `grade` drives the lesson and hint level |
| `pin_hash` | optional 4–6 digit PIN (5 wrong tries lock for a minute) |
| `reward_minutes`, `reward_label` | reward for finishing the work due soon |
| `reward_claimed_at`, `reward_ends_at` | today's claim, on the server clock |
| `answer_after_tries` | null = never show the answer; N = show after N honest tries |

## sessions – one task
| Column | Notes |
|---|---|
| `teacher_id` → `teachers.id`, `child_id` → `children.id` | owner, and the child it is for |
| `kind` | `homework` (questions given) or `concept` (lesson, then practice) |
| `lesson` | the lesson text, for a concept |
| `title`, `subject`, `grade`, `due_on` | for a concept, `title` is the topic |
| `status` | `active` or `completed` |
| `deleted_at` | soft delete |

## practice_questions
`session_id`, `position` (order in the task), `text`, `subject`, `topic`, `difficulty`, `answer_domain`
(`numeric`, `algebraic`, `conceptual`, `diagram`, `other`), `expected_solution_graph` (accepted approaches
and steps), `final_answer`, `known_misconceptions`, `source` (`guardian` or `ai_generated`), `status`
(only `approved` questions can be worked).

## practice_stations – a child on one task
`session_id`, `child_id`, `label`, `active_question_id`, `status`, `last_capture_at`, `teacher_note`
(the guardian's private note, never sent to a tablet).

## practice_attempts
One capture, graded in the background. Key columns: `question_id`, `station_id`, `input_type` (`image` or
`audio`), `capture_quality_status`/`_reason`, `recognized_steps`, `validation_status`, `error_step_index`,
`misconception_code`, `student_state` (`progressing`, `stuck`, `misconception`, `solved`,
`guardian_required`, `revealed`), `counter_question`, `explanation_outcome`, `hint_level`, `hint_text`,
`post_hint_outcome`, `status` (`processing`, `complete`, `failed`).

## practice_attempt_summaries
Keeps the history small: older attempts per question and station are folded into one row
(`attempts_summarized`, `solved`, `misconception_codes`, `hint_levels_seen`).

## misconceptions
The shared library of common mistakes per subject and grade band (`code`, `subject_key`, `grade_min`,
`grade_max`, `title`, `description`, `typical_work`). Seeded by `scripts/seed_misconceptions.py`.

---

## Migrations

Alembic, Postgres. `0034_home_learning_only` drops the classroom tables and columns, adds
`sessions.kind` and `sessions.lesson`, and renames stored `teacher`/`parent` values to `guardian`. It has
no downgrade: take a backup before upgrading. Tests and the demo build their SQLite schema from the models.
