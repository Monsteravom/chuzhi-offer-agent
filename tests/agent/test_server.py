"""HTTP seam tests: SSE chat contract, cancellation, trace refetch."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from agent.server import create_app

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def client():
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in text.split("\n\n"):
        block = block.strip()
        if not block or block.startswith(":"):
            continue
        etype = None
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event: "):
                etype = line[7:].strip()
            elif line.startswith("data: "):
                data_lines.append(line[6:])
        if etype:
            events.append((etype, json.loads("\n".join(data_lines))))
    return events


def test_chat_event_order_contract(client):
    response = client.post("/api/chat", json={"question": "NEU 是什么档位的学校？"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = _parse_sse(response.text)
    types = [etype for etype, _ in events]
    assert types[0] == "meta"
    assert types[-1] == "done"
    assert types.index("tool_start") < types.index("tool_end")
    assert types.index("sources") < types.index("done")
    assert types.index("uncertainty") < types.index("done")
    assert "delta" in types

    run_ids = {payload.get("run_id") for _, payload in events if payload.get("run_id")}
    assert len(run_ids) == 1
    meta_payload = events[0][1]
    assert meta_payload["mode"] == "fallback"


def test_chat_uses_llm_planner_when_configured(client, monkeypatch):
    import common.config as config
    from agent.llm_planner import LLMPlanner

    class ScriptedClient:
        chat = SimpleNamespace(completions=SimpleNamespace(create=None))

        def __init__(self):
            reply = SimpleNamespace(
                content="NEU 对应 Northeastern University（Top 51-100）。",
                tool_calls=None,
            )
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **kwargs: SimpleNamespace(
                        choices=[SimpleNamespace(message=reply)]
                    )
                )
            )

    monkeypatch.setattr(config, "AGENT_MODE", "auto")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(
        LLMPlanner, "_default_client", lambda self: (ScriptedClient(), "mock-model")
    )

    response = client.post("/api/chat", json={"question": "NEU 是什么档位的学校？"})
    events = _parse_sse(response.text)
    meta = events[0][1]
    done = events[-1][1]
    assert meta["mode"] == "llm"
    assert done["mode"] == "llm"

    fetched = client.get(f"/api/runs/{meta['run_id']}").json()
    assert fetched["run"]["mode"] == "llm"


def test_chat_out_of_scope_has_no_tool_events(client):
    response = client.post("/api/chat", json={"question": "今天天气怎么样？"})
    events = _parse_sse(response.text)
    types = [etype for etype, _ in events]

    assert "tool_start" not in types
    assert types[-1] == "done"
    uncertainty = next(payload for etype, payload in events if etype == "uncertainty")
    assert uncertainty["level"] == "high"


def test_chat_sources_and_uncertainty_payloads(client):
    response = client.post("/api/chat", json={"question": "列出 NEU 的申请记录"})
    events = _parse_sse(response.text)

    sources = next(payload for etype, payload in events if etype == "sources")
    assert sources["ids"]
    uncertainty = next(payload for etype, payload in events if etype == "uncertainty")
    assert set(uncertainty) == {"level", "reason"}


def test_chat_error_event_is_retryable_and_no_done(client, monkeypatch):
    from agent import runner as runner_module

    def broken(self, conn, question, on_event=None):
        raise RuntimeError("planner exploded")

    monkeypatch.setattr(runner_module.FallbackPlanner, "answer", broken)
    response = client.post("/api/chat", json={"question": "列出 NEU 的申请记录"})
    events = _parse_sse(response.text)
    types = [etype for etype, _ in events]

    assert "error" in types
    assert types[-1] == "error"
    assert "done" not in types
    error_payload = events[-1][1]
    assert error_payload["retryable"] is True


def test_empty_question_rejected(client):
    response = client.post("/api/chat", json={"question": "   "})
    assert response.status_code == 422


def test_runs_endpoint_returns_trace(client):
    answer = client.post(
        "/api/chat", json={"question": "NEU 是什么档位的学校？"}
    )
    meta = _parse_sse(answer.text)[0][1]
    run_id = meta["run_id"]

    fetched = client.get(f"/api/runs/{run_id}")
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["run"]["run_id"] == run_id
    assert body["run"]["status"] == "ok"
    assert [step["tool_name"] for step in body["steps"]] == ["resolve_school_name"]

    missing = client.get("/api/runs/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404


def test_health_reports_database_and_mode(client):
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["mode"] in ("fallback", "auto", "llm")


def test_records_endpoint_serves_source_details(client):
    from common.db import connect

    with connect() as conn:
        record_id = conn.execute("SELECT id FROM applications LIMIT 1").fetchone()["id"]

    response = client.get(f"/api/records/{record_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["found"] is True
    assert body["record"]["id"] == record_id
    assert "school_match" in body and "undergrad_match" in body


def test_records_endpoint_404_for_unknown_id(client):
    response = client.get("/api/records/999999999")
    assert response.status_code == 404


def test_client_disconnect_marks_run_cancelled():
    app = create_app()
    with TestClient(app):
        from agent.server import chat_events

        generator = chat_events("列出 NEU 的申请记录")
        next(generator)          # meta
        next(generator)          # first tool event
        generator.close()        # client walked away mid-stream

        # The cancelled run must be visible afterwards.
        from common.db import connect

        with connect() as conn:
            row = conn.execute(
                "SELECT status FROM agent_run WHERE question = %s AND status = 'cancelled'",
                ("列出 NEU 的申请记录",),
            ).fetchone()
            assert row is not None
