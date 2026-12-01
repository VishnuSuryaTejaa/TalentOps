# TalentOps

**Live:** https://talentops-eight.vercel.app

An AI-assisted hiring platform: hiring managers request roles, recruiters publish jobs and review AI-screened applications, candidates apply without an account and take a spoken AI interview in the browser, and hiring managers decide using an evidence-based scorecard.

**Created and maintained by [VishnuSuryaTejaa](https://github.com/VishnuSuryaTejaa)**

---

## What it does

| Who | Where | What they can do |
|---|---|---|
| **Candidate** (no account) | `/careers`, `/careers/<job>`, `/interview/<room>` | Browse open roles, apply with a resume, get every update by email, take a voice interview from the browser |
| **Recruiter** | `/recruiter` | Turn hiring requests into job posts (AI can draft the description), publish to the careers site and connected job boards, review AI-screened applications, email candidates (AI drafts, recruiter approves), schedule / reschedule / cancel interviews |
| **Hiring manager** | `/manager` | Raise hiring requests, review completed interviews (score, AI summary, competencies, full transcript), ask questions about an interview, record Advance / Hire / Hold / Reject, fairness view |
| **Admin** | `/admin` | Service health, staff accounts and roles, email and activity log; can open every other workspace |

## Hiring flow

1. **Hiring request**: a manager asks recruiting to hire for a role.
2. **Job post**: a recruiter writes (or AI-drafts) the job post and publishes it at `/careers/<slug>`. Connected job boards (LinkedIn API, or a signed webhook for Naukri / Indeed / anything else) receive it with a link back to apply.
3. **Application**: the candidate applies with a resume (PDF, DOCX or TXT, up to 3 MB). The resume is parsed into a candidate record, a confirmation email is sent, and the application is screened against the job by the LLM (score, strengths, gaps).
4. **Scheduling**: the recruiter schedules an AI interview. A private room is created and the invite is emailed. The room opens 15 minutes before the slot.
5. **Interview**: the candidate checks their microphone, consents to recording and joins. The AI interviewer speaks each question; the candidate answers out loud. The browser detects the end of each answer, the audio is transcribed (Groq Whisper), and the next question is generated from the resume, the job and the previous answers. Each turn is one short HTTP request and the interview state is saved after every turn, so a refresh or dropped connection resumes where the candidate left off.
   **Observers:** a signed-in recruiter or hiring manager who opens the same link joins as an observer, never as the candidate. They watch the live transcript, can end the interview, and can send notes to the interviewer ("go deeper on their caching work"). The next question follows pending notes, phrased in the interviewer's own words, and the candidate never sees them. Notes can be left before the interview starts to shape the first question. Staff can open `?as=candidate` to try the candidate view.
6. **Evaluation**: when the interview ends, the transcript is scored against the role's competencies with verbatim evidence. The candidate never sees scores.
7. **Decision**: the hiring manager reviews the scorecard and transcript, can ask questions about the interview, and records a decision. Hire and reject decisions update the application.

## Architecture

```
React 19 + Vite + Tailwind v4 (SPA)            ← Vercel service "frontend"
   │  same-origin /api/*  (JSON, Bearer token for staff)
   ▼
FastAPI (Python 3.12)                          ← Vercel service "backend" (Fluid compute)
   │  auth (PBKDF2 + HMAC tokens, role checks)
   │  interview engine: one request per turn, state in interview_rooms.metadata
   │  LangGraph screening pipeline (intake → screening → coordination)
   │  agents: parser, interviewer, evaluator, debrief, hiring assistant
   ├── Supabase Postgres (candidates, interviews, rooms, scorecards, events …)
   │     └── app_documents (staff accounts, hiring requests, jobs, applications, job boards)
   ├── Groq: gpt-oss-120b (LLM), whisper-large-v3-turbo (speech-to-text)
   ├── Text-to-speech: browser voice on Vercel · macOS `say` locally · Groq Orpheus optional
   └── SMTP (Gmail or any provider)
```

Nothing is kept in server memory between requests, so any serverless instance can serve any request.

## Tech stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic, LangGraph, httpx, Supabase client
- **AI:** Groq `openai/gpt-oss-120b` (chat), Groq `whisper-large-v3-turbo` (STT); text-to-speech from the browser's best natural voice (macOS `say` Premium voices when run on a Mac, Groq Orpheus optional)
- **Database:** Supabase (Postgres + pgvector); a JSON document table (`app_documents`) for accounts and hiring data
- **Hosting:** Vercel (Services: Vite frontend + FastAPI backend in one project)
- **Frontend:** React 19, Vite, Tailwind CSS v4, lucide-react icons; no UI framework
- **Email:** SMTP (STARTTLS on 587 or SSL on 465)

## Project structure

```
app/
  main.py                FastAPI app: core endpoints, router registration, middleware
  auth.py                staff accounts, password hashing, signed tokens, role guard
  config.py              all settings (read from .env)
  api/routes/            jobs (requests, jobs, applications, careers, emails), staff (login,
                         decisions, dashboards, admin), interviews (scheduling), fairness
  rooms/                 interview rooms: models, room manager, turn-based interview engine, REST
  agents/                interviewer, evaluator, manager debrief, resume parser, hiring assistant,
                         screening, consent, reporting, pipeline manager
  graph/                 LangGraph pipeline: state, nodes, supervisor, confidence gate
  services/              database, email, scheduler, speech (STT/TTS), resume parsing/ingest,
                         job boards, hiring store, LLM client, logging, fairness
  rubric/  embeddings/  llm/
frontend/src/
  App.jsx                route table + role guards
  layout/AppShell.jsx    sidebar, breadcrumb, system status
  lib/                   api client, auth context, tiny history router
  components/            design-system UI, interview room, hiring widgets, visuals
  pages/                 careers, login, recruiter/*, manager/*, admin/*
db/schema.sql            base database schema
supabase/migrations/     incremental schema changes
scripts/create_user.py   create staff accounts
scripts/push_env_to_vercel.py   copy settings from .env into the Vercel project
vercel.json              Vercel Services config (frontend + backend, /api routing)
```

## Running locally

**Requirements:** Python 3.11+, Node 20+, a Supabase project, a Groq API key. Server-side text-to-speech uses macOS `say`; on other systems the browser voice is used.

```bash
# 1. Backend
pip install -r requirements.txt
cp .env.example .env            # fill in Supabase, Groq and (optionally) SMTP
python -m uvicorn app.main:app --port 8000

# 2. Frontend (new terminal)
cd frontend
npm install
npm run dev                     # http://localhost:5173 (proxies /api to :8000)
```

**Database:** run `db/schema.sql` on an empty Supabase project, then the files in `supabase/migrations/` in name order (the last one creates `app_documents`). Note that `db/schema.sql` drops existing TalentOps tables first.

**Accounts:** in development, three staff accounts are created on first start: `admin@talentops.local`, `recruiter@talentops.local` and `manager@talentops.local`, all with the password in `DEV_SEED_PASSWORD` (see `.env.example`). In production (`IS_PRODUCTION=true`, set `AUTH_SECRET`) create accounts with:

```bash
python scripts/create_user.py you@company.com admin "Your Name"
```

## Deploying to Vercel

The repo deploys as one Vercel project with two services (`vercel.json`): the Vite app serves every page and `/api/*` goes to FastAPI.

1. **Database:** run `supabase/migrations/20261125000000_app_documents.sql` in the Supabase SQL editor.
2. **Server key:** add the legacy `service_role` key to `.env` as `SUPABASE_SERVICE_ROLE_KEY`.
3. **Link and configure:** `vercel link`, then `python3 scripts/push_env_to_vercel.py` (stores secrets as Vercel Secrets, generates `AUTH_SECRET`, and asks for the password of the demo staff accounts).
4. **Deploy:** push to `main` (with the GitHub integration) or run `vercel deploy --prod`.

If a deployment shows **Blocked** (`TEAM_ACCESS_REQUIRED`), Vercel couldn't match the commit author to the account owner. The repo is private and the project is on the Hobby plan, so the commit email must be a verified email on the GitHub account that is connected to Vercel (GitHub → Settings → Emails).

Production uses `IS_PRODUCTION=true`, keeps its data in the `prod` namespace (local development uses `dev`), and builds invite links from the project's production domain.

## Key settings (`.env`)

| Setting | Purpose |
|---|---|
| `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` | Database (server-only key); `SUPABASE_KEY` (anon) is the legacy fallback |
| `GROQ_API_KEY` … `GROQ_API_KEY4` | LLM + speech-to-text; keys are rotated automatically if one fails |
| `SMTP_SERVER`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` | Outgoing email; without them emails are logged as "not sent" |
| `ROOM_BASE_URL`, `PUBLIC_SITE_URL` | Public address used in interview links and job-board posts |
| `TTS_PROVIDER`, `TTS_VOICE`, `TTS_RATE` | Interviewer voice: `browser` on Vercel, `system` (macOS) locally |
| `AUTH_SECRET`, `IS_PRODUCTION`, `DEV_SEED_PASSWORD` | Token signing secret; production mode; demo-account password |
| `CORS_ORIGINS` | Allowed frontend origins |

## License & copyright

All rights reserved. Built by **VishnuSuryaTejaa**.

The Nohemi display font is included under its commercial-use licence (`frontend/public/fonts/Nohemi-License.txt`).
