# Drishti – API

Base path `/v1`. JSON unless noted. Errors look like `{"error": "CODE", "message": "..."}`.
Interactive docs: `/docs` on a running backend.

**Tokens** (Bearer): `guardian` from `/auth/login`, `device` from `/auth/link`, `station` from a task's
`/start`. Missing and not-yours both answer 404.

---

## Auth
| Method | Path | Token | What |
|---|---|---|---|
| POST | `/auth/login` | – | `{email, password}` → `{access_token}` (guardian) |
| POST | `/auth/link` | – | `{code}` → `{access_token}` (device). The code is single use, 15 minutes |
| POST | `/family/link-code` | guardian | → `{code, expires_at}` for linking a tablet |

## Children
| Method | Path | Token | What |
|---|---|---|---|
| GET | `/children` | guardian, device | names, grades, avatars, `has_pin`, reward and answer settings |
| POST | `/children` | guardian | `{name, grade?, avatar?, pin?, reward_minutes?, reward_label?, answer_after_tries?}` |
| PATCH | `/children/{id}` | guardian | same fields; `clear_pin`; `reward_minutes: 0` turns the reward off; `answer_after_tries: 0` = never |

## Setting work (guardian)
| Method | Path | What |
|---|---|---|
| POST | `/homework` | `{title, subject, grade?, due_on?, child_id?, questions: [{text, solution_steps?, final_answer?, common_mistakes?, topic?, difficulty?, answer_domain?}]}` |
| POST | `/homework/import` | multipart: `text` and/or `file` (PDF, text, or photo in demo mode), optional `title`, `subject`, `child_id`, `due_on`. Splits the questions by their numbering |
| POST | `/concepts` | `{topic, subject, child_id?, grade?, due_on?, count? (1–8, default 4)}` → `{homework_id, title, subject, kind: "concept", lesson, questions}`. Grade defaults to the child's. 502 `GENERATION_FAILED` if no lesson could be written |

`child_id` left out = the task is for every child in the family.

## Reports (guardian)
| Method | Path | What |
|---|---|---|
| GET | `/homework?child_id=` | every task with `kind` and each child's status (`new`, `in_progress`, `done`) |
| GET | `/children/{id}/progress` | per task and question: solved, tries, last state, what they struggled with |
| GET | `/children/{id}/independence` | this week vs last: alone, fixed it themselves, after a hint, answer shown; coaching cards |
| GET | `/family/tonight` | one evening line per child (`ok`, `nudge`, `help`) and a coaching card when needed |

## Child (device token)
| Method | Path | What |
|---|---|---|
| GET | `/kid/children/{id}/homework` | open tasks with `kind`, progress, and today's reward |
| POST | `/kid/children/{id}/homework/{task_id}/start` | `{pin?}` → `{access_token, station_id, session_id, done}` (station token) |
| POST | `/kid/children/{id}/reward/claim` | once a day, after the work due soon is done |

## Child working a task (station token)
| Method | Path | What |
|---|---|---|
| GET | `/practice-stations/{id}/progress` | `{homework_title, kind, lesson, total, solved, position, question_id, question_text, done, can_reveal, tries, reveal_after}` |
| POST | `/practice-stations/{id}/next` | move to the next unsolved question |
| POST | `/practice-stations/{id}/attempts` | multipart `image` (JPEG/PNG) or `audio` → attempt (`status: processing`), graded in the background |
| GET | `/practice-attempts/{id}` | the graded attempt: `student_state`, `recognized_steps`, `error_step_index`, `counter_question`, `hint_text`, … |
| POST | `/practice-attempts/{id}/skip-explanation` | skip the counter-question and get the hint |
| POST | `/practice-stations/{id}/reveal` | `{answer, steps}`, only when the child's answer policy allows it |

`student_state` values: `progressing`, `stuck`, `misconception`, `solved`, `guardian_required`, `revealed`.

## Health
`GET /health`, `GET /health/ready` (no `/v1` prefix).
