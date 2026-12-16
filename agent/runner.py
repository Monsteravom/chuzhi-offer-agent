"""Run an agent turn: planner + tools, persisting the run and every step.

Steps are persisted as each tool call completes (via the on_event callback),
so a cancelled run still leaves the steps it managed to execute.
"""

from __future__ import annotations

import json
import time
import uuid

import psycopg

from agent.planner import AgentAnswer, FallbackPlanner
from agent.tools import call_tool


def create_run(conn: psycopg.Connection, question: str, mode: str = "fallback") -> str:
    run_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO agent_run (run_id, mode, question, status) VALUES (%s, %s, %s, 'running')",
        (run_id, mode, question),
    )
    return run_id


def _persist_step(conn: psycopg.Connection, run_id: str, step_no: int, step: dict) -> None:
    conn.execute(
        "INSERT INTO agent_step (run_id, step_no, tool_name, args, ok, duration_ms, "
        "row_count, truncated, error_code, summary) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            run_id,
            step_no,
            step["tool"],
            json.dumps(step["args"], ensure_ascii=False),
            step["ok"],
            step["duration_ms"],
            step["row_count"],
            bool(step["truncated"] or False),
            step["error_code"],
            step["summary"],
        ),
    )


def execute_run(
    conn: psycopg.Connection,
    run_id: str,
    question: str,
    mode: str = "fallback",
    on_event=None,
) -> AgentAnswer:
    """Run the planner, persisting steps as they complete."""
    started = time.monotonic()

    def tracked_event(event_type: str, payload: dict) -> None:
        if event_type == "tool_end":
            _persist_step(conn, run_id, payload["step_no"], payload["step"])
        if on_event is not None:
            on_event(event_type, payload)

    try:
        answer = FallbackPlanner().answer(conn, question, on_event=tracked_event)
        duration_ms = int((time.monotonic() - started) * 1000)
        conn.execute(
            "UPDATE agent_run SET status = 'ok', answer = %s, duration_ms = %s "
            "WHERE run_id = %s",
            (answer.text, duration_ms, run_id),
        )
    except Exception as error:  # noqa: BLE001 - persist the failure, then re-raise
        duration_ms = int((time.monotonic() - started) * 1000)
        conn.execute(
            "UPDATE agent_run SET status = 'error', error_code = 'PLANNER_ERROR', "
            "duration_ms = %s WHERE run_id = %s",
            (duration_ms, run_id),
        )
        raise

    answer.run_id = run_id
    return answer


def run_agent(
    conn: psycopg.Connection,
    question: str,
    *,
    mode: str = "fallback",
    on_event=None,
) -> AgentAnswer:
    """Execute one question through the planner and persist the trace.

    The LLM path lands in ticket #12; until then `mode` is always 'fallback'
    (AGENT_MODE=auto with no key selects the deterministic planner).
    """
    run_id = create_run(conn, question, mode)
    return execute_run(conn, run_id, question, mode, on_event)


def rerun_tool(conn: psycopg.Connection, run_id: str, step_no: int) -> dict:
    """Re-execute one recorded step's tool call with its original arguments."""
    step = conn.execute(
        "SELECT tool_name, args FROM agent_step WHERE run_id = %s AND step_no = %s",
        (run_id, step_no),
    ).fetchone()
    if step is None:
        raise ValueError(f"no such step: run {run_id} step {step_no}")

    return call_tool(conn, step["tool_name"], json.loads(step["args"]))
