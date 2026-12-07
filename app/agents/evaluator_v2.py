"""Evaluation v2: verified evidence, independent judges, and scores computed in code.

For a finished interview:
  1. answers     every candidate answer with its question, labelled A<turn> (from the session)
  2. judges      independent 1–4 ratings per competency on different models, in parallel, each
                 citing quotes that are checked against the transcript (app/agents/judges.py)
  3. coding      with a coding stage, the ratings its final hidden grading measured
                 (app/workspace/grading.py, graded before this runs; see scoring.coding_part)
  3b. defend     with a Defend stage, task judges rate the coding task's competencies from the answers
                 about the candidate's own work, checked against the record of that work; the kit judges
                 rate only the Talk answers (the questions every candidate gets). Measured competencies
                 blend tests and Defend 60/40; the others come from Defend alone
  3c. read       with a Read stage, read judges rate Code reading from the answers about code the
                 candidate read without AI, checked against that code and what a good answer covers
                 (blended 50/50 with Defend when Defend asked about it too)
  4. scoring     median, confidence, weighted overall, must-have gates and the recommendation,
                 all in plain code (app/services/scoring.py)
  5. next round  competencies a person should probe further, with questions from the kit (or,
                 for the coding task, from the bugs' probes)
  6. summary     a plain-language explanation of the computed result, which can't change it

The result fills the existing scorecards columns (older readers keep working); everything new
lives in ``scorecard["v2"]``, including which judges ran and a fingerprint of the inputs.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
from typing import Any

from app.agents import judges
from app.config import settings
from app.services import evidence, scoring

logger = logging.getLogger("talentops.evaluator_v2")

VERSION = "v2"
STRENGTH_WORD = {1: "thin", 2: "solid", 3: "strong"}
FLAG_WORD = {"no_experience": "says they lack this experience", "team_only": "described the team's work, not their own",
             "hypothetical": "hypothetical rather than real experience", "off_topic": "off topic"}


def competencies_from(rubric: dict[str, Any]) -> list[dict[str, Any]]:
    """The competencies to rate, each with a complete 1–4 scale (generic for older rubrics)."""
    out = []
    for c in rubric.get("competencies") or []:
        cid = c.get("competency_id") or c.get("id")
        if not cid:
            continue
        anchors = c.get("anchors") or {}
        if not all(anchors.get(level) for level in ("1", "2", "3", "4")):
            anchors = dict(scoring.GENERIC_ANCHORS)
        out.append({"id": cid, "name": c.get("name") or str(cid).replace("_", " ").capitalize(),
                    "description": c.get("description") or "", "weight": float(c.get("weight") or 0),
                    "must_have": bool(c.get("must_have")), "anchors": anchors})
    return out


def answers_from(session: dict[str, Any] | None, turns: list[dict[str, Any]] | None,
                 kit: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every candidate answer with the question it answered. Session answers keep their turn
    numbers (A<turn> matches the turn assessor's evidence ids); older transcripts are paired up."""
    names = {c.get("id"): c.get("name") for c in (kit or {}).get("competencies") or []}
    plan = {p.get("qid"): p for p in (session or {}).get("plan") or []}
    probes = {p.get("id"): p for p in ((session or {}).get("defend") or {}).get("probes") or []}
    task_names = _task_names(session) if probes else {}
    history = (session or {}).get("history") or []
    out: list[dict[str, Any]] = []
    if history:
        for turn, h in enumerate(history, start=1):
            answer = (h.get("answer") or "").strip()
            if not answer or h.get("stage") == "close":    # the candidate's own questions at the end aren't scored
                continue
            if h.get("stage") == "defend":                 # about their own coding work: rated by the task judges
                probe = probes.get(h.get("probe")) or {}
                out.append({"turn": turn, "question": h.get("question") or "", "answer": answer, "stage": "defend",
                            "kind": "follow_up" if h.get("kind") == "follow_up" else "question", "probe": h.get("probe"),
                            "competencies": [task_names.get(c, c) for c in probe.get("competencies") or []]})
                continue
            if h.get("stage") == "read":                   # about code they read without AI: rated by the read judges
                names_ = task_names or _task_names(session)
                out.append({"turn": turn, "question": h.get("question") or "", "answer": answer, "stage": "read",
                            "kind": "follow_up" if h.get("kind") == "follow_up" else "question",
                            "read_q": h.get("read_q"),
                            "competencies": [names_.get(c, c) for c in READ_COMPETENCIES]})
                continue
            asked = plan.get(h.get("qid")) or {}
            out.append({"turn": turn, "question": h.get("question") or "", "answer": answer,
                        "kind": h.get("kind") or "question", "qid": h.get("qid"), "kit_q": h.get("kit_q"),
                        "stage": h.get("stage") or "talk",
                        "competencies": [names.get(c, c) for c in asked.get("competency_ids") or []]})
        return out
    question, n = "", 0
    for t in turns or []:
        speaker, text = str(t.get("speaker") or "").lower(), (t.get("text") or "").strip()
        if speaker == "interviewer":
            question = text
        elif speaker == "candidate" and text:
            n += 1
            out.append({"turn": n, "question": question, "answer": text, "kind": "question", "competencies": []})
    return out


