import os
from fastapi import HTTPException as fHTTPExcep
import re
from datetime import datetime, timezone
from fastapi import FastAPI, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from app.config import settings


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    from app.services.logging import (
        configure_logging,
        RequestLoggingMiddleware,
        ErrorLoggingMiddleware
    )

    # Configure logging
    logger = configure_logging()
    logger.info("Creating TalentOps application")

    app = FastAPI(title="TalentOps")



    # Apply middleware for CORS, gzip compression, and logging
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_middleware(GZipMiddleware, minimum_size=1000)

    # Add logging middleware
    app.add_middleware(RequestLoggingMiddleware)
    app.add_middleware(ErrorLoggingMiddleware)

    class FlushEventsMiddleware:
        """Finish fire-and-forget audit-event writes before the request's function returns.

        On serverless hosts an instance can be frozen as soon as the response is done, which
        would drop background writes; this keeps them reliable without slowing the response.
        """

        def __init__(self, app) -> None:
            self.app = app

        async def __call__(self, scope, receive, send) -> None:
            await self.app(scope, receive, send)
            if scope.get("type") == "http":
                import asyncio
                from app.supabase_client import flush_events
                try:
                    await asyncio.wait_for(flush_events(), timeout=5)
                except Exception:
                    pass

    app.add_middleware(FlushEventsMiddleware)

    class VercelOidcMiddleware:
        """On Vercel, each request carries the function's OIDC token; Vercel Sandbox calls use it
        (app/workspace/runner.py), so no long-lived access token has to be stored."""

        def __init__(self, app) -> None:
            self.app = app

        async def __call__(self, scope, receive, send) -> None:
            token = None
            if scope.get("type") == "http":
                token = dict(scope.get("headers") or []).get(b"x-vercel-oidc-token")
            if not token:
                await self.app(scope, receive, send)
                return
            from app.workspace.runner import OIDC_TOKEN
            reset = OIDC_TOKEN.set(token.decode("latin-1"))
            try:
                await self.app(scope, receive, send)
            finally:
                OIDC_TOKEN.reset(reset)

    app.add_middleware(VercelOidcMiddleware)

    from fastapi.responses import JSONResponse
    from app.services.doc_store import DocStoreUnavailable

    @app.exception_handler(DocStoreUnavailable)
    async def _storage_unavailable(_request, exc: DocStoreUnavailable):
        # Deployment not finished (table missing / server key not set): say so instead of a bare 500.
        return JSONResponse(status_code=503, content={"detail": "The service isn't fully set up yet. " + str(exc)})

    logger.info("Application middleware configured")

    from fastapi import Depends, Request
    from app.auth import require_roles
    from pydantic import BaseModel
    from typing import Optional, List, Dict, Any

    @app.get("/health")
    @app.get("/api/health")
    async def health() -> dict:
        """Health check endpoint."""
        logger.info("Health check requested")
        from app.graph.state import SUB_AGENTS
        nodes = ["manager"] + SUB_AGENTS
        return {
            "status": "ok",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "supabase_configured": settings.supabase_configured,
            "nodes": nodes,
            "supervisor_nodes": nodes,
        }

    class RunRequest(BaseModel):
        goal: str
        standard: Optional[str] = None
        candidate_id: Optional[str] = None
        corpus: Optional[List[Dict[str, Any]]] = None

    from fastapi.responses import StreamingResponse

    # Screening pipeline (intake → screening → coordination), streamed as NDJSON progress events.
    @app.post("/api/run/stream", dependencies=[Depends(require_roles("recruiter"))])
    async def run_pipeline_stream_endpoint(req: RunRequest):
        from app.graph.supervisor import run_pipeline_stream
        
        req_candidate_id = req.candidate_id
        if not req_candidate_id and req.corpus and len(req.corpus) > 0:
            req_candidate_id = req.corpus[0].get("id")

        if not req.goal or not req_candidate_id:
            logger.warning("Missing required details in backend streaming endpoint")
        logger.info("Starting streaming pipeline run for goal: %s with candidate: %s", req.goal, req_candidate_id)
        
        corpus_data = [{"id": req_candidate_id}] if req_candidate_id else None
        
        return StreamingResponse(
            run_pipeline_stream(goal=req.goal, standard=req.standard, corpus=corpus_data),
            media_type="application/x-ndjson"
        )


    class UploadResumeRequest(BaseModel):
        file_name: str
        content: str

    @app.post("/api/upload_resume", dependencies=[Depends(require_roles("recruiter"))])
    async def upload_resume_endpoint(req: UploadResumeRequest) -> dict:
        from fastapi import HTTPException
        from app.services.parser import ResumeParseError
        from app.services.resume_ingest import decode_upload, ingest_resume, MAX_RESUME_BYTES

        raw_bytes = decode_upload(req.content)
        if len(raw_bytes) > MAX_RESUME_BYTES:
            raise HTTPException(status_code=413, detail="Resume is larger than 3 MB.")
        try:
            cand = await ingest_resume(raw_bytes, req.file_name)
        except ResumeParseError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except RuntimeError:
            raise HTTPException(status_code=500, detail="Failed to persist candidate to database")
        return {
            "status": "uploaded",
            "candidate_id": cand["candidate_id"],
            "path": cand["candidate_id"],  # legacy frontend compatibility
            "candidate_name": cand["name"],
            "email": cand["email"],
            "projects_count": cand["projects_count"],
        }

    @app.get("/api/candidates", dependencies=[Depends(require_roles("recruiter", "hiring_manager"))])
    async def list_candidates() -> dict:
        """Candidates available for HR to schedule (newest first)."""
        from app.services.database import db
        rows = await db.select("candidates", "id,name,email,skills,summary,created_at")
        items = [
            {
                "id": r.get("id"),
                "name": r.get("name") or r.get("id"),
                "email": r.get("email") or "",
                "skills": (r.get("skills") or [])[:8],
                "summary": (r.get("summary") or "")[:240],
                "created_at": r.get("created_at"),
            }
            for r in rows
        ]
        items.sort(key=lambda c: c.get("created_at") or "", reverse=True)
        return {"candidates": items}

    @app.get("/api/speech/config")
    async def speech_config() -> dict:
        """Tell the interview room which STT path to use, and whether there's a server voice."""
        from app.services.speech_engine import TTSService, resolve_stt_provider
        stt = resolve_stt_provider()
        return {
            "stt_provider": stt,
            "server_stt": stt in ("deepgram", "whisper"),
            "tts_provider": settings.TTS_PROVIDER,
            "server_tts": TTSService(settings.TTS_PROVIDER).server_voice(),
        }

    @app.post("/api/speech/transcribe")
    async def speech_transcribe(request: Request) -> dict:
        """Transcribe one recorded answer. Body: raw audio bytes (webm/ogg/wav/mp4)."""
        from app.services.speech_engine import STTService
        audio = await request.body()
        if not audio:
            raise fHTTPExcep(status_code=400, detail="Empty audio body")
        if len(audio) > 20 * 1024 * 1024:
            raise fHTTPExcep(status_code=413, detail="Audio clip too large (max 20 MB)")
        stt = STTService()
        if not stt.available:
            raise fHTTPExcep(status_code=503, detail="Server speech-to-text is not configured")
        try:
            text = await stt.transcribe_audio(audio, request.headers.get("content-type"))
        except Exception as exc:
            logger.error("Transcription failed: %s", exc)
            raise fHTTPExcep(status_code=502, detail="Speech-to-text failed")
        return {"text": text, "provider": stt.provider}


    @app.get("/api/interviews/{interview_id}/evaluation")
    async def get_interview_evaluation(
        interview_id: str,
        q: Optional[str] = None,
        user: dict = Depends(require_roles("hiring_manager", "recruiter")),
    ) -> dict:
        from fastapi import HTTPException
        from app.services.database import db

        records = await db.query("scorecards", interview_id=interview_id)
        if not records:
            records = await db.query("scorecards", candidate_id=interview_id)

        evaluation_pending = interview_running = False
        target_room_id = interview_id
        target_cand_id = interview_id
        target_interview_id = interview_id
        rubric = {}

        # The interview's room, when it has one: its real IDs, whether it has ended, and its evaluation.
        try:
            rooms = await db.query("interview_rooms", room_id=interview_id)
            if not rooms:
                rooms = await db.query("interview_rooms", interview_id=interview_id)
            if rooms:
                r = rooms[0]
                target_room_id = r.get("room_id") or interview_id
                target_cand_id = r.get("candidate_id") or interview_id
                target_interview_id = r.get("interview_id") or interview_id
                rubric = (r.get("metadata") or {}).get("rubric") or {}

                from app.rooms.interview_engine import evaluate_room, expire_if_stale
                await expire_if_stale(r)                        # an abandoned interview ends here
                meta = r.get("metadata") or {}
                # Scored once it has ended, never part-way, though staff can open the report while it runs.
                interview_running = (meta.get("session") or {}).get("state") == "ACTIVE"

                # Only this interview's scorecard — never another interview of the same candidate.
                if not records and target_interview_id:
                    records = await db.query("scorecards", interview_id=target_interview_id)
                if not records and target_room_id:
                    records = await db.query("scorecards", interview_id=target_room_id)
                if not interview_running and meta.get("evaluation_status") in ("queued", "pending", "running", "failed"):
                    # Finished interviews are scored on demand (serverless: no background workers). A scorecard
                    # that's already there was made before the interview ended (by the fallback below, which
                    # once ran for interviews in progress): the evaluation replaces it.
                    outcome = await evaluate_room(str(r.get("room_id")))
                    if outcome.get("status") == "running":
                        evaluation_pending, records = True, []
                    elif target_interview_id:
                        records = await db.query("scorecards", interview_id=target_interview_id) or records
        except Exception as exc:
            logger.warning("Error resolving room for evaluation %s: %s", interview_id, exc)

        if interview_running:
            raise HTTPException(status_code=409, detail="The interview is still running. It's evaluated when it ends.")
        if not records and evaluation_pending:
            raise HTTPException(status_code=404, detail="Evaluation is still being generated. Please check back in a moment.")

        # On-demand evaluation fallback: generate scorecard on-the-fly if transcript exists
        if not records:
            logger.info("No scorecard found for %s — running on-demand evaluation fallback", interview_id)
            try:
                if target_cand_id == interview_id:
                    cands = await db.query("candidates", id=interview_id)
                    if cands:
                        target_cand_id = cands[0].get("id", interview_id)

                qa_logs = await db.query("interview_qa_logs", session_id=target_room_id)
                if not qa_logs:
                    qa_logs = await db.query("interview_qa_logs", session_id=target_interview_id)
                if not qa_logs:
                    qa_logs = await db.query("interview_qa_logs", session_id=interview_id)

                live_turns = []
                if qa_logs:
                    sorted_logs = sorted(qa_logs, key=lambda x: x.get("question_number", 0))
                    for log in sorted_logs:
                        q_t = log.get("question_text", "")
                        c_t = log.get("candidate_answer_transcript", "")
                        if q_t:
                            live_turns.append({"speaker": "interviewer", "text": q_t})
                        if c_t:
                            live_turns.append({"speaker": "candidate", "text": c_t})

                has_candidate_turns = any(
                    t.get("speaker", "").lower() == "candidate" and t.get("text", "").strip()
                    for t in live_turns
                )

                if has_candidate_turns:
                    from app.agents.evaluator_agent import EvaluatorAgent

                    # Pre-ensure candidate exists for foreign key constraints
                    try:
                        cand_check = await db.query("candidates", id=target_cand_id)
                        if not cand_check:
                            from app.services.parser import clean_candidate_name
                            cleaned_name = clean_candidate_name(target_cand_id) or "Candidate"
                            await db.insert("candidates", {
                                "id": target_cand_id,
                                "name": cleaned_name,
                                "email": f"{target_cand_id}@example.com"
                            })
                    except Exception as e:
                        logger.warning("Could not pre-ensure candidate in evaluation fallback: %s", e)
                        
                    # Pre-ensure role exists for foreign key constraints
                    try:
                        role_id_val = rubric.get("role_id", "r-default") if isinstance(rubric, dict) else "r-default"
                        role_check = await db.query("roles", id=role_id_val)
                        if not role_check:
                            await db.insert("roles", {
                                "id": role_id_val,
                                "jd": "Default Role",
                                "frozen": True,
                                "difficulty_level": "L2",
                                "rubric": {"difficulty_level": "L2", "competencies": []}
                            })
                    except Exception as e:
                        logger.warning("Could not pre-ensure role in evaluation fallback: %s", e)

                    # Pre-ensure interview exists for foreign key constraints
                    try:
                        iv_check = await db.query("interviews", id=target_interview_id)
                        if not iv_check:
                            await db.insert("interviews", {
                                "id": target_interview_id,
                                "candidate_id": target_cand_id,
                                "role_id": rubric.get("role_id", "r-default") if isinstance(rubric, dict) else "r-default",
                                "transcript": []
                            })
                    except Exception as e:
                        logger.warning("Could not pre-ensure interview in evaluation fallback: %s", e)

                    evaluator = EvaluatorAgent(run_id="run-ondemand-eval")
                    eval_payload = await evaluator.evaluate_transcript(
                        interview_id=target_interview_id,
                        candidate_id=target_cand_id,
                        rubric=rubric,
                        transcript_turns=live_turns,
                    )
                    if eval_payload and isinstance(eval_payload, dict):
                        records = [eval_payload]
                else:
                    logger.info("No candidate turns found for %s — skipping on-demand evaluation fallback until interview occurs", interview_id)
            except Exception as eval_err:
                logger.error("On-demand evaluation failed for %s: %s", interview_id, eval_err)

        if not records:
            raise HTTPException(
                status_code=404,
                detail=(
                    "Evaluation report not yet available for this interview. "
                    "The interview may still be in progress or evaluation is pending. "
                    "Please check back in a moment."
                ),
            )

        rec = records[0]

        if "data" in rec and isinstance(rec["data"], dict) and "scorecard" not in rec:
            rec = {**rec, **rec["data"]}

        normalized = {
            "interview_id": rec.get("interview_id", interview_id),
            "candidate_id": rec.get("candidate_id", "Unknown"),
            "scorecard": rec.get("scorecard") or {},
            "behavioral_metrics": rec.get("behavioral_metrics") or {},
            "detailed_competencies": rec.get("detailed_competencies") or [],
            "full_transcript_evaluations": rec.get("full_transcript_evaluations") or [],
            "final_recommendation": rec.get("final_recommendation") or {},
            "scorecard_id": rec.get("scorecard_id") or rec.get("id", ""),
        }
        
        if q:
            q_lower = q.lower()
            filtered_evals = []
            for t in normalized["full_transcript_evaluations"]:
                if (q_lower in str(t.get("question", "")).lower() or
                    q_lower in str(t.get("candidate_answer", "")).lower() or
                    q_lower in str(t.get("evaluator_notes", "")).lower()):
                    filtered_evals.append(t)
            normalized["full_transcript_evaluations"] = filtered_evals
            
        return normalized

    class DebriefTurnRequest(BaseModel):
        interview_id: str
        hr_question: str

    # Hiring-manager Q&A about one interview, grounded in its transcript and scorecard.
    @app.post("/api/debrief/turn")
    async def process_debrief_turn_endpoint(
        req: DebriefTurnRequest,
        user: dict = Depends(require_roles("hiring_manager", "recruiter")),
    ) -> dict:
        from app.agents.manager_debrief import process_hr_debrief_turn
        from fastapi import HTTPException
        try:
            return await process_hr_debrief_turn(
                interview_id=req.interview_id,
                hr_question=req.hr_question
            )
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))

    for name in ("fairness", "interviews", "rooms", "staff", "jobs", "kits", "evaluator", "practice", "messages"):
        try:
            module = __import__(f"app.api.routes.{name}", fromlist=["router"])
            app.include_router(module.router)
        except (ImportError, AttributeError):
            # Also register from app.rooms if not in api.routes
            if name == "rooms":
                try:
                    from app.rooms.router import router as rooms_router
                    app.include_router(rooms_router)
                except ImportError:
                    pass

    return app


app = create_app()
