"""The golden set: role-played interviews with reference ratings, used to measure the evaluator.

A run evaluates every golden session (app/evals/golden_set.json) with the same pipeline real
interviews use (app/agents/evaluator_v2.py, without the summary writer) and compares the AI's
ratings with the reference ratings:
  * the median of people's ratings, once someone has rated the session on the admin page;
  * otherwise the level the session was written to show ("designed", provisional).
Optional extras:
  consistency  some sessions are evaluated again, to see how much ratings move between runs
  noise        some sessions are rewritten the way speech-to-text garbles fast or non-native
               speech (fillers, no punctuation, homophones); a fair evaluator rates them the same
A run is a document (collection ``evaluator_runs``) that is advanced one evaluation per request,
so it fits serverless time limits and can show progress.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import random
import re
import statistics
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.services import agreement, doc_store, interview_kits, scoring

SET_FILE = Path(__file__).resolve().parent.parent / "evals" / "golden_set.json"
LABELS = "golden_labels"
RUNS = "evaluator_runs"
CONSISTENCY_SESSIONS = ("A2", "B2")
CONSISTENCY_REPEATS = 2
NOISE_SESSIONS = ("A1", "A2", "B1")
PATIENCE_SEC = 45.0          # a golden run may wait this long for a Groq rate limit to reset


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


# ── the set ──────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)
def load_set() -> dict[str, Any]:
    return json.loads(SET_FILE.read_text(encoding="utf-8"))


def sessions() -> list[dict[str, Any]]:
    return load_set()["sessions"]


def session(session_id: str) -> dict[str, Any]:
    for s in sessions():
        if s["id"] == session_id:
            return s
    raise KeyError(session_id)


@lru_cache(maxsize=None)
def _kit_json(key: str) -> str:
    spec = load_set()["kits"][key]
    if spec.get("general_kit_role"):
        kit = interview_kits.general_copy(spec["general_kit_role"])
    else:
        content, _ = interview_kits.normalize(spec)
        kit = {"job_id": None, "version": 0, "hash": interview_kits.content_hash(content), "origin": "golden", **content}
    return json.dumps(kit)


def kit(key: str) -> dict[str, Any]:
    return json.loads(_kit_json(key))


def role_title(key: str) -> str:
    spec = load_set()["kits"][key]
    return spec.get("role_title") or spec.get("general_kit_role") or key


# ── speech-to-text style noise ───────────────────────────────────────────────

_SOUND_ALIKES = {"their": "there", "there": "their", "than": "then", "it's": "its", "its": "it's",
                 "were": "where", "your": "you're", "whether": "weather", "know": "no"}
_FILLERS = ("um", "uh", "you know", "like", "so")


def noisy(text: str, seed: str) -> str:
    """The same words the way speech-to-text often returns fast or non-native speech: lower case, no
    punctuation, fillers, a dropped article, a repeated word, sound-alike swaps. Deterministic."""
    rng = random.Random(seed)
    words = re.sub(r"[^\w\s'’%-]", " ", text.lower()).split()
    out: list[str] = []
    for i, w in enumerate(words):
        if w in ("a", "an", "the") and rng.random() < 0.3:
            continue
        if i and i % 11 == 0:
            out.append(rng.choice(_FILLERS))
        out.append(_SOUND_ALIKES.get(w, w) if rng.random() < 0.6 else w)
        if rng.random() < 0.04:
            out.append(w)
    return " ".join(out)


# ── evaluator input ──────────────────────────────────────────────────────────

def evaluation_input(s: dict[str, Any], variant: str | None = None) -> dict[str, Any]:
    """Arguments for evaluator_v2.evaluate(): the session's answers as an interview session."""
    k = kit(s["kit"])
    plan = interview_kits.plan_questions(k, 120)
    position = {p["qid"]: n for n, p in enumerate(plan, start=1)}
    questions = {q["id"]: q for q in k["questions"]}
    history = []
    for a in s["answers"]:
        q = questions[a["qid"]]
        answer = noisy(a["answer"], f"{s['id']}:{a['qid']}") if variant == "noise" else a["answer"]
        history.append({"question": q["text"], "answer": answer, "qid": q["id"], "kit_q": position.get(q["id"]),
                        "kind": "question"})
    rubric = {"role_title": role_title(s["kit"]),
              "competencies": [{"competency_id": c["id"], **c} for c in k["competencies"]]}
    return {"role_title": role_title(s["kit"]), "rubric": rubric, "session": {"plan": plan, "history": history},
            "turns": [], "kit": k}


