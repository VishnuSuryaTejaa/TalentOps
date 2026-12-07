"""Evaluator health: how well the AI evaluator agrees with people, and reviewer feedback.

Admin (golden set, see app/services/golden.py):
  GET  /api/admin/evaluator                       overview: config, latest run, sessions, feedback
  GET  /api/admin/evaluator/golden/{id}           one golden session to read and rate
  PUT  /api/admin/evaluator/golden/{id}/labels    {"ratings": {competency_id: 1-4 | null}} (your ratings)
  POST /api/admin/evaluator/runs                  {"consistency", "noise", "fairness"} → a new run
  POST /api/admin/evaluator/runs/{id}/step        evaluate the next session of the run
  POST /api/admin/evaluator/runs/{id}/cancel      stop a run
  GET  /api/admin/evaluator/runs/{id}             a run with every evaluation

Hiring team, on a real interview's review page:
  GET  /api/interviews/{room_id}/feedback         verdicts on the AI's competency ratings
  POST /api/interviews/{room_id}/feedback         {"competency_id", "verdict": agree | too_high | too_low}
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import require_roles
from app.services import doc_store, golden

router = APIRouter(tags=["evaluator"])
admin_only = require_roles()


def _summary(run: dict[str, Any] | None) -> dict[str, Any] | None:
    if not run:
        return None
    items = run.get("items") or []
    return {k: run.get(k) for k in ("id", "status", "created_at", "finished_at", "created_by", "options", "config", "metrics")} | {
        "progress": {"total": len(items), "done": sum(1 for i in items if i["status"] == "done"),
                     "failed": sum(1 for i in items if i["status"] == "failed")},
        "last_at": max((i["at"] for i in items if i.get("at")), default=None)}   # last evaluation finished


def _session_or_404(session_id: str) -> dict[str, Any]:
    try:
        return golden.session(session_id)
    except KeyError:
        raise HTTPException(404, "That golden session doesn't exist.")


@router.get("/api/admin/evaluator")
async def overview(user: dict = Depends(admin_only)) -> dict[str, Any]:
    runs = golden.list_runs()
    latest = next((r for r in runs if r.get("status") == "complete"), None)
    config = golden.config_fingerprint()
    sessions = []
    for s in golden.sessions():
        raters = golden.human_labels(s["id"]).get("raters") or {}
        sessions.append({"id": s["id"], "title": s["title"], "note": s.get("note"), "kit": s["kit"],
                         "role_title": golden.role_title(s["kit"]), "answers": len(s["answers"]),
                         "raters": [{"email": e, "name": r.get("name"), "at": r.get("at")} for e, r in raters.items()],
                         "rated_by_me": user["email"] in raters})
    return {
        "config": config,
        "stale": bool(latest and latest["config"]["fingerprint"] != config["fingerprint"]),
        "latest": _summary(latest),
        "running": _summary(next((r for r in runs if r.get("status") == "running"), None)),
        "runs": [_summary(r) | {"metrics": {"overall": (r.get("metrics") or {}).get("overall")}} for r in runs[:10]],
        "sessions": sessions,
        "feedback": golden.feedback_summary(),
        "plan": {"base": len(golden.sessions()), "noise": len(golden.NOISE_SESSIONS),
                 "consistency": len(golden.CONSISTENCY_SESSIONS) * golden.CONSISTENCY_REPEATS,
                 "fairness": len(golden.FAIRNESS_SESSIONS) * (len(golden.IDENTITY_PROFILES) + 1)},
    }


@router.get("/api/admin/evaluator/golden/{session_id}")
async def golden_session(session_id: str, user: dict = Depends(admin_only)) -> dict[str, Any]:
    s = _session_or_404(session_id)
    kit = golden.kit(s["kit"])
    questions = {q["id"]: q["text"] for q in kit["questions"]}
    mine = (golden.human_labels(session_id).get("raters") or {}).get(user["email"])
    return {"id": s["id"], "title": s["title"], "note": s.get("note"), "role_title": golden.role_title(s["kit"]),
            "competencies": [{k: c.get(k) for k in ("id", "name", "description", "must_have", "anchors")} for c in kit["competencies"]],
            "answers": [{"qid": a["qid"], "question": questions.get(a["qid"], ""), "answer": a["answer"]} for a in s["answers"]],
            "designed": s["designed"], "my_ratings": (mine or {}).get("ratings")}


class LabelsIn(BaseModel):
    ratings: dict[str, Any] = Field(default_factory=dict)


@router.put("/api/admin/evaluator/golden/{session_id}/labels")
async def save_labels(session_id: str, body: LabelsIn, user: dict = Depends(admin_only)) -> dict[str, Any]:
    _session_or_404(session_id)
    try:
        doc = golden.save_labels(session_id, body.ratings, user)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"raters": len(doc.get("raters") or {})}


class RunIn(BaseModel):
    consistency: bool = False
    noise: bool = False
    fairness: bool = False


@router.post("/api/admin/evaluator/runs")
async def start_run(body: RunIn, user: dict = Depends(admin_only)) -> dict[str, Any]:
    running = next((r for r in golden.list_runs() if r.get("status") == "running"), None)
    if running:
        raise HTTPException(409, "A run is already in progress. Resume it or cancel it first.")
    return {"run": _summary(golden.create_run(user, consistency=body.consistency, noise=body.noise,
                                              fairness=body.fairness))}


@router.post("/api/admin/evaluator/runs/{run_id}/step")
async def step_run(run_id: str, user: dict = Depends(admin_only)) -> dict[str, Any]:
    run = golden.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    if run.get("status") != "running":
        raise HTTPException(409, f"This run is {run.get('status')}.")
    run = await golden.step(run_id)
    last = max((i for i in run["items"] if i["status"] != "pending"), key=lambda i: i.get("at") or "", default=None)
    return {"run": _summary(run), "last": last}


@router.post("/api/admin/evaluator/runs/{run_id}/cancel")
async def cancel_run(run_id: str, user: dict = Depends(admin_only)) -> dict[str, Any]:
    run = golden.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    if run.get("status") == "running":
        run.update(status="cancelled", finished_at=golden._now())
        doc_store.put_doc(golden.RUNS, run_id, run)
    return {"run": _summary(run)}


@router.get("/api/admin/evaluator/runs/{run_id}")
async def get_run(run_id: str, user: dict = Depends(admin_only)) -> dict[str, Any]:
    run = golden.get_run(run_id)
    if not run:
        raise HTTPException(404, "Run not found.")
    return {"run": run}


# ── reviewer feedback on real interviews ─────────────────────────────────────

class FeedbackIn(BaseModel):
    competency_id: str = Field(..., min_length=1, max_length=80)
    verdict: Literal["agree", "too_high", "too_low"]
    ai_rating: float | None = None
    note: str = ""


@router.get("/api/interviews/{room_id}/feedback")
async def get_feedback(room_id: str, user: dict = Depends(require_roles("hiring_manager", "recruiter"))) -> dict[str, Any]:
    items = golden.feedback_for_room(room_id)
    return {"feedback": items, "mine": {f["competency_id"]: f["verdict"] for f in items
                                        if (f.get("by") or {}).get("email") == user["email"]}}


@router.post("/api/interviews/{room_id}/feedback")
async def post_feedback(room_id: str, body: FeedbackIn,
                        user: dict = Depends(require_roles("hiring_manager", "recruiter"))) -> dict[str, Any]:
    try:
        doc = golden.save_feedback(room_id, body.competency_id, body.verdict, user, body.ai_rating, body.note)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"feedback": doc}
