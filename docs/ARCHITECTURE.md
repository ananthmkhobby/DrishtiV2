# Drishti – Architecture

---

## Overview

```
  Guardian                                   Child
  ─────────                                  ─────
  /guardian page ─┐                     ┌─ /  (pick name, PIN, task)
  Claude (MCP)  ──┤                     ├─ /learn (lesson, camera, prompter)
                  ▼                     ▼
           ┌─────────────────────────────────────┐
           │  FastAPI backend  (/v1)              │
           │  routers: auth, family, practice     │
           │  guards: app/dependencies.py         │
           ├─────────────────────────────────────┤
           │  practice_service: grade, hint,      │
           │  counter-question, concept lessons   │
           │  ocr/practice_engine: read the page  │
           └──────────────┬──────────────────────┘
                          ▼
              PostgreSQL / SQLite + local disk or S3
```

---

## Components

### Frontend (`frontend/`)
- `src/app/page.tsx` – the child's home: link the tablet once, tap a name, pick a homework or concept.
- `src/app/learn/page.tsx` – one task. A concept opens on its lesson; then the camera and prompter.
- `src/app/guardian/page.tsx` – the guardian's page: children, homework, concepts, rewards, reports, tablets.
- `src/hooks/useLiveCoach.ts` – the live loop: look, upload when the page changed and is still, poll the grade.
- `src/lib/coach.ts` – turns a graded attempt into what the child reads.

### Backend (`backend/app/`)
- `routers/auth.py` – guardian login, tablet linking.
- `routers/family.py` – children, homework, concepts, reports, the kid start flow, station progress.
- `routers/practice.py` – the child's attempts: upload a page, read the grade, ask for the hint.
- `services/practice_service.py` – grading gates, hints, counter-questions, concept generation.
- `ocr/practice_engine.py` – reads the handwritten steps from a photo.
- `demo.py` – scripted grading and sample lessons when `DEMO_MODE=true` (development and test only).

### MCP server (`mcp-server/`)
Logs in as the guardian and calls the same API: `add_homework`, `add_concept`, `list_homework`,
`child_progress`, `link_tablet`, `add_child`, `list_children`.

---

## The Main Flows

**Homework.** Guardian adds questions (`POST /homework` or `/homework/import`). The child starts it on a
linked tablet and gets a station token. Each page photo becomes an attempt, graded in the background.

**Concept.** Guardian names a topic (`POST /concepts`). The AI writes a lesson at the child's grade and
practice questions with worked solutions, stored as a `Session` with `kind = "concept"` and `lesson`.
The child reads the lesson, then answers the questions exactly like homework.

**Grading.** `process_attempt` reads the steps, checks image quality, runs the deterministic checker where
it applies, then the LLM validator. A first mistake gets a counter-question; the hint comes after it.

---

## Security Boundaries

| Token | Who | Can do |
|---|---|---|
| guardian | the guardian's login | everything in their family |
| device | a linked family tablet | list the family's children, start a task, claim a reward |
| station | one child on one task | read that task's progress, upload pages, read its own attempts |

- Every task hangs off a `Session` owned by one guardian. Missing and not-yours both answer 404.
- A station never sees the answer key, the worked solution or the guardian's private note.
- `SKIP_AUTH` works only in development and test. Production refuses to start with it, a default JWT secret
  or wildcard CORS.