# ── reference ratings ────────────────────────────────────────────────────────

def human_labels(session_id: str) -> dict[str, Any]:
    return doc_store.get_doc(LABELS, session_id) or {"session_id": session_id, "raters": {}}


def save_labels(session_id: str, ratings: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    s = session(session_id)
    ids = [c["id"] for c in kit(s["kit"])["competencies"]]
    clean: dict[str, int | None] = {}
    for cid in ids:
        value = ratings.get(cid)
        if value in (None, "", "none"):
            clean[cid] = None
        else:
            try:
                level = int(value)
            except (TypeError, ValueError):
                raise ValueError(f"Rating for {cid} must be 1 to 4, or not assessed.")
            if not 1 <= level <= 4:
                raise ValueError(f"Rating for {cid} must be 1 to 4, or not assessed.")
            clean[cid] = level
    doc = human_labels(session_id)
    doc["raters"][user["email"]] = {"name": user.get("name") or user["email"], "ratings": clean, "at": _now()}
    return doc_store.put_doc(LABELS, session_id, doc)


def reference(s: dict[str, Any]) -> dict[str, Any]:
    """The ratings a run is compared with: people's, when anyone rated the session, else designed."""
    raters = human_labels(s["id"]).get("raters") or {}
    ids = [c["id"] for c in kit(s["kit"])["competencies"]]
    if not raters:
        return {"source": "designed", "raters": 0, "ratings": {cid: s["designed"].get(cid) for cid in ids}}
    ratings: dict[str, Any] = {}
    for cid in ids:
        values = [r["ratings"].get(cid) for r in raters.values()]
        numbers = [v for v in values if v is not None]
        # Not assessed when most raters said so; otherwise the median of those who rated it.
        ratings[cid] = None if len(numbers) * 2 < len(values) or not numbers else float(statistics.median(numbers))
    return {"source": "human", "raters": len(raters), "ratings": ratings}


def reference_recommendation(s: dict[str, Any], ratings: dict[str, Any]) -> str:
    """What the scoring rules recommend for the reference ratings (so only ratings are compared)."""
    comps = kit(s["kit"])["competencies"]
    results = {c["id"]: {"rating": ratings.get(c["id"]), "confidence": "high" if ratings.get(c["id"]) is not None else "none",
                         "votes": []} for c in comps}
    return scoring.recommend(results, comps, scoring.overall(results, comps))["recommendation"]


# ── runs ─────────────────────────────────────────────────────────────────────

def config_fingerprint() -> dict[str, Any]:
    """What a run measured. A new fingerprint means prompts, models or rules changed since."""
    from app.agents import evaluator_v2, judges
    from app.config import settings
    models = [m.strip() for m in (settings.JUDGE_MODELS or "").split(",") if m.strip()]
    blob = json.dumps({"models": models, "prompt": judges.JUDGE_SYSTEM, "version": evaluator_v2.VERSION,
                       "rules": [scoring.STRONG_HIRE_AVG, scoring.HIRE_AVG, scoring.REJECT_AVG, scoring.MUST_HAVE_BAR],
                       "set": load_set().get("version")}, sort_keys=True)
    return {"fingerprint": hashlib.sha256(blob.encode()).hexdigest()[:12], "judge_models": models,
            "golden_set_version": load_set().get("version")}


def plan(consistency: bool, noise: bool) -> list[dict[str, Any]]:
    items = [{"session_id": s["id"], "variant": None} for s in sessions()]
    if noise:
        items += [{"session_id": sid, "variant": "noise"} for sid in NOISE_SESSIONS]
    if consistency:
        items += [{"session_id": sid, "variant": "repeat"} for sid in CONSISTENCY_SESSIONS for _ in range(CONSISTENCY_REPEATS)]
    return [{**it, "n": n, "status": "pending"} for n, it in enumerate(items)]


def create_run(user: dict[str, Any], consistency: bool = False, noise: bool = False) -> dict[str, Any]:
    run = {"id": f"run-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}",
           "status": "running", "created_at": _now(), "created_by": {"email": user.get("email"), "name": user.get("name")},
           "options": {"consistency": consistency, "noise": noise}, "config": config_fingerprint(),
           "items": plan(consistency, noise), "metrics": None}
    return doc_store.put_doc(RUNS, run["id"], run)


def get_run(run_id: str) -> dict[str, Any] | None:
    return doc_store.get_doc(RUNS, run_id)


def list_runs() -> list[dict[str, Any]]:
    runs = doc_store.list_docs(RUNS)
    return sorted(runs, key=lambda r: r.get("created_at") or "", reverse=True)


async def evaluate_item(item: dict[str, Any]) -> dict[str, Any]:
    """Evaluate one golden session (or one variant of it) with the real pipeline."""
    from app.agents import evaluator_v2
    from app.services import llm_clients

    token = llm_clients.RATE_LIMIT_PATIENCE.set(PATIENCE_SEC)
    try:
        payload = await evaluator_v2.evaluate(**evaluation_input(session(item["session_id"]), item.get("variant")),
                                              summarize=False)
    finally:
        llm_clients.RATE_LIMIT_PATIENCE.reset(token)
    comps = payload["detailed_competencies"]
    return {"ratings": {c["competency_id"]: c["rating"] for c in comps},
            "confidence": {c["competency_id"]: c["confidence"] for c in comps},
            "votes": {c["competency_id"]: [v["rating"] for v in c["votes"]] for c in comps},
            "recommendation": payload["final_recommendation"]["hiring_recommendation"],
            "overall": payload["final_recommendation"]["overall_rating"],
            "judges": [{"model": j.get("model"), "status": j.get("status"), "dropped": j.get("dropped")}
                       for j in payload["scorecard"]["v2"]["judges"]]}


async def step(run_id: str) -> dict[str, Any]:
    """Run the next pending evaluation of a run; computes the metrics after the last one."""
    run = get_run(run_id)
    if not run:
        raise KeyError(run_id)
    pending = [it for it in run["items"] if it["status"] == "pending"]
    if pending:
        item = pending[0]
        try:
            item.update(await evaluate_item(item), status="done", at=_now())
        except Exception as exc:
            item.update(status="failed", error=str(exc)[:300], at=_now())
        # An evaluation takes a while: re-read the run so a cancel that arrived meanwhile isn't overwritten.
        run = get_run(run_id) or run
        run["items"][item["n"]] = item
    if run.get("status") == "running" and not any(it["status"] == "pending" for it in run["items"]):
        run["metrics"] = metrics(run)
        run["status"] = "complete"
        run["finished_at"] = _now()
    doc_store.put_doc(RUNS, run_id, run)
    return run


def metrics(run: dict[str, Any]) -> dict[str, Any]:
    """Agreement with the reference, plus consistency and noise robustness when those ran."""
    done = [it for it in run["items"] if it["status"] == "done"]
    originals = {it["session_id"]: it for it in done if not it.get("variant")}
    pairs: list[tuple[Any, Any]] = []
    by_comp: dict[str, dict[str, Any]] = {}
    per_session = []
    rec_matches = 0
    sources = {"human": 0, "designed": 0}
    for sid, it in originals.items():
        s = session(sid)
        ref = reference(s)
        sources[ref["source"]] += 1
        comps = kit(s["kit"])["competencies"]
        session_pairs = []
        for c in comps:
            pair = (ref["ratings"].get(c["id"]), it["ratings"].get(c["id"]))
            pairs.append(pair)
            session_pairs.append({"competency_id": c["id"], "name": c["name"], "reference": pair[0], "ai": pair[1],
                                  "confidence": it["confidence"].get(c["id"]), "votes": it["votes"].get(c["id"])})
            key = f"{s['kit']}/{c['id']}"
            by_comp.setdefault(key, {"name": c["name"], "kit": s["kit"], "pairs": []})["pairs"].append(pair)
        ref_rec = reference_recommendation(s, ref["ratings"])
        rec_matches += ref_rec == it["recommendation"]
        per_session.append({"session_id": sid, "title": s["title"], "source": ref["source"],
                            "reference_recommendation": ref_rec, "ai_recommendation": it["recommendation"],
                            "competencies": session_pairs})

    repeats: dict[tuple[str, str], list[Any]] = {}
    noise_pairs: list[tuple[Any, Any]] = []
    for it in done:
        if it.get("variant") == "repeat" and it["session_id"] in originals:
            for cid, r in it["ratings"].items():
                repeats.setdefault((it["session_id"], cid), [originals[it["session_id"]]["ratings"].get(cid)]).append(r)
        if it.get("variant") == "noise" and it["session_id"] in originals:
            noise_pairs += [(originals[it["session_id"]]["ratings"].get(cid), r) for cid, r in it["ratings"].items()]

    overall = agreement.compare(pairs)
    return {
        "overall": {**overall, "verdict": agreement.verdict(overall["qwk"]), "target": agreement.QWK_TARGET},
        "by_competency": [{"key": k, "name": v["name"], "kit": v["kit"], **agreement.compare(v["pairs"])}
                          for k, v in by_comp.items()],
        "recommendation_match": round(rec_matches / len(originals), 3) if originals else None,
        "reference_sources": sources,
        "sessions": per_session,
        "consistency": agreement.stability(list(repeats.values())) if repeats else None,
        "noise": agreement.robustness(noise_pairs) if noise_pairs else None,
        "evaluated": len(done), "failed": sum(1 for it in run["items"] if it["status"] == "failed"),
    }


# ── reviewer feedback on real interviews ─────────────────────────────────────

FEEDBACK = "evaluation_feedback"
VERDICTS = ("agree", "too_high", "too_low")


def feedback_for_room(room_id: str) -> list[dict[str, Any]]:
    return doc_store.list_docs_with_prefix(FEEDBACK, f"{room_id}--")


def save_feedback(room_id: str, competency_id: str, verdict: str, user: dict[str, Any],
                  ai_rating: Any = None, note: str = "") -> dict[str, Any]:
    if verdict not in VERDICTS:
        raise ValueError("Choose agree, too high or too low.")
    doc = {"room_id": room_id, "competency_id": competency_id, "verdict": verdict, "ai_rating": ai_rating,
           "note": " ".join((note or "").split())[:300], "by": {"email": user.get("email"), "name": user.get("name"),
                                                                 "role": user.get("role")}, "at": _now()}
    return doc_store.put_doc(FEEDBACK, f"{room_id}--{competency_id}--{user.get('email')}", doc)


def _verdicts(docs: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {v: sum(1 for d in docs if d.get("verdict") == v) for v in VERDICTS}
    total = sum(counts.values())
    return {"total": total, **counts, "interviews": len({d.get("room_id") for d in docs}),
            "agreement": round(counts["agree"] / total, 3) if total else None}


def feedback_summary() -> dict[str, Any]:
    """Reviewers' verdicts on the ratings: overall, and split between the conversation's ratings (the
    judges') and the coding task's ("task." ids: measured by tests, blended with the Defend judges')."""
    docs = doc_store.list_docs(FEEDBACK)
    coding = [d for d in docs if str(d.get("competency_id") or "").startswith("task.")]
    talk = [d for d in docs if not str(d.get("competency_id") or "").startswith("task.")]
    return {**_verdicts(docs), "by_source": {"conversation": _verdicts(talk), "coding": _verdicts(coding)}}