READ_COMPETENCIES = ("code_reading",)     # what the Read stage's answers are rated on


def _task_id(session: dict[str, Any] | None) -> str | None:
    return ((session or {}).get("fix") or {}).get("task_id") or ((session or {}).get("read") or {}).get("task_id")


def _task_names(session: dict[str, Any] | None) -> dict[str, str]:
    from app.workspace import tasks
    try:
        return {c["id"]: c.get("name") or c["id"] for c in tasks.manifest(_task_id(session))["competencies"]}
    except Exception:
        return {}


def work_stages(session: dict[str, Any] | None) -> list[str]:
    """The coding stages the candidate reached (a stage skipped because it couldn't run doesn't count).
    Empty when the session doesn't record its stages: the grading's own list is used then."""
    return [s["type"] for s in ((session or {}).get("stages") or {}).get("stages") or []
            if s["type"] in ("fix", "build") and s.get("started_at") and s.get("end_reason") != "not_available"]


def read_inputs(session: dict[str, Any] | None, answers: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    """For an interview with a Read stage: the task competencies its answers are rated on (code reading), and
    what the read judges check them against: each question asked, the points a good answer covers, and the
    code the candidate read. Empty without Read answers."""
    from app.workspace import tasks
    r = (session or {}).get("read") or {}
    asked = {a.get("read_q") for a in answers if a.get("stage") == "read"}
    if not r.get("task_id") or not asked:
        return [], ""
    try:
        m = tasks.manifest(r["task_id"])
        questions = [q for q in tasks.read_questions(r["task_id"]) if q["id"] in asked]
        code = tasks.workspace_files(r["task_id"], r.get("bugs") or [], require_validated=False)
    except Exception:                                    # a task that's gone from the bank
        return [], ""
    comps = competencies_from({"competencies": [c for c in m["competencies"] if c["id"] in READ_COMPETENCIES]})
    parts = [f"QUESTION {q['id']}: {q['text']}\nA good answer covers:\n" + "\n".join(f"- {x}" for x in q.get("looks_for") or [])
             for q in questions]
    for path in sorted({f for q in questions for f in q.get("files") or []}):
        if path in code:
            parts.append(f"FILE {path}\n```\n{code[path]}\n```")
    return comps, "\n\n".join(parts)


def defend_inputs(session: dict[str, Any] | None, answers: list[dict[str, Any]]
                  ) -> tuple[list[dict[str, Any]], str, set[str], str]:
    """For an interview with a Defend stage: the task competencies its answers are rated on (judgment with AI
    only when the assistant was used), the work record as the judges read it, the competencies the answered
    questions were about, and the assistant's mode in words. Empty without Defend answers."""
    from app.agents import probe_planner
    d = (session or {}).get("defend") or {}
    record = d.get("record")
    defend_answers = [a for a in answers if a.get("stage") == "defend"]
    if not record or not defend_answers:
        return [], "", set(), ""
    comps = competencies_from({"competencies": probe_planner.competencies_for(record)})
    ids = {c["id"] for c in comps}
    answered = {a.get("probe") for a in defend_answers}
    asked = {c for p in d.get("probes") or [] if p.get("id") in answered for c in p.get("competencies") or [] if c in ids}
    causes = [f"- Ticket {tk['n']}: {tk.get('cause')}" for tk in record.get("tickets") or [] if tk.get("fixed") and tk.get("cause")]
    text = probe_planner.facts_block(record) + (("\n\nWHAT CAUSED THE TICKETS THEY FIXED\n" + "\n".join(causes)) if causes else "")
    mode = (record.get("assistant") or {}).get("mode") or "off"
    assistant = {"off": "", "explain": ", with an AI assistant that could explain but not write code"}.get(
        mode, ", with an AI assistant that could suggest changes for them to review")
    return comps, text, asked, assistant


def next_round(results: dict[str, Any], competencies: list[dict[str, Any]], kit: dict[str, Any] | None,
               asked_qids: set[str], probes: list[str] | None = None) -> list[dict[str, Any]]:
    """Competencies a person should probe in the next round, with questions from the kit (the coding
    task's competencies get the probes of the bugs the candidate worked on)."""
    questions = (kit or {}).get("questions") or []
    out = []
    for c in sorted(competencies, key=lambda c: (not c.get("must_have"), competencies.index(c))):
        r = results[c["id"]]
        measured = str(r.get("basis") or "").startswith("tests")
        if r["rating"] is None:
            why = f"Not measured: {r.get('caveat') or 'not graded'}." if measured else "No verifiable evidence in this interview."
        elif r["confidence"] == "low":
            unsure = scoring.why_unsure(r)
            why = (f"Measured at {r['rating']:g}/4, but {unsure}." if measured else
                   f"{unsure[0].upper()}{unsure[1:]}.")
        elif c.get("must_have") and r["rating"] < scoring.MUST_HAVE_BAR:
            why = f"Below the bar at {r['rating']:g}/4; worth confirming in person."
        else:
            continue
        if c.get("source") == "coding":
            asks = list(probes or [])[:2]
        else:
            covering = [q for q in questions if c["id"] in (q.get("competency_ids") or [])]
            unasked = [q["text"] for q in covering if q.get("id") not in asked_qids]
            hints = [h for q in covering for h in q.get("follow_up_hints") or []]
            asks = (unasked[:1] + hints)[:2]
        out.append({"competency_id": c["id"], "name": c["name"], "must_have": bool(c.get("must_have")),
                    "source": c.get("source", "kit"), "why": why, "questions": asks})
    return out[:6]


def coding_inputs(session: dict[str, Any] | None) -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[str]]:
    """For an interview whose coding stage ended: its grading (None if it hasn't been graded), the
    task's competencies, and the probes of the bugs worked on (unfixed ones first)."""
    from app.workspace import tasks
    fix = (session or {}).get("fix")
    if not fix or not fix.get("closed"):
        return None, [], []
    grading = fix.get("grading")
    try:
        competencies = tasks.manifest(fix["task_id"])["competencies"]
    except Exception:                                    # a task that's gone from the bank
        return grading, [], []
    probes: list[str] = []
    feature = (grading or {}).get("feature")
    if feature and feature.get("state") != "accepted":     # an unfinished feature first
        probes += _feature_probes(fix["task_id"], feature["id"])
    for t in sorted((grading or {}).get("tickets") or [], key=lambda t: (t["state"] == "fixed", t["n"])):
        if t.get("status") != "not_reached":
            try:
                probes += tasks.bug(fix["task_id"], t["bug"]).get("probes") or []
            except Exception:
                pass
    if feature and feature.get("state") == "accepted":
        probes += _feature_probes(fix["task_id"], feature["id"])
    return grading, competencies, probes


