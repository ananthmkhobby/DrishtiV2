# Drishti

Drishti helps children become independent learners. Homework is where it starts: a calm buddy that asks before it tells, so children need
less help each week, and a parent area that shows how much less. Also **Namma Bengaluru**, a small 3D neighbourhood where children can walk
around, meet invented "people of Bengaluru", and (with both parents' approval) meet real friends.

| Part | Where | Stack |
|---|---|---|
| Backend API | [`backend/`](backend) | FastAPI, SQLAlchemy (async), Alembic, SQLite for dev / PostgreSQL for production |
| Kids' screen and parent area | [`frontend/`](frontend) | Next.js 16, React 19, Tailwind 4, three.js |
| Docs | [`docs/`](docs) | Architecture, API, local runbook, WhatsApp setup |

## What is in it

- **Kids' screen** (`/`): idle clock with a live 3D street. Two ways in, **Enter Drishti** (talk to the buddy, homework, books)
  and **Visit Namma Bengaluru**. Both go through *who's here?* and a 4-digit PIN.
- **Parent area** (`/guardian`): add children, forward homework, upload textbooks, set rules, manage friendships.
- **WhatsApp**: forward a school note to the box's number and it becomes homework (Twilio sandbox, see
  [docs/WHATSAPP_TWILIO.md](docs/WHATSAPP_TWILIO.md)).
- **Second screen (Connect)**: on a TV or laptop open `/display`; it shows a 6-digit code. On the phone-on-a-stand set-up screen type it under
  *Show on a bigger screen*. The phone stays the camera and voice; the big screen shows the question, hints and answer, and goes calm while the
  child writes. It clears if the phone goes quiet for 30 seconds. Plain static page, so old TV browsers can run it. The text scales to fit any
  screen shape; press **F** (or double-click) for full screen and **T** for a light screen. Open `/display?demo=1` to check a TV or projector
  with sample screens and no phone.
- **Textbook library**: parents upload PDFs; homework is built from the textbook first, then extended.
- **Namma Bengaluru safety rules** (enforced on the server): off by default per child; children see only made-up
  nicknames; fixed phrases only, no free typing between children; a friendship needs **both** parents to agree;
  children start invisible; parents can read an activity log.

## Requirements

- Python 3.11 or newer
- Node.js 20 or newer and npm
- Optional: Docker (only for PostgreSQL), an OpenAI API key (AI replies), a Twilio account (WhatsApp)

## Quick start (SQLite, no external services)

### 1. Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[ai,dev]"
cp .env.example .env
```

Edit `.env` and set the database to SQLite for local work:

```bash
DATABASE_URL=sqlite+aiosqlite:///./dev.db
SKIP_AUTH=true        # local only: every request is treated as the dev parent
```

Create the tables and start the server:

```bash
DATABASE_URL=sqlite+aiosqlite:///./dev.db python scripts/create_db.py
uvicorn app.main:app --reload --port 8000
```

API docs: http://localhost:8000/docs

> **Never** set `SKIP_AUTH=true` on a server anyone else can reach. It switches sign-in off.

### 2. Frontend

```bash
cd frontend
npm install
BACKEND_URL=http://localhost:8000 npm run dev
```

Open http://localhost:3000. The parent area is at http://localhost:3000/guardian.

### 3. Optional: sample data

```bash
cd backend
python scripts/seed_demo.py     # builds demo.db with a demo family, no AI key needed
```

For the seeded family set `DATABASE_URL=sqlite+aiosqlite:///./demo.db`, `SKIP_AUTH=false` and
`DEMO_MODE=true` in the backend environment and restart the API. Sign in as
`demo@drishti.local` / `demo-password`. Under **Devices**, choose **Use this tablet for my children**,
then open the kids' screen. Running the seed script again resets the demo family's work.

### Try local handwriting recognition and grading

Set `LOCAL_HOMEWORK_SCAN=true` in the backend environment and restart the API. This applies to all
homework stations on that server and takes precedence over scripted demo grading. Choose **Ben**
(demo PIN `1234`), then **Homework** and **Times tables 2, 5 and 10**. On localhost or HTTPS, select
**Start camera**. With scanning alone, tap **Scan page** to preview a transcription and confidence
for each line. These previews do not count as tries.

