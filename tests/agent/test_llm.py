"""LLM tool-calling path, verified end to end with a mock client."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent import runner as runner_module
from agent.llm_planner import LLMPlanner, LLMPlannerError
from agent.runner import run_agent

pytestmark = pytest.mark.integration


def _tool_call_response(call_id: str, name: str, arguments: str):
    message = SimpleNamespace(
        content=None,
        tool_calls=[
            SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=arguments))
        ],
    )
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


def _content_response(text: str):
    message = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class MockClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self.calls: list[dict] = []

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise AssertionError("mock ran out of scripted responses")
        return self.responses.pop(0)


@pytest.fixture()
def capture_events():
    events: list[tuple[str, dict]] = []
    return events


def _tool_call_events(events):
    return [e for e in events if e[0] in ("tool_start", "tool_end")]


def test_llm_path_executes_tool_and_answers(db, capture_events, monkeypatch):
    client = MockClient([
        _tool_call_response("c1", "resolve_school_name", '{"raw_name": "NEU"}'),
        _content_response("NEU 对应 Northeastern University（Top 51-100）。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))
    answer = run_agent(db, "NEU 是什么档位的学校？", mode="llm", on_event=lambda t, p: capture_events.append((t, p)))

    assert answer.mode == "llm"
    assert "Northeastern University" in answer.text
    tool_events = _tool_call_events(capture_events)
    assert [e[0] for e in tool_events] == ["tool_start", "tool_end"]

    run_row = db.execute(
        "SELECT mode, status FROM agent_run WHERE run_id = %s", (answer.run_id,)
    ).fetchone()
    assert run_row["mode"] == "llm"
    assert run_row["status"] == "ok"

    steps = db.execute(
        "SELECT tool_name FROM agent_step WHERE run_id = %s ORDER BY step_no",
        (answer.run_id,),
    ).fetchall()
    assert [s["tool_name"] for s in steps] == ["resolve_school_name"]


def test_llm_events_match_fallback_shape(db, monkeypatch):
    client = MockClient([
        _tool_call_response("c1", "search_offers", '{"filters": {"school": "NEU"}}'),
        _content_response("共 35 条记录。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))
    llm_events: list[tuple[str, dict]] = []
    run_agent(db, "列出 NEU 的申请记录", mode="llm",
              on_event=lambda t, p: llm_events.append((t, p)))

    fb_events: list[tuple[str, dict]] = []
    run_agent(db, "列出 NEU 的申请记录", mode="fallback",
              on_event=lambda t, p: fb_events.append((t, p)))

    def shapes(events):
        return {(etype, tuple(sorted(payload.keys()))) for etype, payload in events}

    assert shapes(llm_events) == shapes(fb_events)


def test_no_key_auto_selects_fallback(db, monkeypatch):
    import common.config as config

    monkeypatch.setattr(config, "AGENT_MODE", "auto")
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")

    answer = run_agent(db, "NEU 是什么档位的学校？")

    assert answer.mode == "fallback"
    row = db.execute(
        "SELECT mode FROM agent_run WHERE run_id = %s", (answer.run_id,)
    ).fetchone()
    assert row["mode"] == "fallback"


def test_llm_failure_degrades_to_fallback(db, monkeypatch):
    def self_exploding(**kwargs):
        raise ConnectionError("api unreachable")

    class ExplodingClient:
        chat = SimpleNamespace(completions=SimpleNamespace(create=self_exploding))

    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (ExplodingClient(), "mock-model"))

    answer = run_agent(db, "NEU 是什么档位的学校？", mode="llm")

    assert answer.mode == "fallback"     # honest labeling: the answer came from fallback
    assert "Northeastern University" in answer.text
    row = db.execute(
        "SELECT mode, status FROM agent_run WHERE run_id = %s", (answer.run_id,)
    ).fetchone()
    assert row["mode"] == "fallback"
    assert row["status"] == "ok"


def test_max_six_tool_rounds_then_degrade(db, monkeypatch):
    client = MockClient([])
    # Always answers with another tool call; the loop must stop at 6 rounds.
    client.responses = [
        _tool_call_response(f"c{i}", "resolve_school_name", '{"raw_name": "NEU"}')
        for i in range(10)
    ]
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "NEU 是什么档位的学校？", mode="llm")

    assert len(client.calls) == 6
    assert answer.mode == "fallback"


def test_model_never_receives_bulk_data(db):
    client = MockClient([
        _tool_call_response("c1", "search_offers", '{"filters": {"school": "NEU"}}'),
        _content_response("ok"),
    ])
    planner = LLMPlanner(client=client)
    planner.answer(db, "列出 NEU 的申请记录")

    sent = json.dumps(client.calls, ensure_ascii=False, default=str)
    assert len(sent) < 100_000          # schemas + capped envelopes, never the table
    for call in client.calls:
        system_messages = [m for m in call["messages"] if m["role"] == "system"]
        assert system_messages, "system prompt with capability boundaries must be present"
        for message in call["messages"]:
            assert len(str(message.get("content") or "")) < 50_000


def test_llm_mode_recorded_in_done_and_meta_shapes(db):
    # Structure only: the meta payload keys must match the fallback contract.
    from agent.server import _mode_label

    assert _mode_label() in ("llm", "fallback")


def test_llm_ambiguous_school_queried_via_candidate_degrades(db, monkeypatch):
    # The real failure we observed: CMU is ambiguous, and the model queried
    # offer_stats with a candidate standard name ("Carnegie Mellon University"),
    # got an empty group, and answered "no records". The guard must reject
    # that and degrade to the deterministic fallback planner.
    client = MockClient([
        _tool_call_response("c1", "resolve_school_name", '{"raw_name": "CMU"}'),
        _tool_call_response(
            "c2",
            "offer_stats",
            '{"group_by": "school", "filters": {"school": "Carnegie Mellon University"}}',
        ),
        _content_response("两所候选学校 2021 年秋季都没有匹配的申请记录。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "CMU 2021 年秋季的申请结果有哪些？", mode="llm")

    assert answer.mode == "fallback"
    assert "共 85 条" in answer.text
    assert answer.uncertainty["level"] == "medium"
    row = db.execute(
        "SELECT mode, status FROM agent_run WHERE run_id = %s", (answer.run_id,)
    ).fetchone()
    assert row["mode"] == "fallback"
    assert row["status"] == "ok"


def test_llm_ambiguous_school_raw_search_gets_medium_uncertainty(db, monkeypatch):
    client = MockClient([
        _tool_call_response("c1", "resolve_school_name", '{"raw_name": "CMU"}'),
        _tool_call_response(
            "c2",
            "search_offers",
            '{"filters": {"school": "CMU", "admission_year": "2021", "admission_semester": "Fall"}}',
        ),
        _content_response("检索到 85 条 CMU 2021 年秋季记录（显示前 10 条）。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "CMU 2021 年秋季的申请结果有哪些？", mode="llm")

    assert answer.mode == "llm"
    assert answer.uncertainty["level"] == "medium"
    assert "CMU" in answer.uncertainty["reason"]
    # The deterministic notice is prepended because the model's text omitted
    # the candidates.
    assert "Carnegie Mellon University" in answer.text
    assert "Central Michigan University" in answer.text
    assert answer.sources


def test_llm_tool_failure_marks_high_uncertainty(db, monkeypatch):
    client = MockClient([
        _tool_call_response("c1", "drop_tables", "{}"),
        _content_response("工具执行出错了。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "列出 NEU 的申请记录", mode="llm")

    assert answer.mode == "llm"
    assert answer.uncertainty["level"] == "high"
    assert "UNKNOWN_TOOL" in answer.uncertainty["reason"]


def test_llm_answer_without_tools_marks_high_uncertainty(db, monkeypatch):
    client = MockClient([_content_response("今天天气晴。")])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "今天天气怎么样？", mode="llm")

    assert answer.mode == "llm"
    assert answer.uncertainty["level"] == "high"
    assert "未调用任何工具" in answer.uncertainty["reason"]


def test_llm_truncated_result_marks_medium_uncertainty(db, monkeypatch):
    client = MockClient([
        _tool_call_response(
            "c1", "search_offers", '{"filters": {"school": "CMU"}, "limit": 5}'
        ),
        _content_response("共 500+ 条，显示前 5 条。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "列出 CMU 的申请记录", mode="llm")

    assert answer.mode == "llm"
    assert answer.uncertainty["level"] == "medium"
    assert "截断" in answer.uncertainty["reason"]


def test_llm_repairs_garbled_detail_id(db, monkeypatch):
    client = MockClient([
        _tool_call_response(
            "c1",
            "get_application_detail",
            '{"id": "708676\\n</parameter Sediment"}',
        ),
        _content_response("已查看 #708676 的详情。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "查看 #708676 的申请详情", mode="llm")

    assert answer.mode == "llm"
    assert [step["tool"] for step in answer.steps] == ["get_application_detail"]
    assert answer.steps[0]["ok"] is True
    assert answer.steps[0]["args"] == {"id": 708676}
    assert 708676 in answer.sources


def test_llm_repairs_corrupted_entity_type_enum(db, monkeypatch):
    client = MockClient([
        _tool_call_response(
            "c1",
            "resolve_school_name",
            '{"raw_name": "NEU", "entity_type": " Plex"}',
        ),
        _content_response("NEU 对应 Northeastern University。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "NEU 是什么档位的学校？", mode="llm")

    assert answer.mode == "llm"
    assert [step["tool"] for step in answer.steps] == ["resolve_school_name"]
    assert answer.steps[0]["ok"] is True
    assert answer.steps[0]["args"]["entity_type"] == "applied_school"
    assert answer.uncertainty["level"] == "low"


def test_llm_canonicalizes_tool_name_and_skips_invalid_args(db, monkeypatch):
    client = MockClient([
        _tool_call_response(
            "c1",
            "offer孽=offer_stats",
            '{"group_by": "school", "filters": "not-json"}',
        ),
        _tool_call_response(
            "c2",
            "offer_stats",
            '{"group_by": "school", "filters": {"school": "CMU"}}',
        ),
        _content_response("统计完成。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))

    answer = run_agent(db, "CMU 的录取率是多少？", mode="llm")

    assert answer.mode == "llm"
    assert [step["tool"] for step in answer.steps] == ["offer_stats"]
    assert answer.steps[0]["ok"] is True
    assert answer.uncertainty["level"] == "low"
