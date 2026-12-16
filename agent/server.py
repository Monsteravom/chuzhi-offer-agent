"""FastAPI server: SSE chat, run traces, health (ADR-0003).

POST /api/chat streams `meta -> tool_start/tool_end* -> delta* -> sources ->
uncertainty -> done` (or `error`). A client disconnect cancels the run
(status='cancelled'); every tool step is persisted as it completes, so
GET /api/runs/{id} returns the trace even for cancelled runs.
"""

from __future__ import annotations

import json
import os
import queue
import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, field_validator

from agent import runner as runner_module
from agent.planner import AgentAnswer, FallbackPlanner
from agent.runner import create_run, execute_run
from common.config import AGENT_MODE, OPENAI_API_KEY
from common.db import connect

HEARTBEAT_SECONDS = 10.0
# Demo/test only: stall the planner so the slow-response and cancel states can
# be exercised deterministically. 0 in normal use.
ARTIFICIAL_DELAY_SECONDS = float(os.getenv("AGENT_ARTIFICIAL_DELAY_MS", "0") or 0) / 1000.0


def create_app() -> FastAPI:
    application = FastAPI(title="offer-agent")
    # Vite dev server on 5173 (direct, without the proxy) must be able to call us.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Accept"],
    )

    @application.post("/api/chat")
    def chat(body: ChatRequest):
        return StreamingResponse(
            chat_events(body.question.strip()),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @application.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        with connect() as conn:
            run = conn.execute(
                "SELECT run_id, mode, question, answer, status, error_code, duration_ms, "
                "created_at FROM agent_run WHERE run_id = %s",
                (run_id,),
            ).fetchone()
            if run is None:
                raise HTTPException(status_code=404, detail="run not found")
            steps = conn.execute(
                "SELECT step_no, tool_name, args, ok, duration_ms, row_count, truncated, "
                "error_code, summary FROM agent_step WHERE run_id = %s ORDER BY step_no",
                (run_id,),
            ).fetchall()
        return {"run": run, "steps": steps}

    @application.get("/api/records/{app_id}")
    def get_record(app_id: int):
        from agent.tools import call_tool

        with connect() as conn:
            result = call_tool(conn, "get_application_detail", {"id": app_id})
        if not result["ok"]:
            raise HTTPException(status_code=400, detail=result["message"])
        if not result["data"]["found"]:
            raise HTTPException(status_code=404, detail="record not found")
        return result["data"]

    @application.get("/api/health")
    def health():
        database = "ok"
        try:
            with connect() as conn:
                conn.execute("SELECT 1")
        except Exception:  # noqa: BLE001
            database = "error"
        return {
            "status": "ok" if database == "ok" else "degraded",
            "database": database,
            "mode": _mode_label(),
        }

    return application


def _mode_label() -> str:
    if AGENT_MODE in ("llm", "fallback"):
        return AGENT_MODE
    return "llm" if OPENAI_API_KEY else "fallback"


def _sse(event_type: str, payload: dict) -> str:
    return f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


class ChatRequest(BaseModel):
    question: str

    @field_validator("question")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("question must not be blank")
        return value


def chat_events(question: str):
    """Yield SSE frames for one chat turn; cancel the run on client disconnect."""
    # Autocommit: the trace must be visible to GET /api/runs/{id} from other
    # connections while and after the stream runs.
    conn = connect()
    conn.autocommit = True
    events: queue.Queue = queue.Queue()
    state = {"run_id": None, "finished": False, "failed": False, "cancelled": False}

    def worker() -> None:
        try:
            def on_event(event_type: str, payload: dict) -> None:
                events.put(("tool", event_type, payload))

            run_id = create_run(conn, question)
            state["run_id"] = run_id
            events.put(("meta", {"run_id": run_id, "mode": _mode_label()}))
            if ARTIFICIAL_DELAY_SECONDS:
                time.sleep(ARTIFICIAL_DELAY_SECONDS)
            answer = execute_run(conn, run_id, question, on_event=on_event)
            if state["cancelled"]:
                # The client left during the run: cancellation wins over the
                # status execute_run just wrote.
                conn.execute(
                    "UPDATE agent_run SET status = 'cancelled' WHERE run_id = %s",
                    (run_id,),
                )
            else:
                events.put(("answer", answer))
        except Exception as error:  # noqa: BLE001 - reported as an SSE error event
            if state["run_id"] is None:
                state["failed"] = True
            events.put(("failure", {"message": str(error), "retryable": True}))

    thread = threading.Thread(target=worker, daemon=True)
    thread.start()

    try:
        while True:
            try:
                item = events.get(timeout=HEARTBEAT_SECONDS)
            except queue.Empty:
                yield ": heartbeat\n\n"
                continue

            kind = item[0]
            if kind == "meta":
                yield _sse("meta", item[1])
            elif kind == "tool":
                yield _sse(item[1], item[2])
            elif kind == "answer":
                answer: AgentAnswer = item[1]
                text = answer.text
                for start in range(0, len(text), 200):
                    yield _sse("delta", {"text": text[start : start + 200]})
                # Always emitted (possibly empty) so clients can rely on the order.
                yield _sse("sources", {"ids": answer.sources})
                yield _sse("uncertainty", answer.uncertainty)
                # mode is the *actual* planner that produced the answer: an
                # llm run that degraded reports 'fallback' here.
                yield _sse("done", {"run_id": answer.run_id, "mode": answer.mode})
                state["finished"] = True
                break
            else:  # failure
                yield _sse("error", {"message": item[1]["message"], "retryable": True})
                state["failed"] = True
                break
    finally:
        state["cancelled"] = True
        thread.join(timeout=2.0)
        if not state["finished"] and not state["failed"] and state["run_id"]:
            # The client left before receiving the answer, so the run is
            # 'cancelled' per ADR-0003 even if fast tools raced to completion.
            try:
                conn.cancel()
                conn.execute(
                    "UPDATE agent_run SET status = 'cancelled' WHERE run_id = %s",
                    (state["run_id"],),
                )
            except Exception:  # noqa: BLE001 - the stream is dying anyway
                pass


app = create_app()