Set `LOCAL_HOMEWORK_GRADING=true` as well to enable local grading. Restart the API after changing
either setting. For questions with numeric keys, **Auto scan & grade** is selected by default.

- Show one final number, fraction or complete equation in good light. After the page settles, the
  app waits for two matching, confident reads before checking the answer. Keep other writing out of view.
- After a wrong answer, show a correction. Each distinct numeric value counts once per question in
  automatic mode, even if the camera restarts. A correct answer updates progress and stops the camera.
- **Next question** resumes automatic reading after a correct automatic check. If two questions have
  the same answer, show the full new equation or use manual mode. Hiding the tab stops the camera.
- Turn off **Auto scan & grade** to use **Scan page**, edit the final line and select **Check answer**.
  Use this if the reader struggles with handwriting or the page has several lines.

Frames go to the local API for offline recognition. No photos are saved or sent to cloud AI.
The server records submitted answers and results locally and checks final values only. Questions
without a supported numeric key remain scan-only. Turn both flags off to restore the usual live coach.

## Configuration

All backend settings live in `backend/.env` (template: [`backend/.env.example`](backend/.env.example)). The ones you will touch:

| Variable | What it does |
|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///./dev.db` for local, `postgresql+asyncpg://...` for production |
| `JWT_SECRET_KEY` | Signs sign-in tokens. **Change it** outside local development |
| `SKIP_AUTH` | `true` bypasses sign-in. Local development only |
| `OPENAI_API_KEY` | Enables AI replies and checks. Without it the app falls back to simple built-in behaviour |
| `WHATSAPP_NUMBER`, `WHATSAPP_PREFILL` | The number and first message shown in the registration QR code |
| `TWILIO_AUTH_TOKEN`, `TWILIO_ACCOUNT_SID`, `TWILIO_WEBHOOK_URL` | WhatsApp via Twilio. The account SID is needed for photos and PDFs |
| `UPLOAD_DIR`, `USE_S3` | Where textbooks and uploads are stored |

Frontend: copy `frontend/.env.example` to `frontend/.env.local` if you need to change the backend URL. In dev, `BACKEND_URL`
(default `http://localhost:8000`) controls where `/api/backend/*` is proxied.

## WhatsApp (Twilio sandbox)

1. Start the backend and expose it: `cloudflared tunnel --url http://localhost:8000`.
2. In the Twilio console, set the sandbox webhook to `https://<tunnel-host>/v1/whatsapp/twilio` (POST).
3. Put the auth token, the public URL and the sandbox number in `backend/.env`, set `SKIP_AUTH=false`, restart.
4. A parent registers by scanning the QR code from the parent area; after that, forwarded messages become homework.

Full steps and caveats: [docs/WHATSAPP_TWILIO.md](docs/WHATSAPP_TWILIO.md). Rotate any token that has been shared in chat or logs.

## Running tests and checks

```bash
# backend (from backend/, venv active)
python -m pytest -q

# frontend (from frontend/)
npx tsc --noEmit
npx eslint src
```

## PostgreSQL and production

```bash
docker compose up -d postgres            # from the repo root
cd backend && alembic upgrade head       # uses DATABASE_URL, Postgres only (migrations use JSONB)
```

Deployment files are in [`deploy/`](deploy), plus `backend/Dockerfile`, `backend/fly.toml` and `backend/railway.toml`.
A Raspberry Pi install is described in [docs/PI_DEPLOYMENT.md](docs/PI_DEPLOYMENT.md).

## Notes for contributors

- The frontend uses a recent Next.js with breaking changes. Read the guide in `frontend/node_modules/next/dist/docs/`
  before changing routing or config (see `frontend/AGENTS.md`).
- Neighbourhood presence (who is in the street, open challenges) is held in memory per server process, so run a single
  backend process, or move it to Redis before scaling out.
- Anything that lets children meet each other needs a child-privacy review (for India, the DPDP Act) before launch.

## More documentation

[`docs/LOCAL_RUNBOOK.md`](docs/LOCAL_RUNBOOK.md) · [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/API_SPEC.md`](docs/API_SPEC.md) ·
[`docs/DATA_MODEL.md`](docs/DATA_MODEL.md) · [`docs/TEST_PLAN.md`](docs/TEST_PLAN.md)
