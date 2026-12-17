"""Evaluation harness tests: LLM mode plumbing, failure injection, outputs."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from agent.eval import run_eval
from agent.llm_planner import LLMPlanner
from agent.planner import AgentAnswer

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

    def _create(self, **kwargs):
        if not self.responses:
            raise AssertionError("mock ran out of scripted responses")
        return self.responses.pop(0)


def test_llm_eval_injects_failure_through_llm_planner(db, monkeypatch):
    client = MockClient([
        _tool_call_response("c1", "search_offers", '{"filters": {"school": "NEU"}}'),
        _content_response("检索工具出错，无法给出结果。"),
    ])
    monkeypatch.setattr(LLMPlanner, "_default_client", lambda self: (client, "mock-model"))
    case = {
        "id": "F1",
        "category": "工具失败",
        "question": "列出 NEU 的申请记录",
        "expected_tools": ["search_offers"],
        "must_include": ["出错"],
        "must_not_include": [],
        "expect_uncertainty": "high",
        "expect_sources": False,
        "simulate_failure": {
            "tool": "search_offers",
            "error_code": "TOOL_TIMEOUT",
            "message": "tool timed out",
        },
    }

    result = run_eval.run_case(db, case, mode="llm")

    assert result["answer_mode"] == "llm"
    assert result["tools"] == ["search_offers"]
    assert result["steps"] == [
        {"tool": "search_offers", "ok": False, "error_code": "TOOL_TIMEOUT"}
    ]
    assert result["uncertainty"] == "high"
    assert result["latency_ms"] is not None

    scored = run_eval.score_case(db, case, result, mode="llm")
    assert scored["failure_recovery"] is True
    assert scored["answer_correct"] is True
    assert scored["answer_mode"] == "llm"
    assert scored["latency_ms"] == result["latency_ms"]


def test_llm_mode_writes_separate_results_and_mode_counts(db, tmp_path, monkeypatch):
    # The session fixture builds school_mapping on its own connection; commit
    # so main()'s separate connection can see the mapping rows.
    db.commit()
    json_path = tmp_path / "results_llm.json"
    md_path = tmp_path / "results_llm.md"
    monkeypatch.setitem(run_eval.OUTPUTS, "llm", (json_path, md_path))
    monkeypatch.setattr(run_eval.config, "OPENAI_API_KEY", "test-key")

    def fake_answer(self, conn, question, on_event=None):
        return AgentAnswer(
            question=question,
            mode="llm",
            text="stub 回答",
            sources=[],
            uncertainty={"level": "low", "reason": ""},
            steps=[],
        )

    monkeypatch.setattr(LLMPlanner, "answer", fake_answer)

    assert run_eval.main(["--mode", "llm", "--concurrency", "2"]) == 0

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["mode"] == "llm"
    assert data["passes"] == 1
    assert data["metrics"]["cases"] == 24
    assert data["metrics"]["mode_counts"] == {"llm": 24}
    assert data["metrics"]["determinism"]["identical"] is None
    assert len(data["cases"]) == 24
    assert all(case["answer_mode"] == "llm" for case in data["cases"])
    assert all(case["latency_ms"] is not None for case in data["cases"])
    assert "llm 模式" in md_path.read_text(encoding="utf-8")


def test_llm_mode_requires_api_key(monkeypatch, capsys):
    monkeypatch.setattr(run_eval.config, "OPENAI_API_KEY", "")

    assert run_eval.main(["--mode", "llm"]) == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().err


def test_semantic_scoring_normalizes_markdown_and_alternatives(db):
    case = {
        "id": "X",
        "category": "查询",
        "question": "q",
        "expected_tools": ["resolve_school_name"],
        "must_include": ["共 18 条"],
        "must_not_include": [],
        "expect_uncertainty": "low",
        "expect_sources": False,
    }
    result = {
        "tools": ["resolve_school_name"],
        "text": "已找到，共 **18 条**（未截断）",
        "sources": [],
        "uncertainty": "low",
        "steps": [{"tool": "resolve_school_name", "ok": True, "error_code": None}],
        "error": None,
        "answer_mode": "llm",
        "latency_ms": 10,
    }

    scored = run_eval.score_case(db, case, result, mode="llm")

    assert scored["must_include_ok"] is True
    assert scored["answer_correct"] is True

    ambiguous_case = {
        **case,
        "must_include": ["未替你选择"],
        "llm_must_include": [
            "Carnegie Mellon University",
            ["未替你选择", "没有替你"],
        ],
    }
    ambiguous_result = {
        **result,
        "text": "「CMU」可能指多所学校：Carnegie Mellon University、Central Michigan University。没有替你在两者之间做选择。",
        "uncertainty": "medium",
    }
    ambiguous_case["expect_uncertainty"] = "medium"

    scored = run_eval.score_case(db, ambiguous_case, ambiguous_result, mode="llm")
    assert scored["must_include_ok"] is True
    assert scored["answer_correct"] is True


def test_rescore_reuses_saved_outputs_with_current_assertions(db, tmp_path, monkeypatch):
    saved_path = tmp_path / "saved_llm.json"
    saved = {
        "mode": "llm",
        "passes": 1,
        "metrics": {"determinism": {"identical": None, "differences": [], "passes": 1}},
        "cases": [
            {
                "id": "M2",
                "tools": ["resolve_school_name"],
                "text": "「CMU」可能指多所学校：Carnegie Mellon University、Central Michigan University。没有替你在两者之间做选择。",
                "sources": [],
                "uncertainty": "medium",
                "steps": [{"tool": "resolve_school_name", "ok": True, "error_code": None}],
                "error": None,
                "answer_mode": "llm",
                "latency_ms": 12,
            }
        ],
    }
    saved_path.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")
    out_json = tmp_path / "rescored.json"
    out_md = tmp_path / "rescored.md"
    monkeypatch.setitem(run_eval.OUTPUTS, "llm", (out_json, out_md))
    monkeypatch.setattr(run_eval.config, "OPENAI_API_KEY", "")

    assert run_eval.main(["--rescore", str(saved_path)]) == 0

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["mode"] == "llm"
    assert data["passes"] == 1
    assert data["metrics"]["cases"] == 1
    assert data["metrics"]["tool_selection_accuracy"] == 1.0
    assert data["metrics"]["answer_accuracy"] == 1.0
    assert data["metrics"]["uncertainty_accuracy"] == 1.0
    assert data["cases"][0]["must_include"] == [
        "Carnegie Mellon University",
        "Central Michigan University",
        ["未替你选择", "没有替你", "没有为您选择", "不替你选择"],
    ]
    assert out_md.exists()
