# Drishti frontend

Next.js (App Router) + Tailwind.

| Route | Who | What |
|---|---|---|
| `/` | child | link the tablet once, tap your name, pick a homework or a concept (PIN if set) |
| `/learn` | child | a concept's lesson first, then live camera + prompter, one question at a time |
| `/guardian` | parent or guardian | children, homework and concepts, progress, where each child struggled, link a tablet |

Homework and concepts are set on `/guardian`, or through the MCP server in `../mcp-server` (forward the message or PDF to Claude, or name a concept).

Run: `npm ci && npm run dev` (backend at `BACKEND_URL`, default `http://localhost:8000`; the browser calls it
through the `/api/backend` proxy). Camera access needs https or `localhost`; use `npm run dev:mobile` or
`server.js` for LAN tablets.

The live loop is in `src/hooks/useLiveCoach.ts`; how a graded attempt becomes prompter text is in
`src/lib/coach.ts`.
