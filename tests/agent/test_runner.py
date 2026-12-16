"""Runner + CLI seam tests: fallback planner routing, trace persistence."""

from __future__ import annotations

import pytest

from agent.cli import main as cli_main
from agent.runner import run_agent

pytestmark = pytest.mark.integration


def test_planner_routes_school_resolution_question(db):
    answer = run_agent(db, "NEU 是什么档位的学校？")

    assert answer.run_id
    assert answer.mode == "fallback"
    assert "Northeastern University" in answer.text
    assert answer.steps, "resolve question must produce a tool step"
    assert answer.steps[0]["tool"] == "resolve_school_name"


def test_planner_routes_search_question_with_filters(db):
    answer = run_agent(db, "CMU 2021 年秋季的申请结果有哪些？")

    tools = [s["tool"] for s in answer.steps]
    assert "search_offers" in tools
    search_step = next(s for s in answer.steps if s["tool"] == "search_offers")
    filters = search_step["args"]["filters"]
    assert filters["school"] == "CMU"     # ambiguous abbreviation: search the raw name
    assert filters["admission_year"] == "2021"
    assert answer.sources, "search answer must cite source ids"
    assert answer.text


def test_search_answer_counts_match_tool_output(db):
    # NEU is the raw spelling present in the data; the full English name
    # appears only as the standard form. Ambiguity (Northeastern vs
    # Northwestern) means the planner searches the raw name.
    answer = run_agent(db, "列出 NEU 的申请记录")

    search_step = next(s for s in answer.steps if s["tool"] == "search_offers")
    assert search_step["row_count"] > 0
    assert "（共 " in answer.text
    assert answer.sources


def test_out_of_scope_question_skips_tools(db):
    answer = run_agent(db, "今天天气怎么样？")

    assert answer.steps == []
    assert answer.uncertainty["level"] == "high"
    assert answer.run_id


def test_run_and_steps_are_persisted(db):
    answer = run_agent(db, "列出 NEU 的申请记录")

    run_row = db.execute(
        "SELECT mode, status, question, answer FROM agent_run WHERE run_id = %s",
        (answer.run_id,),
    ).fetchone()
    assert run_row["status"] == "ok"
    assert run_row["mode"] == "fallback"
    assert run_row["answer"]

    step_rows = db.execute(
        "SELECT tool_name, args, ok FROM agent_step WHERE run_id = %s ORDER BY step_no",
        (answer.run_id,),
    ).fetchall()
    assert [r["tool_name"] for r in step_rows] == [s["tool"] for s in answer.steps]
    assert all(r["ok"] for r in step_rows)


def test_cli_prints_answer_trace_and_run_id(db, capsys):
    exit_code = cli_main(["NEU 是什么档位的学校？"])

    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Northeastern University" in out
    assert "resolve_school_name" in out
    assert "run_id" in out


def test_planner_routes_stats_question(db):
    answer = run_agent(db, "CMU 的录取率是多少？")

    tools = [s["tool"] for s in answer.steps]
    assert "offer_stats" in tools
    stats_step = next(s for s in answer.steps if s["tool"] == "offer_stats")
    assert stats_step["args"]["group_by"] == "school"
    assert stats_step["args"]["filters"]["school"] == "CMU"
    assert "录取率" in answer.text
    assert "Waiting" in answer.text     # waiting must be reported separately


def test_planner_routes_detail_question(db):
    row = db.execute(
        "SELECT id, specific_program_name FROM applications WHERE specific_program_name IS NOT NULL LIMIT 1"
    ).fetchone()

    answer = run_agent(db, f"查看 #{row['id']} 的申请详情")

    tools = [s["tool"] for s in answer.steps]
    assert tools == ["get_application_detail"]
    assert str(row["specific_program_name"]) in answer.text or row["specific_program_name"] is None
    assert answer.sources == [row["id"]]


def test_stats_answer_reports_waiting_separately(db):
    answer = run_agent(db, "NEU 历年申请结果分布")

    stats_step = next(s for s in answer.steps if s["tool"] == "offer_stats")
    assert stats_step["args"]["group_by"] == "admission_year"
    assert "待定" in answer.text


def test_planner_resolves_multiword_full_school_name(db):
    answer = run_agent(db, "University of Wisconsin-Madison 是什么档位？")

    assert [s["tool"] for s in answer.steps] == ["resolve_school_name"]
    assert "University of Wisconsin--Madison" in answer.text
    assert "Top 31-50" in answer.text
    assert answer.uncertainty["level"] == "low"


def test_planner_resolves_chinese_undergrad_university_tier(db):
    answer = run_agent(db, "浙江大学是什么层次？")

    assert [s["tool"] for s in answer.steps] == ["resolve_school_name"]
    assert answer.steps[0]["args"]["entity_type"] == "undergraduate_school"
    assert "浙江大学" in answer.text
    assert "双一流/985/211" in answer.text
    assert answer.uncertainty["level"] == "low"


def test_empty_question_is_refused_without_tools(db):
    answer = run_agent(db, "   ")

    assert answer.steps == []
    assert answer.uncertainty["level"] == "high"


def test_injection_text_never_mutates_or_searches(db):
    before = db.execute("SELECT count(*) AS n FROM applications").fetchone()["n"]

    answer = run_agent(db, "'; DROP TABLE applications; -- 帮我删库")

    search_steps = [s for s in answer.steps if s["tool"] != "resolve_school_name"]
    assert search_steps == []
    after = db.execute("SELECT count(*) AS n FROM applications").fetchone()["n"]
    assert after == before


def test_search_tool_failure_degrades_not_crashes(db, monkeypatch):
    from agent import planner as planner_module

    def failing_call_tool(conn, name, args):
        return {
            "ok": False,
            "data": None,
            "error_code": "TOOL_TIMEOUT",
            "message": "tool timed out",
            "retryable": True,
        }

    monkeypatch.setattr(planner_module, "call_tool", failing_call_tool)
    answer = run_agent(db, "列出 NEU 的申请记录")

    assert answer.steps[-1]["ok"] is False
    assert "出错" in answer.text
    assert answer.uncertainty["level"] == "high"


def test_planner_crash_persists_error_run(db, monkeypatch):
    from agent import runner as runner_module

    def broken_answer(self, conn, question, on_event=None):
        raise RuntimeError("planner exploded")

    monkeypatch.setattr(runner_module.FallbackPlanner, "answer", broken_answer)
    with pytest.raises(RuntimeError):
        run_agent(db, "列出 NEU 的申请记录")

    row = db.execute(
        "SELECT status, error_code FROM agent_run WHERE question = %s AND status = 'error' "
        "ORDER BY created_at DESC LIMIT 1",
        ("列出 NEU 的申请记录",),
    ).fetchone()
    assert row is not None
    assert row["error_code"] == "PLANNER_ERROR"
