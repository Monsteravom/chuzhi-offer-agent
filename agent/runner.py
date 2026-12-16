"""Run an agent turn: planner + tools, persisting the run and every step."""

from __future__ import annotations

import time
import uuid

import psycopg

from agent.planner import AgentAnswer, FallbackPlanner
from agent.tools import call_tool


def run_agent(conn: psycopg.Connection, question: str, *, mode: str = "fallback") -> AgentAnswer:
    """Execute one question through the planner and persist the trace.

    The LLM path lands in ticket #12; until then `mode` is always 'fallback'
    (AGENT_MODE=auto with no key selects the deterministic planner).
    """
    run_id = str(uuid.uuid4())
    started = time.monotonic()

    conn.execute(
        "INSERT INTO agent_run (run_id, mode, question, status) VALUES (%s, %s, %s, 'running')",
        (run_id, mode, question),
    )

    try:
        answer = FallbackPlanner().answer(conn, question)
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

    for no, step in enumerate(answer.steps, start=1):
        conn.execute(
            "INSERT INTO agent_step (run_id, step_no, tool_name, args, ok, duration_ms, "
            "row_count, truncated, error_code, summary) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                run_id,
                no,
                step["tool"],
                __import__("json").dumps(step["args"], ensure_ascii=False),
                step["ok"],
                step["duration_ms"],
                step["row_count"],
                bool(step["truncated"] or False),
                step["error_code"],
                step["summary"],
            ),
        )

    answer.run_id = run_id
    return answer


def rerun_tool(conn: psycopg.Connection, run_id: str, step_no: int) -> dict:
    """Re-execute one recorded step's tool call with its original arguments."""
    step = conn.execute(
        "SELECT tool_name, args FROM agent_step WHERE run_id = %s AND step_no = %s",
        (run_id, step_no),
    ).fetchone()
    if step is None:
        raise ValueError(f"no such step: run {run_id} step {step_no}")
    import json

    return call_tool(conn, step["tool_name"], json.loads(step["args"]))
