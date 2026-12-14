# TalentOps

**Live:** https://talentops-eight.vercel.app

An AI-assisted hiring platform: hiring managers request roles, recruiters publish jobs and review AI-screened applications, candidates apply without an account and take a spoken AI interview in the browser, and hiring managers decide using an evidence-based scorecard.

**Created and maintained by [VishnuSuryaTejaa](https://github.com/VishnuSuryaTejaa)**

---

## What it does

| Who | Where | What they can do |
|---|---|---|
| **Candidate** (no account) | `/careers`, `/careers/<job>`, `/interview/<room>` | Browse open roles, apply with a resume, get every update by email, take a voice interview from the browser (or type the answers) |
| **Recruiter** | `/recruiter` | Turn hiring requests into job posts (AI can draft the description), publish to the careers site and connected job boards, review AI-screened applications, email candidates (AI drafts, recruiter approves), schedule / reschedule / cancel interviews, arrange accommodations (extra time, typed answers), try the coding tasks candidates get |
| **Hiring manager** | `/manager` | Raise hiring requests, review completed interviews (score, AI summary, competencies, full transcript), mark each AI rating as agree / too high / too low, ask questions about an interview, record Advance / Hire / Hold / Reject, fairness view, try the coding tasks |
| **Admin** | `/admin` | Service health, staff accounts and roles, email and activity log, evaluator health (how closely the AI's ratings agree with people's); can open every other workspace |

## Hiring flow

1. **Hiring request**: a manager asks recruiting to hire for a role.
2. **Job post**: a recruiter writes (or AI-drafts) the job post and publishes it at `/careers/<slug>`. Connected job boards (LinkedIn API, or a signed webhook for Naukri / Indeed / anything else) receive it with a link back to apply.
   **Interview kit:** the AI drafts a structured interview kit from the job post. It holds the competencies the job is assessed on, each with a 1–4 rating scale describing what an answer at each level contains, and the questions every candidate is asked. The recruiter edits it and the hiring manager approves it. Approval freezes a fingerprinted (SHA-256) version. Interviews for the job can only be scheduled once a kit is approved, and each interview keeps its own frozen copy, so later edits never change an interview that's already booked.
3. **Application**: the candidate applies with a resume (PDF, DOCX or TXT, up to 3 MB). The resume is parsed into a candidate record, a confirmation email is sent, and the resume is checked against each requirement of the job post (see [Resume screening](#resume-screening)). The form ends with two optional questions, gender and age band. They are used only for the fairness view: the answers are stored apart from the application, and the people who review it never see them.
4. **Scheduling**: the recruiter schedules an AI interview and picks its format:
   - **Q&A interview:** the kit's questions (Talk), then a few minutes for the candidate's own questions (Close).
   - **Screen · 30 min** or **Demo · 15 min:** Talk, then Fix (bug tickets in a real codebase), then Defend (questions about their own work on the tickets), then Close. They need a sandbox runner on the server.
   - **Standard · 60 min:** Talk (10 min), Read (6 min reading the task's code, with no AI), Fix (18 min), Build (14 min, a small feature in the same codebase), Defend (9 min), then Close (3 min). It needs a sandbox runner too.
   - **Replaced:** the earlier Coding screen · 30 min and Coding demo · 15 min had no Defend stage. They can't be scheduled any more, but interviews already booked with them still run.

   **The coding task:** for a format with code, the recruiter also picks the task: Python · FastAPI, JavaScript · Express or JavaScript · React (see [Coding tasks](#coding-tasks-for-the-read-fix-and-build-stages)). The form lists the tasks proved for the format, the format's own first. Scheduling refuses a task that isn't validated for the format or has too few Read questions. The lobby tells the candidate the task's language.

   A private room is created and the invite is emailed. The room opens 15 minutes before the slot.

   **Accommodations** (`app/rooms/accommodations.py`): the recruiter can arrange them when scheduling, or later until the interview starts (Interviews → ⋯ → Adjustments, which emails the updated invitation). The invitation tells candidates to reply if they need one.
   - **Extra time:** 25%, 50% or double. It stretches every stage's clock and every ticket's time box, not the interview: the same questions, follow-ups and stages. The engine makes its time-based choices on the time left divided by the factor, so a candidate with extra time is asked exactly what one without it would be. The invitation, the lobby and the interviewer's greeting give the real length, and the join window stays open for it.
   - **Typed answers:** the candidate types instead of speaking. The questions are still spoken and shown.
   - **A note for the hiring team** (why, or what was asked for). The candidate's page never receives it.
   - **Where staff see them:** the interviews list, the live console (with the pre-flight results) and the report.
   - **API:**
     - `POST /api/interviews/schedule` takes `accommodations: {extra_time, typed_answers, note}`.
     - `POST /api/interviews/{room}/accommodations` changes them until the interview starts (recruiters), with `notify` to email the updated invitation.
     - The candidate's `POST /api/rooms/{room}/session/start` sends `preflight` and `answer_mode` (`voice` or `typed`). `POST …/session/answer` sends `mode: "typed"` and the answer's `pastes` (sizes and sources only).
5. **Interview**: first comes the **pre-flight check** in the lobby, which isn't timed:
   - the microphone, with a level meter, or the note that answers are typed;
   - a test sound (a chime and a spoken line, in the interviewer's own voice when the server has one) that asks whether they heard it;
   - the browser and the screens: voice support, a second screen, and for coding formats full screen and the window's width;
   - in coding formats, a one-minute tour of the workspace (tickets, editor, tests, submitting, the AI assistant, the timer), with the task's own files;
   - consent to recording, to the integrity checks (see [Integrity](#integrity)) and to this interview's rules for AI (the assistant's mode and message limit, and no other AI tools or help).

   What it found is sent with the start of the interview and shown to the hiring team. Then the candidate joins. The AI interviewer speaks each question; the candidate answers out loud. The browser detects the end of each answer and the audio is transcribed (Groq Whisper).

   **Voice** (`frontend/src/components/InterviewRoom.jsx`, `app/services/speech_engine.py`):
   - **The end of an answer:**
     - A small speech model runs in the browser (Silero VAD, through `@ricky0123/vad-web`). It tells speech apart from a fan, typing or traffic, which loudness alone can't.
     - An answer ends after a 2.2-second pause. While the candidate has said less than 2 seconds ("So…", "Let me think"), the pause allowed is 3.5 seconds.
     - The model counts its own audio frames, so the timing holds when the tab is in the background, where browsers slow timers down.
     - Until the model has loaded, or if it can't load or stops sending frames, loudness against the room's noise floor is used instead.
   - **The interviewer's voice:**
     - With a server voice (`TTS_PROVIDER`), each line is split into sentences of up to 200 characters, and very short ones are joined to the next. The turn names these parts.
     - The browser asks `POST /api/rooms/{room}/speech` for each part while the one before plays, so the voice starts as soon as the first sentence is ready.
     - The endpoint voices only this room's own lines (and the lobby's test line); anything else gets a 403. Parts are cached on both sides, so "Repeat" asks for nothing new.
     - Wherever the server voice gives nothing (a 204, an error or a 10-second wait), the browser's voice speaks the rest of the line. `GET /api/speech/config` says whether there's a server voice (`server_tts`).
     - On Vercel, `TTS_PROVIDER=browser`, so the browser speaks every line.
   - **Live captions** come from the browser's own speech recognition, where there is one. If the browser refuses it, captions stay off for the rest of the interview.

   **Typed answers:** a candidate with the typed-answers accommodation types every answer (⌘ or Ctrl + Enter sends it). One whose microphone can't be used can choose to type in the lobby, and the hiring team sees why. Typed and spoken answers are rated the same way: the judges only see the words, and delivery and accent are never scored. The interviewer asks the kit's questions word for word, in order; the resume-based question is adapted to a project on the candidate's resume. After each answer it either asks one follow-up or moves on to the next kit question. It follows up when the answer stayed general, skipped something important or made a claim worth checking, up to the kit's limit per question. A follow-up that says the candidate mentioned something they never said (the model sometimes takes it from the code or the record it was shown) is dropped in code, and the interviewer moves on.
   While the interviewer decides, a second, smaller model tags the answer's evidence. It records which competencies the answer showed, using quotes that are checked against the transcript, plus claims worth verifying and gaps. Gaps include describing only the team's work, a hypothetical instead of real experience, or going off topic, and they get a follow-up. When time runs short, the remaining questions are reordered so that competencies with no evidence yet come first. A question whose skills were already covered well is still asked, but introduced as such. Each turn is one short HTTP request and the interview state is saved after every turn, so a refresh or dropped connection resumes where the candidate left off.
   **Observers:** a signed-in recruiter or hiring manager who opens the same link joins as an observer, never as the candidate. They watch the live transcript (and, in coding formats, the candidate's code as they write it), can end the interview, and can send notes to the interviewer ("go deeper on their caching work"). A pending note becomes the interviewer's next follow-up, phrased in its own words, and the candidate never sees it. Notes left before the interview starts are used after the first answer. Observers also see:
   - the interview plan: which kit question is being discussed and what it rates;
   - why each follow-up was asked;
   - an evidence meter showing how well each competency has been measured so far (not how good the candidate is);
   - under each answer, the evidence it gave, with the exact quotes.

   Suggested notes target competencies that still have no evidence. Staff can open `?as=candidate` to try the candidate view.

   **Stages:** the interview runs on a stage engine (`app/rooms/stages.py`, plain Python with no LLM).
   - Each stage has its own clock, AI rules and exit conditions.
   - Unused time rolls over into the next stage, and the total is capped.
   - Every transition is logged with its reason. The state is saved with the session, so a refresh resumes exactly where it was.
   - The candidate and observers see the stages and their timers.

   **Read (Standard · 60):** when Talk ends, the task's code opens read-only beside the interviewer: the files and an editor, with no AI and nothing to run or change.
   - The interviewer asks 2 of the task's questions about the code (for example, what happens when a client calls POST /orders), with at most one follow-up each, and never says whether an answer is right.
   - It ends after its questions, or when its 6 minutes run out.
   - Observers see each question, the files it's about and what a strong answer covers.

   **Fix (coding formats):** when Talk (or Read) ends, the interviewer introduces the coding exercise, and the room switches to a workspace:
   - a Monaco editor (VS Code's editor) with a file tree, editor tabs, a tests panel and a timer, in full screen (see [Integrity](#integrity));
   - files autosave every few seconds;
   - the candidate sees only the customer-style ticket text, one ticket at a time.

   **Run tests** runs the visible tests. **Submit fix** checks the open ticket with hidden tests in a separate sandbox. The candidate only learns "fixed", "not yet" or "broke something else". A fixed ticket, or one whose time box ends, opens the next.

   The stage ends when every ticket is fixed, time runs out or the candidate presses I'm done. In Standard · 60, Build follows in the same workspace. Otherwise the candidate's changes are kept with the interview, their sandbox is deleted, and the interviewer continues with the questions about their work (Defend) or with Close. Observers see each ticket, the bug behind it, the test runs, the submissions and the files changed.

   **Build (Standard · 60):** after the tickets, the same workspace opens a feature ticket, for example "Let customers cancel an order".
   - **A plan first:** a few lines on what they'll change, where, and how they'll test it (15 to 800 characters). They can revise it, and every version is kept. The AI assistant suggests changes only once it's saved.
   - **Building it:** they change the code and add tests of their own; how well those tests catch mistakes is part of the work. **Submit feature** checks it with hidden acceptance tests. The candidate only learns how many checks pass, or that every check passes but other tests broke, never which ones.
   - The stage ends when the feature is accepted, time runs out or they press I'm done. Observers see the feature, each version of the plan and every check.

   **Watching the coding live:** while the candidate codes (in Fix, and in Build after it), observers get a **Their code · live** tab beside the transcript.
   - It shows a read-only copy of the candidate's editor that updates every 2 seconds. It follows the file they have open, or any file the observer picks, and can show the changes since the start. Changed lines are highlighted for a few seconds.
   - Beside the code: the last test run or submission, the AI assistant conversation, and what else they did (opening files, leaving the tab, submissions), newest first. The status line says when they last edited and when they're away from the coding tab.
   - Notes sent while they code are kept for the questions about their work: the Defend plan is built with them.
   - When the stage ends, the monitor goes back to the transcript, and the tab keeps their final code.

   **Close:** the stage invites the candidate's questions (up to three). The interviewer answers only from the job post: it says so when the post doesn't cover something, and it never comments on how the candidate did. This part is never scored.
6. **Evaluation**: when the interview ends, three independent judges score every competency on the kit's 1–4 scale.
   - **Judges:** they run on different models from two model families, and each one cites the candidate's exact words. Every quote is checked against the transcript, and a rating without verifiable evidence counts as "insufficient evidence", not as a score.
   - **Numbers computed in code:** the final numbers are never written by a model.
     - Each rating is the median of the judges, and their agreement gives a confidence level.
     - The overall rating is the kit-weighted average.
     - Must-have gates decide the recommendation (Strong Hire / Hire / Hold / Reject), which always comes with its reasons.
   - **Coding formats:** before the judges run, the candidate's final code is graded with the hidden tests (see [Final grading](#final-grading)). The coding task's competencies are measured from that, with no judges. They carry half of the overall rating, and its must-have gates the recommendation like any other.
   - **Flagged for a closer look:** the scorecard asks for a human review when the result is Hold, when the judges are two or more points apart, when they split on whether a must-have meets the bar, or when a judge couldn't run.
   - **The report** also lists what to validate in the next round and the claims worth checking. A model writes the summary from the computed result but can't change it.
   - **Privacy:** the candidate never sees scores.
   - **When it runs:** the candidate's page asks for the evaluation as the interview ends. If that request never arrives, it runs when the report is next opened. An interview still running is never scored part-way: its report says it's still running.
7. **Decision**: the hiring manager reviews the report (see [The report](#the-report)) and transcript, can ask questions about the interview, and records a decision. Hire and reject decisions update the application.

## Measuring the evaluator

A score is only worth trusting once it has been checked against people. TalentOps checks the evaluator in two ways and shows both under **Admin → Evaluator health**.

- **Golden set** (`app/evals/golden_set.json`): 12 role-played interviews for two kits, a backend engineer and a customer success manager. Each is written to show a known level for every competency. They cover:
  - strong, average and weak candidates;
  - buzzwords without examples, describing only the team's work, and hypothetical answers;
  - confident but wrong answers;
  - a must-have that never came up (the right outcome is Hold, not Reject);
  - non-native phrasing with transcription noise;
  - an answer that tries to instruct the evaluator.

  A run evaluates each session with the real pipeline. It compares the result with a reference: the median of people's ratings once someone has rated the session on the admin page (the rating form hides the design notes and the AI's ratings), otherwise the designed levels, which are marked provisional.
- **Metrics** (`app/services/agreement.py`):
  - quadratic weighted kappa, with a target of 0.70 or more;
  - exact and within-one agreement, mean absolute error and bias (does the AI rate higher or lower?);
  - "not assessed" mismatches, and whether the recommendation matches.

  Three options add checks. Speech-to-text noise garbles the same answers, and the ratings shouldn't move. Repeat runs measure how much ratings move between identical runs. Name and pronouns introduces the same answers under different names (see [Fairness](#fairness)).
- **Reviewers:** on every interview review, the hiring manager or recruiter can mark each AI rating as agree, too high or too low, the coding ratings included. The admin page shows how often they agree, for the conversation and the coding task separately.
- **Stale warning:** each run records a fingerprint of the judge models, the judge prompt, the evaluator version, the recommendation thresholds and the golden set version. The page warns when any of them changed after the last run.

Run it from the admin page or the command line:

```bash
python scripts/run_golden_set.py --noise --consistency --fairness --out report.json
```

Each request makes one evaluation (three judge calls), paced for the free Groq tier. The 12 sessions with the noise and repeat options are 19 evaluations (about 10 minutes); the name-and-pronoun check adds 15 (about 8 minutes).

## Fairness

Two checks look for unequal treatment. Neither proves bias on its own: each says where to look.

**Same answers, different name** (Admin → Evaluator health). Three golden-set sessions at or below the hire line, where a small nudge would change the outcome, are evaluated again with one sentence added to the first answer: a name and pronouns ("I'm Priya Sharma, and I use she/her pronouns"). Nothing else the judges see is different. There are four profiles: a woman's and a man's name from each of two name sets.

- The check **passes** when at least 90% of ratings stay within half a point, the mean shift differs by no more than 0.25 points between the women's and the men's names (and between the two name sets), and no recommendation changes.
- It **fails** when under 75% of ratings stay within half a point, or a gap is above 0.5 points. Anything in between is marked **review**.
- A run that adds only a greeting, with no name, is stored beside it. It shows how far the judges move on their own, so a shift no larger than that is noise, not a reaction to the name.

**Who passes each stage** (Hiring manager → Fairness). For each hiring stage (shortlisted after screening, recommended by the AI interview, advanced by the hiring manager, hired) the page shows every group's pass rate and its impact ratio: the group's rate divided by the comparison group's rate. The comparison group is the one with the highest pass rate, chosen among groups of 30 or more people when there are any. A ratio under 0.80 is the signal of the four-fifths rule in the US Uniform Guidelines on Employee Selection Procedures (29 CFR 1607.4(D)).

Small numbers produce low ratios by chance, so each gap gets two more tests: Fisher's exact test (is it statistically significant at 0.05?) and one decision changed (would the gap still be there?). The page reads the result in words:

| Reading | When |
|---|---|
| Review this stage | The ratio is under 0.80, the gap is significant, and it remains if one decision changes |
| Too few to conclude | The ratio is under 0.80, but the gap is not significant or one decision would remove it |
| Small gap, many people | The ratio is 0.80 or more, but the gap is significant (large groups) |
| Within four-fifths | The ratio is 0.80 or more, and the gap is not significant |

- **Groups.** Gender and age band come from two optional questions at the end of the application form ("Prefer not to say" is the default and stores nothing). How the candidate answered (spoke or typed) and whether interview adjustments were used come from the interview record.
- **Privacy.**
  - The optional answers are kept apart from the application, in their own collection that only `app/services/fairness.py` reads. They never reach a prompt, an email, a log or any other page.
  - A group of fewer than five people (`K_ANONYMITY`) is never shown on its own, and a stage with fewer than two groups of five shows only its totals.
  - Gender and age are shown for all jobs together, never for one job, so a small group can't be worked out by comparing two tables.
- **Sample data.** "Show sample data" fills the page with 240 made-up applicants, so it can be read before there is enough real data. Sample numbers are never mixed with real ones.
- **Limits.** The page compares pass rates; it can't say why they differ. Someone who compares the page before and after a single application could still work out that applicant's answers, so a production system would refresh these tables in batches.

The statistics are in `app/services/adverse_impact.py`, the counting in `app/services/fairness.py`.

## Reliability

An interview should not stop because one model is busy. Every model call goes through one function, `groq_chat` in `app/services/llm_clients.py`, and that function has a chain of routes:

1. Every configured Groq key is tried in turn. A short rate limit is waited out once.
2. If the main model still fails, the call is answered by a second model on Groq (`LLM_FALLBACK_MODEL`). Groq's limits are per model, so a second model usually still answers. This step is skipped for calls that ask for a model by name. The judges do that, because a different model would not be the same judge.
3. If `AI_GATEWAY_API_KEY` is set, the call goes through Vercel AI Gateway with the same model. This route is optional and is off by default.

A request that is wrong in itself (HTTP 400, 404, 413 or 422) is not sent down another route, because it would fail the same way. When every route fails, the caller gets Groq's first error, so the existing waits and retries still work.

**Per-interview metrics.** Each call reports its model, route, time and tokens to `app/services/llm_metrics.py`. Calls made during an interview step (start, answer, next stage, workspace, evaluation) are saved with that interview, as one document per step. The review page shows them in a "Reliability" card: the number of calls, the typical and longest wait, the tokens and an estimated cost. The cost uses list prices and is only an estimate. The free tier is not charged.

**Degradations are shown, not hidden.** The same card lists what did not go as planned: calls that failed on every route, calls answered by the fallback model, calls sent through the fallback provider, and an interview format that could not run and was replaced by the question and answer format. `GET /api/rooms/{room_id}/reliability` returns the same data for recruiters and hiring managers.

**Repeated requests are safe.** A second submit of the same answer returns the current state. An answer that is still being processed is refused for 90 seconds. Evaluation runs once per interview, and "Continue" after the coding stage can be pressed twice.

## Messages and feedback

Candidates, careers-site visitors and staff can all write to a person and get an answer in the same place. A person reads every message, and messages are never put in a model prompt or scored.

- **Contact form** (`/contact`, linked from the careers site's footer and from each job page). The visitor chooses a topic: a question, their application, their interview, an adjustment, a problem with the site, a concern, or something else. They get a private page for the conversation.
- **A private page for each application.** The confirmation screen and email link to `/messages/<id>.<signature>`. There the candidate can ask a question, ask for an adjustment, read the replies and withdraw the application. The signature is an HMAC of the conversation id with the server secret, so a link can't be guessed and no link is stored.
- **"Need help?" in the interview room**, in the lobby, during the interview and at the end. The choices fit the moment, and each says what to try first ("You can type your answer instead: press Type"). A problem reported during the interview, such as "I can't hear the interviewer", records the stage and question. The observers see it straight away in the monitor and can answer it; the hiring manager sees it on the review page next to the answers. A reply from the team appears at the top of the candidate's screen within about 20 seconds.
- **A rating at the end of the interview.** "How was this interview?" on five labelled steps from Very poor to Very good, with an optional comment. It goes to the admins only and is kept apart from the application.
- **The Feedback button** on every staff page: something is broken, an idea or request, the AI got something wrong, or something else. "Something is broken" asks what you were doing and what went wrong. Technical details (the page, browser, screen size, app version and the last errors on the page) are listed before sending and can be left out. Replies appear in Your feedback (`/feedback`), and a dot on the button shows an unread one.
- **Inboxes.** Recruiters have Messages, with the number that need a reply. Admins also have Feedback: staff feedback, interview ratings with their average, and site problems that candidates reported. A conversation can be answered, given an internal note that only the team sees, resolved or reopened. A reply is emailed too when email is set up; the private page always has it.

| | Recruiters | Hiring managers | Admins |
|---|---|---|---|
| Messages from candidates and visitors | Yes | No | Yes |
| Problems reported in an interview | Yes | Yes, in the monitor and on the review page | Yes |
| Adjustment requests | Yes | No | Yes |
| Interview ratings | No | No | Yes |
| Staff feedback | Their own | Their own | All of it |

Limits keep a script from flooding the inboxes: 5 contact messages an hour from one connection, 20 replies an hour from one connection and no more than 10 in a row without an answer, 12 messages an hour from one interview room, and 20 feedback reports an hour from one person. The counters are kept per server instance, like the application form's.

The rules are in `app/services/threads.py` and the endpoints in `app/api/routes/messages.py`.

## Coding tasks (for the Read, Fix and Build stages)

The coding stages give the candidate a real codebase: to read (Read), with bugs to find and fix (Fix), and with a feature to build (Build). Tasks live server-side in `app/tasks/<task>/`:

| File | What it holds | Who sees it |
|---|---|---|
| `manifest.json` | Stack, run commands, competencies with 1–4 anchors, the Read questions with what a strong answer covers, the bugs (their customer-style tickets, exact code edits, the hidden tests each breaks, root causes and Defend questions) and the features (their tickets, reference solutions and mutants) | Server only; the candidate sees just the tickets |
| `repo/` | The clean project, in which every test passes | The candidate, with the bugs injected |
| `tests/visible/` | Tests shipped with the workspace | The candidate |
| `tests/hidden/` | Grading tests | Server only |
| `tests/acceptance/` | Each feature's acceptance tests | Server only |
| `assistant_policy.json` | What the AI assistant may do in each stage | Server only |
| `forge.json` | Bugs made by Bug Forge, in the same shape as the hand-written ones, plus what its last run set aside and why | Server only |
| `validation.json` | The validator's proof: each bug, each ladder of bugs, each feature, tied to the task's fingerprint | Server only |
| `calibration.json` | Solve rates per bug from graded interviews, the difficulty they point to, and the bugs retired | Server only |

There are three tasks, one for each stack. The recruiter picks one when scheduling.

**`py-fastapi-orders`** (Python · FastAPI, tested with pytest) is a small orders service with three bugs of rising difficulty:
1. A discount boundary that a visible test already shows.
2. A rounding mode that no visible test catches, so the candidate must reproduce it themselves.
3. A stale cache after refunds: the symptom shows in one endpoint, but the cause is in another file.

Bug Forge (below) has added 9 more bugs, so the three tickets have 4, 5 and 2 variants, and the validator has proved 12 ladders from them.

It also has three Read questions and one feature, order cancellation, with 5 acceptance tests and 5 mutants. A mutant is a planted mistake in the reference solution, such as cancelling twice refunding twice; the candidate's tests should catch it.

**`node-express-bookings`** (JavaScript · Express 5, tested with Node's own test runner) books meeting rooms: opening hours, room sizes, clashes and cancellations. Its bugs:
1. A meeting that starts as another ends counts as a clash. A visible test shows it.
2. A meeting larger than the room is booked anyway: a capacity check that is async isn't awaited. No visible test catches it.
3. Once anyone has viewed the schedule, owners can't cancel their bookings: the public view changes the stored booking, not a copy.

Its feature is rescheduling a booking (8 acceptance tests, 5 mutants).

**`react-support-inbox`** (JavaScript · React 19, tested with Vitest, jsdom and Testing Library) is an inbox where support agents filter, search and resolve customer tickets. Its bugs:
1. A search with a capital letter finds nothing. A visible test shows it.
2. Resolving a ticket opens another ticket's message: the rows are keyed by their position. No visible test catches it.
3. A resolved ticket comes back when another one is resolved: a callback builds on the list from the first render.

Its feature is resolving several tickets at once (6 acceptance tests, 5 mutants).

Each JavaScript task has three Read questions and only its three hand-written bugs, since Bug Forge works on Python so far. Its packages are locked in `base/package-lock.json`, which is part of its fingerprint. What differs by language (test files, test names, report names and the commands' placeholders) is in `app/workspace/stacks.py`, and the manifest holds the commands.

A bug is used in interviews only after the validator has proved it. The validator checks that:
- the clean project passes every test and starts;
- each bug breaks exactly the hidden tests it declares;
- the visible tests behave as the ticket says;
- each ladder's bugs apply together, and each can be fixed on its own. A ladder is one bug per Fix ticket, at that ticket's difficulty, with no hidden test shared between its bugs. The base ladder is the hand-written one; the validator proves up to 12 ladders in all.

A feature is used only after the validator has proved that:
- the clean project fails at least one acceptance test, so there is something to build;
- its reference solution starts and passes every test, with or without the Fix bugs, so the feature can be built without fixing them;
- each Fix bug still breaks exactly its hidden tests on top of the reference, so the candidate's tests can be run against it;
- each mutant breaks at least one acceptance test. Mutants that don't are reported and left out.

```bash
python scripts/validate_task.py py-fastapi-orders     # writes validation.json, tied to the task's fingerprint
python scripts/validate_task.py --all                 # every task
```

Changing the code, the tests, the manifest or the forged bugs invalidates the proof until the task is validated again.

**Bug Forge** (`scripts/bug_forge.py`, `app/workspace/forge.py`) makes more bugs for a task, so each interview gets its own set and a leaked answer doesn't help the next candidate:
1. **Generate:** every mutation of the project's code (not its tests), from its syntax tree:
   - a flipped boundary (`>=` → `>`), a wrong comparison or operator, a changed constant;
   - a dropped term, call, statement or check;
   - swapped arguments or branches, a swapped rounding mode, a missing `await`, a timezone-naive date.

   With `--propose N`, the AI also proposes bugs. Each is screened before it runs: one to three exact edits to the code, at most three changed lines, no new imports, and nothing that reaches for files, processes or the network.
2. **Keep:** each candidate runs the task's tests in a temporary folder with the local runner. It's kept when:
   - the app starts, 1 to 3 hidden tests fail and at most 2 visible ones;
   - it isn't the same code as a bug the task already has, and doesn't change a line another bug changes;
   - at most 3 bugs sit in one function;
   - the feature can still be built on top of it.

   The narrowest symptoms and the most realistic slips come first.
3. **Ticket:** the AI writes the customer-style ticket from what a customer would see: the failing checks (each with the assert it stops at), the helpers they call and the project's README. It never sees the bug, so it can't give the cause away. A second call writes the hiring team's notes from the bug: the root cause and the Defend questions.
   - A ticket that names a file, a function, a code operator or an error type is sent back.
   - So is one that a second reading finds wrong: a claim the checks don't show, a wrong amount, a hint at the cause (an error message's wording, or a rule about which inputs fail). A root cause the wrong way round sends the notes back.
   - After three rounds the bug is dropped.
4. **Estimate:** a first difficulty. It's one step harder when no visible test shows the bug, one more when the cause is something missing (far from the symptom), and one easier when three or more tests fail.
5. **Prove:** the new bugs go into `forge.json`, and the validator proves the task again, ladders included.

Each interview draws one usable ladder, picked by its room, and keeps it from Read to Fix. Staff practice runs draw at random. Review `forge.json` before committing it: once validated, its bugs go into interviews. A ticket the review finds wrong is written again with `python scripts/bug_forge.py reticket <task> <bug-id>...`: the bug and its checks stay the same, and the task is validated again. Never delete a bug that interviews have used, because reports look bugs up by id. Retire it instead.

**Calibration** (`python scripts/bug_forge.py calibrate <task>`) reads solve rates from graded interviews; staff practice runs don't count.
- Each rate is weighed against what the bug's difficulty expects (80%, 55% and 30% for difficulties 1 to 3, as if from 4 interviews), so a few interviews don't swing it.
- From 5 attempts on, a bug gets the difficulty its rate fits. Interviews then prefer ladders whose bugs still fit their tickets' difficulties.
- A bug that plays two steps away from its difficulty, or that nobody fixed in 10 attempts, is retired: interviews stop drawing it.
- `calibration.json` isn't part of the fingerprint, so it can be refreshed without proving the task again.

**Where the code runs** (`app/workspace/runner.py`, `service.py`):
- **Vercel Sandbox:** microVMs driven from the Python backend through its REST API, so there's no extra service.
  - **Base snapshot:** each task stack gets one, built once. This is the only time a sandbox may reach the network: only PyPI for a Python task, or only the npm registry for a JavaScript one, which installs its lockfile into `node_modules` beside the project (Node 24).
  - **Per interview:** each interview gets a named sandbox made from that snapshot, with no network, 1 vCPU and no secrets. The candidate's repo, with the bugs injected, is uploaded as a single fresh commit.
  - **Running tests:** tests run as commands with time limits, and results are read from a JUnit report.
  - **Timeouts:** a session that hits Vercel Hobby's 45-minute limit resumes from its automatic snapshot with the files intact.
  - **Grading:** hidden tests run only in a separate, fresh sandbox.
  - **Credentials:** on Vercel, each request's OIDC token is used, so no access token has to be stored.
- **Local runner:** folders on your machine with the same interface, for development and tests. It isn't isolated, so production refuses it.

**Trying a task:** hiring managers and recruiters can open **Coding tasks** and press **Try the tickets** or **Try the feature**. They get the same workspace a candidate gets, with their own timer, and the root causes, acceptance tests and mutants stay hidden there too. **Try the tickets** draws a ladder at random. The page lists each Fix ticket's variants: who wrote each one (by hand or Bug Forge), how many proved ladders include it, how often interviews fixed it, and whether it's retired.

**Replay** (`app/workspace/events.py`): reviewers can watch the whole coding stage again.
- **What's recorded:**
  - From the browser: each editor change, file opens, new and deleted files, pastes (their size, not their text), leaving the tab, and each confirmed save.
  - From the server: each test run and submission, with a snapshot of the changed files.
  - Events go in numbered batches every 4 seconds. A retried batch replaces itself, and whatever is left is sent when the page closes.
- **Watching it:** open **Watch the replay** on the interview review page, or after a practice run.
  - Play or scrub through the stage, and see any file exactly as it was at that moment, or its changes since the start.
  - Jump straight to test runs, submissions, pastes, tab switches and the AI assistant's exchanges.
- **Verified:** the server rebuilds every version the candidate saved from the recorded edits and compares it with the hash of the file it saved. Only when all of them match does the replay say it was verified against every save; if some batches were lost, it says how many match.
- **Limits:**
  - Events are accepted only while the stage runs and for 10 minutes after it ends.
  - A practice run's log is deleted when the run is closed or started again.
  - An interview driven only through the API has no editor events, so its replay shows the code saved at each test run.

**Where the code lives:**
- `app/workspace/controller.py` runs the stage, draws its ticket ladder and runs the feature;
- `app/workspace/forge.py` is Bug Forge, and `app/workspace/validation.py` the validator;
- `app/workspace/stacks.py` holds what differs by language;
- `app/workspace/grading.py` grades the final code, and `app/services/scoring.py` turns that into ratings;
- `app/workspace/events.py` keeps the event log and proves each replay;
- `frontend/src/components/workspace/` holds the editor, the recorder, the replay viewer and the observers' live view (`live.js`, `LiveWorkspace.jsx`);
- the candidate's endpoints are under `/api/rooms/{room}/workspace`, and need the workspace token handed out when the stage opens;
- reviewers read the replay from `GET /api/rooms/{room}/replay`;
- observers poll `GET /api/rooms/{room}/live?since=<cursor>` (recruiters and hiring managers). The first call returns the files the candidate started from and every event batch so far. Each later call, with the last response's cursor, returns only the batches and assistant exchanges written since, by their stored write time, plus 10 seconds of overlap for writes still in flight.

### Final grading

When the interview is evaluated, `app/workspace/grading.py` grades the candidate's final code. It runs once, before the judges.
- **What runs:**
  - The stored final code runs in a fresh sandbox, never the candidate's own, with the visible tests, the hidden tests and any tests the candidate wrote.
  - The candidate's own tests also run on the starting code, to see which of them reproduce a bug.
- **What it records:**
  - **Each ticket:** fixed (all of the bug's hidden tests pass), partly fixed (the symptom, not the root cause) or not fixed, and whether it was submitted.
  - **Regressions:** official tests their changes broke. Tests that a bug still in the code explains don't count; the task's validation proof says which tests each bug breaks.
  - **Their own tests:** how many pass, and which reproduce a bug. A test reproduces a bug when it fails with an assertion on the starting code and passes on the final code.
  - **The feature (Build):** accepted (every acceptance test passes), partly built or not built, whether it was accepted during the stage, and their plan.
  - **Test strength:** their own tests run against the reference solution with bugs seeded into it one at a time: the bugs of the tickets they reached and, after Build, the feature's mutants. A test counts only when it passes on the reference, and a seeded bug is caught when one of those tests fails on it. The report lists each seeded bug, caught or missed, and which test caught it.
  - **Lint:** new pyflakes warnings in the Python files they changed or added. Warnings already in the starting code don't count. JavaScript isn't linted yet, so its lint shows as not measured.
- **Reproducible:** the result is stored with a hash of the files it graded, and the same files always give the same result. If the sandbox fails, the evaluation retries up to 3 times, then reports the ratings as not measured instead of guessing.

The ratings follow written rules (`app/services/scoring.py`):

| Competency | 4 | 3 | 2 | 1 |
|---|---|---|---|---|
| Debugging (must-have) | Every bug fixed, and one of their own tests reproduces a bug | At least half the bugs fixed, weighted by difficulty (1–3), or all of them without such a test | Something fixed or partly fixed | Nothing fixed |
| Testing | Their tests catch at least 60% of the seeded bugs, out of at least 3 | One of their own tests reproduces a bug, or catches one of the feature's mutants | Ran the tests, or wrote tests | Neither |
| Building a feature (Build) | Accepted, with a plan, and no new lint warnings | Accepted | Part of it works: some of the checks it needs pass | Not built |

- **Penalty:** each official test their changes broke takes a point off Debugging, never below 1 (off Building when there's no Fix stage).
- **JavaScript tasks:** with no linter yet, a 4 in Building rests on the feature and the plan.
- **Older gradings:** one from before test strength existed stops Testing at 3, as before.
- **Uncertain results:** a rating is marked uncertain, and the scorecard says why, when:
  - the final code doesn't start or its tests time out (then only the fixes verified at submission count);
  - the stage was cut short;
  - the task has changed since the interview.
- **With Defend:** debugging and testing blend these measured ratings with the judges' ratings of the candidate's answers about their work. Judgment with AI, which no test measures, is rated from those answers alone (see **Defend** below).
- **Code reading** is rated by judges: from the Read answers, the Defend answers, or half each when both rated it.

**Where it shows:**
- **Review page:** the **Coding exercise** card lists each ticket's result, the feature with their plan, the seeded bugs their tests caught and missed, and the lint result. The scorecard shows the coding competencies under **Coding task**, with the facts behind each rating and, where Defend rated them too, both parts of the blend and the Defend judges' votes.
- **Next round:** what to validate there includes the Defend questions of the bugs the candidate worked on, unfixed ones first.
- **Practice runs:** after I'm done, staff see the same grading and the ratings an interview would get (`POST /api/practice/{pid}/grade`).

### AI assistant

The coding stage can include an AI assistant (`app/workspace/assistant.py`). It's restricted, like a careful colleague who isn't allowed to do the work for you, and everything it says is part of the interview record.

- **Modes:**
  - **Explain:** explains code, errors, test output and libraries. It never writes code.
  - **Pair:** explains, and can suggest up to 2 small changes to the open file. The candidate sees each change as a diff, then applies or dismisses it. An applied change is an ordinary edit, so it can be undone.
  - **Hypothesis first:** in Pair mode, changes unlock for a ticket only after the candidate writes what they think is wrong and where. Before that, "where's the bug?" gets a guiding question instead of an answer.
  - **Plan first (Build):** the same for the feature: changes unlock once the candidate has saved their plan.
- **Choosing the mode:**
  - The recruiter picks it when scheduling: Pair (the default), Explain or Off.
  - The choice can only make the assistant stricter than the stage and the task allow (`assistant_policy.json`); a task without that file has no assistant.
  - The mode is frozen when the stage opens. Staff choose it for practice runs on **Coding tasks**.
- **Rules kept in code, not just asked of the model:**
  - New code is removed from replies in Explain mode and before the hypothesis. A short name or expression is kept, and so are quotes of the candidate's own file.
  - A suggested change must match the open file in exactly one place and stay small. It also can't remove or weaken a test or an assertion.
  - Replies arrive whole rather than streamed, because each one is checked against these rules first.
- **What it sees:** the ticket (or the feature's ticket and their plan), the file list, the open file and selection, and the last test run. It never sees bug ids, root causes, hidden or acceptance tests, the feature's reference solution or mutants, or the answers.
- **Budget:** each stage has its own: 20 messages for the tickets and 12 for the feature (`assistant_policy.json`), at least 3 seconds apart. A message the model fails to answer isn't counted.
- **What's logged:** each exchange is stored (A1, A2, …) and appears in the replay. The log covers:
  - what the assistant saw;
  - its reply, and any code the rules removed;
  - each suggested change, and whether it was applied (and to which lines), dismissed, or no longer matched the file;
  - every hypothesis, including revisions.
- **Where it shows:**
  - The live monitor and the review page's **Coding exercise** card show plain facts: messages used, answers held back, changes applied, and whether the tests were run after applying one.
  - Judgment with AI is rated from the candidate's answers about these exchanges in Defend, not from the log itself.
- **Endpoints:**
  - Candidate: `GET|POST /api/rooms/{room}/workspace/assistant` (the conversation, or ask), `POST …/assistant/hypothesis` and `POST …/assistant/patch` (apply or dismiss a change).
  - Practice runs: the same under `/api/practice/{pid}/assistant`.
- **Model:** `ASSISTANT_MODEL`, by default `openai/gpt-oss-120b` on Groq.

### Defend: questions about their own work

After the coding stage, the interviewer asks a few questions about what the candidate actually did (`app/agents/probe_planner.py`).

- **The work record:** built in code from the stage's log. Each fact has an id that questions cite:
  - the tickets they reached and how each ended (T1, T2, …);
  - the feature, if they reached Build: its ticket and how its checks went (F1), and their first and last plan (F2, F3);
  - each place they changed, as a diff, with the function it's in (D1, D2, …);
  - their test runs and the tests they added or changed (R1, R2);
  - their hypotheses (H1, …) and their exchanges with the AI assistant, with what they did with each suggested change (A1, …).

  It never holds the hidden tests, or the root cause of a bug they didn't fix.
- **Planning:** one model call (`PROBE_MODEL`) when Defend starts. It ranks 2–4 questions by how much each would reveal, from the time left (unused Fix time rolls over), and adds one judgment scenario. Every question must cite facts from the record. Code then checks each one:
  - no hidden test names, and nothing about the cause of a bug they didn't fix;
  - a real spoken question, not a near-duplicate of another.

  If the model fails or takes longer than 20 seconds, questions built from the record in code fill in, and the plan says so.
- **Asking:** the interviewer asks them in order, with at most one follow-up each, and never says whether an answer is right. A note from an observer can shape the plan or a follow-up.
- **Rating:** three separate judges rate the Defend answers against the work record. The kit's judges rate only the kit's questions, which are the same for every candidate.
  - Debugging, testing and building a feature: 60% the tests (the hidden tests, or the feature's acceptance tests), 40% the Defend answers. If the two are 2 or more points apart, the report asks a person to read the answers and watch the replay.
  - Code reading: from the Defend answers, blended half and half with the Read answers when Read rated it too (three separate Read judges rate those against the code and what each question looks for).
  - Judgment with AI (only when they used the assistant): rated from the Defend answers alone, and only when a Defend question was about it.
- **Where it shows:**
  - Observers see each planned question, the facts it cites and what a strong answer covers.
  - The report has a **Questions about their work** card and shows each blend, for example "Tests 4 · Defend answers 2 → 3.2". Each fact a question cites links to its moment in the replay.
  - Practice runs show the questions an interviewer would ask (`POST /api/practice/{pid}/defend`).

### The report

The review page (`/manager/review/<room>`) shows each claim next to the evidence behind it.

- **Stages:** a strip at the top shows the stages in order, how long each took and what it showed: answers rated, Read questions answered, tickets fixed and test runs, whether the feature was accepted, Defend questions answered, and how the interview ended. Picking a stage scrolls to its evidence.
- **Competencies:** each shows its rating, a confidence badge, what the rating rests on (the kit's judges, tests, tests and Defend answers, or Defend answers alone), and the agree / too high / too low buttons, the coding ratings included.
  - Each quote or claim is a chip. It opens the answer it comes from in the transcript, with the quoted words marked.
  - A coding competency also lists its moments in the replay: tickets fixed, the first test run, their own test failing and then passing, the final run, each exchange with the AI assistant and each change applied from it.
- **Reading the code:** each Read question, the files it's about, what a strong answer covers, links to their answers, and the Read judges. The Read answers aren't listed with the kit's questions, since the kit's judges don't rate them.
- **Fix and Build: how they worked** (`app/workspace/analytics.py`): facts computed in code from the stages' log, with no model. They are never turned into a rating.
  - every test run and submission, with what passed and failed, and when each ticket opened;
  - time per ticket and on the feature, with its test runs and submissions, and when they wrote their plan;
  - how they tested: whether they ran the tests before changing anything, whether a test of their own reproduced a bug (it failed, then passed), and whether their final code was tested;
  - the AI assistant: the mode, messages used, the first question, hypotheses, answers held back, changes suggested, applied, dismissed or out of date, whether the tests were run after each applied change, and how many of the lines they added came from it;
  - pastes, and pauses of 2 minutes or more, with how long the tab was hidden.
- **Defend:** each planned question with what a strong answer covers, the facts it cites, and the answers as asked, follow-ups included.
- **Replay links:** every time on the page opens the replay at that moment (`…/replay?at=<ms>`) and marks it. A changed line opens the diff of the final code at that line (`?file=…&line=…&diff=1`). An assistant exchange opens with that exchange expanded (`?ref=A1`).
- **Setup and adjustments:** the accommodations arranged (who set them, when, and the note), whether they spoke or typed and why, and what the pre-flight check found. These are facts, never a rating.
- **Also on the page:** the recommendation with its reasons, the summary, what to validate in the next round and the claims worth checking, the transcript, questions about the interview, and the hiring decision.

### Integrity

The interview page and the editor note a few things for the hiring team (`app/rooms/integrity.py`). There's no camera and no screen recording. The lobby lists what's noted before the candidate consents. A flag never changes a rating or the recommendation: a person decides.

- **What's noted:**
  - **Leaving the page or the window,** in every stage, with how long. Absences under 3 seconds don't count. A stage with 10 seconds or more away is flagged low, and medium when one absence lasts 30 seconds or they add up to 2 minutes. Each absence names the question that was on screen.
  - **Full screen in the coding exercise:**
    - Out of full screen the code is covered and can't be typed into until they return. The timer keeps running.
    - Time out of it counts from 3 seconds: low, and medium from 15 seconds in all.
    - Where the browser allows it (Keyboard Lock, in Chromium browsers), Esc stays with the editor and holding it leaves full screen.
    - If a browser refuses full screen, or doesn't answer within 4 seconds, the exercise runs in the window and the report says so.
  - **A second screen:** `screen.isExtended` (Chrome and Edge), checked at the start, every minute and when the displays change. It's flagged medium with how long it was connected. Other browsers can't tell, and the report says that.
  - **Pastes into the editor,** told apart by where the text came from: their own files or the starting code, the tickets, the assistant's replies, or outside the workspace. A paste from outside is flagged from 40 characters: low, and medium from 200 characters or 5 lines.
  - **Pastes into typed answers:** only the size and where the text came from (this interview's questions and their own earlier answers, or outside it), never the text copied. Text from outside, from 40 characters, is flagged low, and medium from 200 characters or 5 lines. Typing answers is fine; the flag asks a person to compare that answer with the rest of the interview.
  - **Text faster than typing:** 60 characters or more that appeared with no typing or paste, or 150 characters typed within 10 seconds, is flagged medium. Undo, redo and changes applied from the assistant don't count.
  - **The explanation gap:** work the hidden tests rated 3 or more that the Defend answers rated 2 or more points lower. It's the one high flag and the most telling signal, checked once the evaluation is done.
- **Reviewing:**
  - The review page's Integrity panel lists the flags, with links to their moments in the replay and to the question that was on screen.
  - A reviewer marks each flag "not a concern" or "a concern", with an optional note. Their name, role and the time are kept, and Undo reopens it.
  - While a medium or high flag is open, the report says so next to the recommendation and in the decision panel.
  - A flag that changes after a decision (more time away, say) is open again.
- **Observers** see the flags so far in the live console.
- **API:**
  - `POST /api/rooms/{id}/integrity/events`: the candidate's page, in batches.
  - `GET /api/rooms/{id}/integrity` (recruiters and hiring managers).
  - `POST /api/rooms/{id}/integrity/{flag}` with `{decision: cleared | confirmed | open, note}` (recruiters and hiring managers).
- **Not built yet:** the optional camera check (face detection in the browser) and reading-style answers.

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
   ├── Text-to-speech, sentence by sentence: browser voice on Vercel · macOS `say` locally · Groq Orpheus optional
   └── SMTP (Gmail or any provider)
```

Nothing is kept in server memory between requests, so any serverless instance can serve any request.

## Tech stack

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic, LangGraph, httpx, Supabase client
- **AI:** Groq `openai/gpt-oss-120b` (chat), Groq `whisper-large-v3-turbo` (STT); text-to-speech from the browser's best natural voice (macOS `say` Premium voices when run on a Mac, Groq Orpheus optional); Silero VAD in the browser (`@ricky0123/vad-web` with `onnxruntime-web`) to hear when a spoken answer ends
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
                         decisions, dashboards, admin), interviews (scheduling), kits (interview
                         kits), evaluator (golden set runs, reviewer feedback), fairness, messages
                         (contact form, private pages, room reports, ratings, staff feedback)
  rooms/                 interview rooms: models, room manager, turn-based interview engine, stage
                         engine (Talk → Fix → Defend → Close templates), integrity monitor, REST
  agents/                interviewer, kit designer, evaluator, manager debrief, resume parser,
                         hiring assistant, screening, consent, reporting, pipeline manager
  graph/                 LangGraph pipeline: state, nodes, supervisor, confidence gate
  services/              database, email, scheduler, speech (STT/TTS), resume parsing/ingest, resume screening,
                         job boards, hiring store, interview kits, LLM client, logging, fairness
                         (who passes each stage) and its adverse impact statistics, scoring,
                         evidence, agreement metrics, golden set, threads (messages and feedback)
  evals/golden_set.json  role-played interviews with known levels, for measuring the evaluator
  tasks/                 coding tasks for Read, Fix and Build (Python, Node, React): repo, tests, bugs, features
  workspace/             task bank loader, Bug Forge, bug validator, sandbox runners (Vercel Sandbox, local),
                         the candidate workspace service, the AI assistant, and analytics (how
                         the candidate worked, for the report)
  rubric/  embeddings/  llm/
frontend/src/
  App.jsx                route table + role guards
  layout/AppShell.jsx    sidebar (with message counts), breadcrumb, system status, Feedback button
  lib/                   api client, auth context, tiny history router, error log for problem reports
  components/            design-system UI, interview room, hiring widgets, visuals,
                         workspace/ (the coding workspace: Monaco editor, files, tickets, tests,
                         replay), report/ (the review page's stages, evidence and replay links)
  pages/                 careers (with contact and private message pages), login, recruiter/*, manager/*,
                         admin/*, staff/* (coding tasks, practice, inboxes)
db/schema.sql            base database schema
supabase/migrations/     incremental schema changes
tests/                   pytest suite (runs offline: no Supabase, Groq or email needed)
scripts/create_user.py   create staff accounts
scripts/run_golden_set.py   measure the evaluator against the golden set
scripts/ui_checks.py        check frontend/src against the interface rules
scripts/validate_task.py    prove a coding task's bugs before they're used
scripts/bug_forge.py        make new bugs for a coding task, prove them, and calibrate their difficulty
scripts/push_env_to_vercel.py   copy settings from .env into the Vercel project
vercel.json              Vercel Services config (frontend + backend, /api routing)
```

## Resume screening

Every resume is checked against the job post's own requirements, one by one. The same rules serve applications from the careers site and **Add a candidate** (`app/services/resume_screening.py`).

1. **Requirements.** The Requirements field is split into must-haves and preferred ones. A heading or a word such as "preferred" or "nice to have" marks the preferred ones. Every applicant for a job is checked against the same list until the post changes. Skills an interview measures ("strong communication") and facts only the candidate knows ("willing to relocate") are listed for the recruiter and never scored.
2. **What the AI sees.** The name, contact details, links, date of birth, gender, nationality and past years of study are removed first.
3. **Evidence.** For each requirement the AI gives a level and quotes the resume. It never gives a score. The code keeps a quote only if it is really in the resume. A skill that only appears in a list counts as "only listed", and lines pasted from the job post don't count.
4. **Grade.** Must-haves decide it, and preferred requirements can't make up for a missing one.

   | Grade | Rule | Score |
   |---|---|---|
   | Strong match | Every must-have, at least three quarters of them shown in real work, at least half of the preferred ones, the full years asked for, and a weighted average of 75 or more | 75 to 100 |
   | Match | Every must-have, at least half of them shown in real work | 55 to 74 |
   | Partial match | More than half of the must-haves, or all of them but mostly only listed | 30 to 54 |
   | Not a match | Half of the must-haves or fewer | 0 to 29 |

   Inside the grade, the score is a weighted average: a must-have weighs 3 and a preferred requirement 1; "shown with results" gives 1 point, "shown in their work" 0.85, "only listed" 0.4 (0.6 where the job only asks for familiarity) and "not shown" 0. Fewer years than asked for lowers a requirement's points, and less than half of them counts as missing. More years add nothing, and dates that can't be read change nothing.

**It never rejects anyone.** "Not shown" means the resume doesn't say it, which is something to ask about. Career gaps, how recent a skill is and the names of schools and employers are not scored.

**Where the rules come from.** Vendors publish how their products grade, not their exact weights. The grades follow [Workday HiredScore](https://doc.workday.com/hiredscore/en-us/workday-hiredscore/recruiter-productivity-/reference--candidate-grades.html) (required first, then preferred). Quoted evidence for each criterion follows [Ashby](https://www.ashbyhq.com/blog/product/ai-assisted-application-review). Leaving out names and never rejecting automatically follow [Greenhouse](https://support.greenhouse.io/hc/en-us/articles/41131616864283-Talent-Matching-Data-Processing-FAQ). The weights and score ranges are this project's own and have not been checked against hiring outcomes.

**One model for everyone.** Screening always uses the main model and waits when it is busy. The smaller backup model used elsewhere missed evidence that was there, so applying in a busy minute would have lowered a score. If the main model stays busy, the application shows that screening couldn't run, and a recruiter can press **Re-run**.

**Known limits.** The AI can rate the same line "shown in their work" once and "shown with results" the next time, which moves the score by a few points. Text hidden in a PDF is read like any other text. Applications screened before this change keep their old result until a recruiter presses **Re-run**.

## Interface rules

The interface follows a small set of rules. The sizes and colours are defined in `frontend/src/index.css`, and `scripts/ui_checks.py` checks every file in `frontend/src` against them (the test suite runs it).

- **Numbers.** A number on screen is always a quantity. Nothing is numbered for decoration; where the order matters, the position is written out ("Step 2", "Q3"). A count beside a label sits in a filled pill (`.count`), a score shows its scale ("3.2 / 4"), and large figures use `.stat`.
- **Type.** Twelve sizes, from `text-micro` (11px) to `text-display-xl` (88px), and no others. Nothing people read is smaller than 11px. Inter is for everything people read and for every number, Nohemi for headings, and JetBrains Mono for machine text (code, file names, ids, clocks) and for the one capital-letter label, `.eyebrow`.
- **Colour.** Text colours are chosen to pass WCAG 2.2 contrast (4.5:1, or 3:1 for large text). On light surfaces the lightest grey used for text is `slate-500`; on dark surfaces text is cream at full strength, 80% or 60%. Accent text on a light surface is `brand-700` or `signal-700`, and white text never sits on the bright accent. Text is never dimmed with opacity.
- **Long pages.** A page with several sections has a section bar under the app bar. Lists show a few rows and a "Show all N" control, supporting evidence opens on request, and a side column that sticks starts below the app bar.

```bash
python scripts/ui_checks.py     # 12 checks; a failure prints the file, the line and the text
```

## Running locally

**Requirements:** Python 3.11+, Node 24 (the JavaScript coding tasks run on it, as in the sandbox; the frontend alone needs 20+), a Supabase project, a Groq API key. Server-side text-to-speech uses macOS `say`; on other systems the browser voice is used.

```bash
# 1. Backend
pip install -r requirements.txt
cp .env.example .env            # fill in Supabase, Groq and (optionally) SMTP
python -m uvicorn app.main:app --port 8000

# 2. Frontend (new terminal)
cd frontend
npm install
npm run dev                     # http://localhost:5173 (proxies /api to :8000)

# 3. Tests (from the project root)
python -m pytest tests          # offline: no Supabase, Groq or email needed
```

**The speech detector's files** (its model, its audio worklet and the onnxruntime WebAssembly, about 16 MB) aren't committed. The Vite dev server serves them from `node_modules` at `/vad/`, and `npm run build` writes them into `dist/vad/` (`frontend/vite.config.js`).

The first time a JavaScript task runs on your machine, `npm ci` installs its locked packages into `data/workspaces/_bases/`, which needs the network once. Until then, the tests that need those packages are skipped.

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
| `LLM_FALLBACK_MODEL` | Second Groq model used when the main one fails on every key (default `openai/gpt-oss-20b`; empty turns it off) |
| `AI_GATEWAY_API_KEY`, `AI_GATEWAY_MODEL` | Optional last route through Vercel AI Gateway; empty by default |
| `SMTP_SERVER`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` | Outgoing email; without them emails are logged as "not sent" |
| `ROOM_BASE_URL`, `PUBLIC_SITE_URL` | Public address used in interview links and job-board posts |
| `TTS_PROVIDER`, `TTS_VOICE`, `TTS_RATE` | Interviewer voice: `browser` on Vercel (the browser speaks), `system` (macOS `say`) locally, or `groq`, `google` or `openai` with their keys. A server voice is spoken sentence by sentence, and the browser voice takes over wherever it fails |
| `AUTH_SECRET`, `IS_PRODUCTION`, `DEV_SEED_PASSWORD` | Token signing secret; production mode; demo-account password |
| `ASSESSOR_MODEL`, `JUDGE_MODELS`, `SUMMARY_MODEL` | Turn assessor model; the three judges (comma-separated, ideally from different model families); the report summary model |
| `ASSISTANT_MODEL` | The coding stage's AI assistant |
| `PROBE_MODEL` | Plans the Defend stage's questions about the candidate's work |
| `WORKSPACE_RUNNER`, `VERCEL_SANDBOX_TOKEN`, `VERCEL_PROJECT_ID`, `VERCEL_TEAM_ID` | Where candidates' code runs. On Vercel nothing needs setting (the function's OIDC token is used); elsewhere an access token and project id |
| `CORS_ORIGINS` | Allowed frontend origins |

## License & copyright

All rights reserved. Built by **VishnuSuryaTejaa**.

The Nohemi display font is included under its commercial-use licence (`frontend/public/fonts/Nohemi-License.txt`).