def _feature_probes(task_id: str, feature_id: str) -> list[str]:
    from app.workspace import tasks
    try:
        return list(tasks.feature(task_id, feature_id).get("probes") or [])
    except Exception:
        return []


def _fallback_summary(overall: dict[str, Any], decision: dict[str, Any], rated: int, total: int) -> str:
    if overall.get("rating") is None:
        return "No competency had verifiable evidence in this interview, so there is no rating. " + decision["reasons"][0]
    return (f"The candidate is rated {overall['rating']:g}/4 overall across {rated} of {total} competencies with evidence. "
            f"Recommendation: {decision['recommendation']}. {decision['reasons'][0]}")


def _answer_notes(answers: list[dict[str, Any]], assessments: list[dict[str, Any]],
                  names: dict[str, str]) -> list[dict[str, Any]]:
    """Per answer: what it showed (from the turn assessor), for the review page and the debrief."""
    by_turn = {a.get("turn"): a for a in assessments or []}
    rows = []
    for a in answers:
        tags = by_turn.get(a["turn"]) or {}
        ev = [{**e, "name": names.get(e.get("competency_id"), e.get("competency_id"))} for e in tags.get("evidence") or []]
        parts = [f"{e['name']} ({STRENGTH_WORD.get(int(e.get('strength') or 1), 'thin')})" for e in ev]
        notes = ("Evidence: " + ", ".join(parts) + ".") if parts else ("No clear evidence in this answer." if tags else "")
        flags = [FLAG_WORD[f] for f in tags.get("flags") or [] if f in FLAG_WORD]
        if flags:
            notes += (" " if notes else "") + "Note: " + "; ".join(flags) + "."
        rows.append({"question_number": a["turn"], "question": a["question"], "candidate_answer": a["answer"],
                     "kind": a.get("kind"), "kit_q": a.get("kit_q"), "evaluator_notes": notes, "evidence": ev,
                     "claims": tags.get("claims") or [], "flags": tags.get("flags") or [],
                     "stage": a.get("stage") or "talk", "probe": a.get("probe"), "read_q": a.get("read_q")})
    return rows


