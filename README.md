# TalentOps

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
3. **Application**: the candidate applies with a resume (PDF, DOCX or TXT, up to 5 MB). The resume is parsed into a candidate record, a confirmation email is sent, and the application is screened against the job by the LLM (score, strengths, gaps).
4. **Scheduling**: the recruiter schedules an AI interview. A private room is created and the invite is emailed. The room opens 15 minutes before the slot.
5. **Interview**: the candidate checks their microphone, consents to recording and joins. The AI interviewer speaks each question; the candidate answers out loud. The browser detects the end of each answer, the audio is transcribed (Groq Whisper), and the next question is generated from the resume, the job and the previous answers.
6. **Evaluation**: when the interview ends, the transcript is scored against the role's competencies with verbatim evidence. The candidate never sees scores.
7. **Decision**: the hiring manager reviews the scorecard and transcript, can ask questions about the interview, and records a decision. Hire and reject decisions update the application.

## Architecture

```
React 19 + Vite + Tailwind v4 (SPA)
   │  REST (JSON, Bearer token)          WebSocket /api/ws/room/{id}
   ▼                                      ▼
FastAPI (Python 3.11) ─────────────── InterviewController (per room)
   │  auth (PBKDF2 + HMAC tokens, role checks)
   │  LangGraph screening pipeline (intake → screening → coordination)
   │  agents: parser, interviewer, evaluator, debrief, hiring assistant
   ├── Supabase Postgres (candidates, interviews, rooms, scorecards, events …)
   ├── data/hiring.json  (hiring requests, jobs, applications, job-board connections)
   ├── Groq: gpt-oss-120b (LLM), whisper-large-v3-turbo (speech-to-text)
   ├── macOS `say` (text-to-speech, falls back to the browser voice)
   └── SMTP (Gmail or any provider)
```

## Tech stack

- **Backend:** Python 3.11, FastAPI, Uvicorn, Pydantic, LangGraph, httpx, Supabase client
- **AI:** Groq `openai/gpt-oss-120b` (chat), Groq `whisper-large-v3-turbo` (STT), macOS `say` with Premium/Enhanced voices (TTS)
- **Database:** Supabase (Postgres + pgvector), plus a JSON file store for job data
- **Frontend:** React 19, Vite, Tailwind CSS v4, lucide-react icons; no UI framework
- **Email:** SMTP (STARTTLS on 587 or SSL on 465)

## Project structure

```
app/
  main.py                FastAPI app: core endpoints, router registration, WebSocket
  auth.py                staff accounts, password hashing, signed tokens, role guard
  config.py              all settings (read from .env)
  api/routes/            jobs (requests, jobs, applications, careers, emails), staff (login,
                         decisions, dashboards, admin), interviews (scheduling), fairness
  rooms/                 interview rooms: models, room manager, WebSocket controller, REST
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
scripts/create_user.py   create staff accounts (production)
```

## Running locally

**Requirements:** Python 3.11, Node 20+, a Supabase project, a Groq API key. Server-side text-to-speech uses macOS `say`; on other systems the browser voice is used.

```bash
# 1. Backend
pip install -r requirements.txt
cp .env.example .env            # fill in Supabase, Groq and (optionally) SMTP
python -m uvicorn app.main:app --port 8000

# 2. Frontend (new terminal)
cd frontend
npm install
npm run dev                     # http://localhost:5173
```

**Database:** run `db/schema.sql` on an empty Supabase project, then the files in `supabase/migrations/` in name order. Note that `db/schema.sql` drops existing TalentOps tables first.

**Accounts:** in development, three staff accounts are created on first start: `admin@talentops.local`, `recruiter@talentops.local` and `manager@talentops.local`, all with the password in `DEV_SEED_PASSWORD` (see `.env.example`). In production (`IS_PRODUCTION=true`, set `AUTH_SECRET`) create accounts with:

```bash
python scripts/create_user.py you@company.com admin "Your Name"
```

## Key settings (`.env`)

| Setting | Purpose |
|---|---|
| `SUPABASE_URL`, `SUPABASE_KEY` | Database |
| `GROQ_API_KEY` … `GROQ_API_KEY4` | LLM + speech-to-text; keys are rotated automatically if one fails |
| `SMTP_SERVER`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` | Outgoing email; without them emails are logged as "not sent" |
| `ROOM_BASE_URL`, `PUBLIC_SITE_URL` | Public address used in interview links and job-board posts |
| `TTS_VOICE`, `TTS_RATE` | Interviewer voice (macOS) |
| `AUTH_SECRET`, `IS_PRODUCTION` | Token signing secret; disables dev accounts |
| `CORS_ORIGINS` | Allowed frontend origins |

## License & copyright

All rights reserved. Built by **VishnuSuryaTejaa**.

The Nohemi display font is included under its commercial-use licence (`frontend/public/fonts/Nohemi-License.txt`).
