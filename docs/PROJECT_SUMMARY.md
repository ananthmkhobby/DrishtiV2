# Drishti – Project Summary

**Product:** Drishti
**Org:** Xperimentor
**Updated:** 01-Dec-2026
**Classification:** Internal / Engineering

---

## What It Is

Drishti is an app children use at home to **do homework and learn new concepts**. A parent or guardian
sets the work; the child does it on paper in front of a tablet camera, and Drishti follows along step by
step. It never just hands over the answer: it points at the step to check, asks a counter-question, then
gives a hint at the child's grade level.

There are two kinds of task, both set by the guardian:

| Task | How the guardian sets it | What the child sees |
|---|---|---|
| **Homework** | Paste a WhatsApp message, upload a PDF or photo, or forward it to Claude through the MCP server | The questions, one at a time, checked live |
| **Concept** | Name a topic and subject, e.g. "Adding fractions", "Maths" | A short lesson written for their grade, then practice questions checked live |

---

## Who Uses It

| Person | Where | What they do |
|---|---|---|
| Child | `/` and `/learn` on a linked tablet | Tap their name (optional PIN), pick a task, read the lesson for a concept, write the answers on paper |
| Parent or guardian | `/guardian`, or Claude via the MCP server | Add children, set homework and concepts, set rewards and the answer policy, see progress and how independently each child is thinking |

---

## Technology Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router), TypeScript, Tailwind CSS |
| Backend | FastAPI (async), SQLAlchemy (async), Alembic |
| Grading | OpenAI vision reads the page; a deterministic checker (sympy) plus an LLM validate each step |
| Hints | Local Ollama (optional) with OpenAI as the fallback; hints are checked for answer leaks |
| Lessons | OpenAI GPT-4o writes the lesson and practice questions for a concept |
| Database | PostgreSQL (production, Raspberry Pi), SQLite (tests and demo) |
| Storage | Local disk, or S3 when `USE_S3=true` |
| Assistant | MCP server (`mcp-server/`) so Claude can add homework and concepts |

---

## Main Features

- **Live coach:** the tablet glances at the page every few seconds and uploads only when the writing changed and the page is still. Upside-down and tilted pages are straightened.
- **Guided feedback:** "check step 3" first, then a counter-question about the child's reasoning, then a hint. Hints speak at the child's grade.
- **Concepts:** a short lesson before practice, which the child can open again at any time.
- **Answer policy:** per child, "never show answers" or "show after N honest tries".
- **Rewards:** finishing the work that is due soon unlocks reward time, claimed once a day on the server clock.
- **Guardian reports:** an evening summary per child, where each child struggled, an independence score (alone, fixed it themselves, after a hint, answer shown) and coaching cards for common mistakes.
- **Demo mode:** `DEMO_MODE=true` in development gives scripted grading and sample lessons with no AI key.

---

## What Was Removed

Drishti started as ACI (AI Chalkboard Intelligence), a classroom product. Board capture, board OCR, AI
notes and quizzes, lesson plans, textbooks, teacher dashboards, sync, voice commands, TiQer export,
the class radar and the AI tutor are gone, with their tables (migration `0034`). See ADR-022 in
`DECISIONS_LOG.md`.