def _fingerprint(answers: list[dict[str, Any]], competencies: list[dict[str, Any]],
                 grading: dict[str, Any] | None = None) -> str:
    coding = {k: (grading or {}).get(k) for k in ("version", "status", "files_hash")} if grading else None
    blob = json.dumps({"answers": [[a["turn"], a["answer"]] for a in answers], "competencies": competencies,
                       "coding": coding}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# The evaluation runs after the interview, with nobody waiting on a reply, and sends up to six judges
# and the summary writer at once: a rate-limited call may wait this long for Groq's per-minute limit to
# reset (a live interview turn waits only a few seconds).
RATE_LIMIT_PATIENCE_SEC = 20.0


async def evaluate(*, role_title: str, rubric: dict[str, Any], session: dict[str, Any] | None,
                   turns: list[dict[str, Any]] | None, kit: dict[str, Any] | None,
                   summarize: bool = True) -> dict[str, Any]:
    """Score one interview. Raises when nothing can be scored (no answers and no coding stage, or
    every judge failed).

    The judges rate the kit's competencies from the conversation; a coding stage's competencies come
    measured from its final grading (already stored with the session by the time this runs).
    `summarize=False` skips the summary writer (the golden-set runner only needs the ratings).
    """
    from app.services import llm_clients

    token = llm_clients.RATE_LIMIT_PATIENCE.set(max(llm_clients.RATE_LIMIT_PATIENCE.get(), RATE_LIMIT_PATIENCE_SEC))
    try:
        return await _evaluate(role_title=role_title, rubric=rubric, session=session, turns=turns, kit=kit,
                               summarize=summarize)
    finally:
        llm_clients.RATE_LIMIT_PATIENCE.reset(token)


async def _evaluate(*, role_title: str, rubric: dict[str, Any], session: dict[str, Any] | None,
                    turns: list[dict[str, Any]] | None, kit: dict[str, Any] | None, summarize: bool) -> dict[str, Any]:
    from app.services.llm_clients import GROQ_MODEL

    kit_competencies = competencies_from(rubric)
    if not kit_competencies:                # very old interviews: the default rubric, with generic anchors
        from app.rooms.room_manager import DEFAULT_COMPETENCIES
        kit_competencies = competencies_from({"competencies": DEFAULT_COMPETENCIES})
    grading, task_competencies, probes = coding_inputs(session)
    answers = answers_from(session, turns, kit)
    talk = [a for a in answers if a.get("stage") not in ("defend", "read")]   # the kit's questions, the same for everyone
    read_comps, read_record = read_inputs(session, answers)
    read_answers = [a for a in answers if a.get("stage") == "read"] if read_comps else []
    if read_comps and not task_competencies:             # Read ran, but no coding stage was graded
        try:
            from app.workspace import tasks
            task_competencies = tasks.manifest(_task_id(session))["competencies"]
        except Exception:
            task_competencies = []
    defend_comps, record_text, asked, assistant = defend_inputs(session, answers) if task_competencies else ([], "", set(), "")
    defend_answers = [a for a in answers if a.get("stage") == "defend"] if defend_comps else []
    models = [m.strip() for m in (settings.JUDGE_MODELS or "").split(",") if m.strip()] or [GROQ_MODEL]
    if not talk and not task_competencies:
        raise ValueError("There are no candidate answers to evaluate.")

    async def no_runs() -> list[dict[str, Any]]:
        return []

    # The kit judges rate the Talk answers; in parallel, the task judges the Defend answers and the read
    # judges the Read answers.
    kit_jobs = asyncio.gather(*(judges.run_judge(m, role_title=role_title, competencies=kit_competencies, answers=talk)
                                for m in models)) if talk else no_runs()
    task_jobs = asyncio.gather(*(judges.run_task_judge(m, role_title=role_title, competencies=defend_comps,
                                                       answers=defend_answers, record=record_text, assistant=assistant)
                                 for m in models)) if defend_answers else no_runs()
    read_jobs = asyncio.gather(*(judges.run_read_judge(m, role_title=role_title, competencies=read_comps,
                                                       answers=read_answers, record=read_record)
                                 for m in models)) if read_answers else no_runs()
    runs, task_runs, read_runs = (list(r) for r in await asyncio.gather(kit_jobs, task_jobs, read_jobs))
    if talk and not any(r["status"] == "ok" for r in runs):
        raise RuntimeError("Every judge failed: " + "; ".join(r.get("error") or "unknown error" for r in runs))
    defended = (scoring.combine([c["id"] for c in defend_comps], task_runs)
                if any(r["status"] == "ok" for r in task_runs) else None)
    read_rated = (scoring.combine([c["id"] for c in read_comps], read_runs)
                  if any(r["status"] == "ok" for r in read_runs) else None)
    coding_rows, coding_results = (scoring.coding_part(grading, task_competencies, defended, asked, read=read_rated,
                                                       work_stages=work_stages(session) or None)
                                   if task_competencies else ([], {}))
    competencies = scoring.with_coding(kit_competencies, coding_rows)
    if not talk and not coding_rows:
        raise ValueError("There are no candidate answers to evaluate.")

    results = scoring.combine([c["id"] for c in kit_competencies], runs)
    results.update(coding_results)
    overall = scoring.overall(results, competencies)
    decision = scoring.recommend(results, competencies, overall)
    review = scoring.needs_human_review(results, competencies, decision["recommendation"], runs)
    review += scoring.coding_review(grading) if coding_rows else []
    review += scoring.defend_review(results, competencies)
    if defend_answers and defended is None:
        review.append("The answers about the coding work couldn't be rated: every judge failed. Read them before deciding.")
    if read_answers and read_rated is None:
        review.append("The answers about the code they read couldn't be rated: every judge failed. Read them before deciding.")
    follow_ups = next_round(results, competencies, kit, {a["qid"] for a in answers if a.get("qid")}, probes)
    rated = sum(1 for r in results.values() if r["rating"] is not None)

    written: dict[str, Any] = {"summary": "", "strengths": [], "concerns": []}
    if summarize:
        try:
            written = await judges.write_summary(settings.SUMMARY_MODEL or GROQ_MODEL, role_title=role_title,
                                                 competencies=competencies, results=results, overall=overall, decision=decision)
        except Exception as exc:
            logger.warning("Summary writer failed: %s", exc)
            written = {"summary": "", "strengths": [], "concerns": [], "error": str(exc)[:200]}
    summary_text = written.get("summary") or _fallback_summary(overall, decision, rated, len(competencies))

    names = {c["id"]: c["name"] for c in competencies}
    assessments = (session or {}).get("assessments") or []
    now = dt.datetime.now(dt.timezone.utc).isoformat()

    detailed = []
    for c in competencies:
        r = results[c["id"]]
        rating = r["rating"]
        detailed.append({
            "competency_id": c["id"], "name": c["name"], "must_have": c["must_have"], "weight": c["weight"],
            "source": c.get("source", "kit"), "basis": r.get("basis", "judges"), "facts": r.get("facts") or [],
            "caveat": r.get("caveat"), "parts": r.get("parts"), "defend_rationale": r.get("defend_rationale"),
            "rating": rating, "confidence": r["confidence"], "spread": r["spread"], "votes": r["votes"],
            "level_description": c["anchors"].get(str(int(round(rating)))) if rating is not None else None,
            "rationale": r["rationale"], "evidence": r["evidence"],
            # Fields older readers (debrief, legacy pages) understand.
            "score": round((rating - 1) / 3, 2) if rating is not None else None,
            "technical_accuracy": scoring.to_percent(rating),
            "quotes": [e["quote"] for e in r["evidence"]], "hits_count": len(r["evidence"]),
            "strengths": [r["rationale"]] if rating is not None and rating >= 3 and r["rationale"] else [],
            "areas_for_improvement": ([r["rationale"]] if rating is not None and rating < 3 and r["rationale"]
                                      else ["No verifiable evidence in this interview."] if rating is None else []),
        })

    claims = [{**c, "turn": a.get("turn")} for a in assessments for c in a.get("claims") or []]
    return {
        "scorecard": {
            "competencies": [{"competency_id": d["competency_id"], "rating": d["rating"], "confidence": d["confidence"],
                              "source": d["source"]} for d in detailed],
            "overall_fit": round((overall["rating"] - 1) / 3, 2) if overall["rating"] is not None else 0.0,
            "needs_human_review": bool(review),
            "transcript_turns_count": len(answers),
            "v2": {
                "version": VERSION, "evaluated_at": now, "overall_rating": overall["rating"],
                "evidenced_weight": overall["evidenced_weight"], "review_reasons": review,
                "next_round": follow_ups, "claims": claims[:12], "coverage": coverage_snapshot(session, kit),
                "judges": [{k: r.get(k) for k in ("judge", "model", "status", "latency_ms", "dropped", "error")} for r in runs],
                "summary_model": settings.SUMMARY_MODEL or GROQ_MODEL, "summary_error": written.get("error"),
                "kit": {k: (kit or {}).get(k) for k in ("version", "hash", "origin")} if kit else None,
                "inputs_fingerprint": _fingerprint(answers, competencies, grading),
                "coding": coding_report(grading) if coding_rows else None,
                "defend": defend_report(session, defend_answers, task_runs) if defend_answers else None,
                "read": read_report(session, read_answers, read_runs) if read_answers else None,
                "rules": {"strong_hire_avg": scoring.STRONG_HIRE_AVG, "hire_avg": scoring.HIRE_AVG,
                          "reject_avg": scoring.REJECT_AVG, "must_have_bar": scoring.MUST_HAVE_BAR,
                          **({"coding_share": scoring.CODING_SHARE} if coding_rows else {}),
                          **({"measured_share": scoring.MEASURED_SHARE, "explanation_gap": scoring.EXPLANATION_GAP}
                             if defended else {}),
                          **({"read_share": scoring.READ_SHARE} if read_rated and defended else {}),
                          **({"strong_tests": scoring.STRONG_TESTS, "min_seeded": scoring.MIN_SEEDED}
                             if (grading or {}).get("test_strength") else {})},
            },
        },
        "behavioral_metrics": {},           # delivery-style metrics (confidence, engagement) are no longer scored
        "detailed_competencies": detailed,
        "full_transcript_evaluations": _answer_notes(answers, assessments, names),
        "final_recommendation": {
            "overall_rating": overall["rating"], "overall_suitability_score": overall["percent"],
            "hiring_recommendation": decision["recommendation"], "reasons": decision["reasons"],
            "executive_summary": summary_text, "strengths": written.get("strengths") or [],
            "concerns": written.get("concerns") or [], "evaluated_at": now, "evaluator_version": VERSION,
        },
    }


def defend_report(session: dict[str, Any] | None, answers: list[dict[str, Any]], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """What Defend asked and how it was rated, for the report (the work record stays with the session)."""
    from app.agents import probe_planner
    d = (session or {}).get("defend") or {}
    answered: dict[str, list[int]] = {}
    for a in answers:
        answered.setdefault(a.get("probe"), []).append(a["turn"])
    return {"by": d.get("by"), "model": d.get("model"), "error": d.get("error"),
            "competency_names": probe_planner.competency_names(d.get("record") or {}),
            "probes": [{**p, "turns": answered.get(p.get("id"), [])}
                       for p in probe_planner.with_cites(d.get("probes") or [], d.get("record") or {})],
            "judges": [{k: r.get(k) for k in ("judge", "model", "status", "latency_ms", "dropped", "error")} for r in runs]}


def read_report(session: dict[str, Any] | None, answers: list[dict[str, Any]], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """What the Read stage asked and how it was rated, for the report."""
    from app.workspace import tasks
    r = (session or {}).get("read") or {}
    answered: dict[str, list[int]] = {}
    for a in answers:
        answered.setdefault(a.get("read_q"), []).append(a["turn"])
    try:
        known = {q["id"]: q for q in tasks.read_questions(r["task_id"])}
    except Exception:
        known = {}
    return {"task_id": r.get("task_id"),
            "questions": [{"id": qid, "text": (known.get(qid) or {}).get("text"),
                           "looks_for": (known.get(qid) or {}).get("looks_for") or [],
                           "files": (known.get(qid) or {}).get("files") or [], "turns": answered.get(qid, [])}
                          for qid in r.get("questions") or [] if qid in answered],
            "judges": [{k: x.get(k) for k in ("judge", "model", "status", "latency_ms", "dropped", "error")} for x in runs]}


def coding_report(grading: dict[str, Any] | None) -> dict[str, Any]:
    """The final grading as the report shows it (everything but the raw test output)."""
    if not grading:
        return {"status": "not_graded", "reason": "the coding task hasn't been graded"}
    return {k: v for k, v in grading.items() if k != "output"}


def coverage_snapshot(session: dict[str, Any] | None, kit: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Evidence coverage at the end of the interview (from the turn assessor), for the report."""
    return evidence.coverage((session or {}).get("assessments") or [], (kit or {}).get("competencies") or [])
