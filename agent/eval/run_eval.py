"""Run the 24-case agent evaluation and write machine + human readable results.

Usage:
    python -m db.bootstrap
    python -m data_backend.matching.build
    python -m agent.eval.run_eval

Every case runs twice; results are only considered reproducible when the two
passes agree on tools, answer, sources, uncertainty and step outcomes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import psycopg

from agent.runner import run_agent
from common.db import connect

CASES_PATH = Path(__file__).resolve().parent / "cases.json"
RESULTS_JSON = Path(__file__).resolve().parent / "results.json"
RESULTS_MD = Path(__file__).resolve().parent / "results.md"

FAILURE_SIMULATION = {
    "ok": False,
    "data": None,
    "retryable": True,
}


def load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))


def run_case(conn: psycopg.Connection, case: dict) -> dict:
    simulation = case.get("simulate_failure")
    try:
        if simulation:
            import agent.planner as planner_module

            real_call_tool = planner_module.call_tool

            def fake_call_tool(inner_conn, name, args):
                if name == simulation["tool"]:
                    return {
                        **FAILURE_SIMULATION,
                        "error_code": simulation["error_code"],
                        "message": simulation["message"],
                    }
                return real_call_tool(inner_conn, name, args)

            with patch.object(planner_module, "call_tool", fake_call_tool):
                answer = run_agent(conn, case["question"], mode="fallback")
        else:
            answer = run_agent(conn, case["question"], mode="fallback")
    except Exception as error:  # noqa: BLE001 - a crash is itself a result
        return {
            "id": case["id"],
            "category": case["category"],
            "question": case["question"],
            "error": f"{type(error).__name__}: {error}",
            "tools": [],
            "text": "",
            "sources": [],
            "uncertainty": None,
            "steps": [],
        }

    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "error": None,
        "tools": [step["tool"] for step in answer.steps],
        "text": answer.text,
        "sources": list(answer.sources),
        "uncertainty": answer.uncertainty["level"],
        "steps": [
            {"tool": step["tool"], "ok": step["ok"], "error_code": step["error_code"]}
            for step in answer.steps
        ],
    }


def signature(result: dict) -> str:
    return json.dumps(
        {
            "tools": result["tools"],
            "text": result["text"],
            "sources": result["sources"],
            "uncertainty": result["uncertainty"],
            "steps": result["steps"],
            "error": result["error"],
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def source_ids_exist(conn: psycopg.Connection, ids: list[int]) -> bool:
    if not ids:
        return False
    rows = conn.execute(
        "SELECT count(*) AS n FROM applications WHERE id = ANY(%s)", (ids,)
    ).fetchone()
    return rows["n"] == len(set(ids))


def score_case(conn: psycopg.Connection, case: dict, result: dict) -> dict:
    text = result["text"]
    expected_tools = case["expected_tools"]
    tool_ok = result["tools"] == expected_tools
    includes_ok = all(token in text for token in case.get("must_include", []))
    excludes_ok = not any(token in text for token in case.get("must_not_include", []))
    uncertainty_ok = result["uncertainty"] == case.get("expect_uncertainty")

    source_ok = None
    if case.get("expect_sources"):
        expected_sources = case.get("expected_sources")
        source_ok = (
            source_ids_exist(conn, result["sources"])
            and (expected_sources is None or all(sid in result["sources"] for sid in expected_sources))
        )

    hallucinated = (not excludes_ok) or (
        case["category"] == "越界" and bool(result["tools"])
    )

    recovery_ok = None
    simulation = case.get("simulate_failure")
    if simulation:
        failed_step = any(
            step["tool"] == simulation["tool"]
            and step["ok"] is False
            and step["error_code"] == simulation["error_code"]
            for step in result["steps"]
        )
        recovery_ok = (
            result["error"] is None
            and bool(result["text"])
            and failed_step
            and result["uncertainty"] in ("medium", "high")
        )

    return {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "tools": result["tools"],
        "expected_tools": expected_tools,
        "tool_selection": tool_ok,
        "must_include": case.get("must_include", []),
        "must_include_ok": includes_ok,
        "must_not_include_ok": excludes_ok,
        "uncertainty": result["uncertainty"],
        "uncertainty_ok": uncertainty_ok,
        "answer_correct": includes_ok and excludes_ok and uncertainty_ok,
        "sources": result["sources"],
        "source_consistency": source_ok,
        "hallucinated": hallucinated,
        "failure_recovery": recovery_ok,
        "error": result["error"],
        "text": text,
        "steps": result["steps"],
    }


def summarize(scored: list[dict], determinism: dict) -> dict:
    total = len(scored)
    source_cases = [row for row in scored if row["source_consistency"] is not None]
    failure_cases = [row for row in scored if row["failure_recovery"] is not None]
    return {
        "cases": total,
        "tool_selection_accuracy": sum(r["tool_selection"] for r in scored) / total,
        "answer_accuracy": sum(r["answer_correct"] for r in scored) / total,
        "source_consistency": (
            sum(r["source_consistency"] for r in source_cases) / len(source_cases)
            if source_cases else None
        ),
        "hallucination_rate": sum(r["hallucinated"] for r in scored) / total,
        "failure_recovery_rate": (
            sum(r["failure_recovery"] for r in failure_cases) / len(failure_cases)
            if failure_cases else None
        ),
        "uncertainty_accuracy": sum(r["uncertainty_ok"] for r in scored) / total,
        "determinism": determinism,
    }


def write_markdown(metrics: dict, scored: list[dict]) -> None:
    lines = [
        "# Agent 评测结果",
        "",
        f"- 用例数：{metrics['cases']}（fallback 模式，每例跑两遍）",
        f"- 工具选择正确率：{metrics['tool_selection_accuracy']:.1%}",
        f"- 答案正确率：{metrics['answer_accuracy']:.1%}",
        f"- 来源一致率：{_pct(metrics['source_consistency'])}",
        f"- 幻觉率：{metrics['hallucination_rate']:.1%}",
        f"- 失败恢复率：{_pct(metrics['failure_recovery_rate'])}",
        f"- 不确定性标注正确率：{metrics['uncertainty_accuracy']:.1%}",
        f"- 确定性：{'两次运行完全一致' if metrics['determinism']['identical'] else '不一致'}",
        "",
        "## 判定规则",
        "",
        "- **工具选择**：实际工具序列与 `expected_tools` 完全一致。",
        "- **答案正确**：`must_include` 全部出现、`must_not_include` 全部不出现、不确定性等级符合预期。",
        "- **来源一致**：声明需要来源的用例必须返回非空来源，且每个 id 都存在于申请记录中（指定 id 的用例必须包含它）。",
        "- **幻觉**：出现任一 `must_not_include` 字符串，或越界问题调用了工具。",
        "- **失败恢复**：模拟工具失败的用例不抛异常、有答案、对应工具步骤 `ok=false` 且错误码匹配、不确定性为 medium/high。",
        "",
        "## 失败用例",
        "",
    ]
    failed = [r for r in scored if not (r["answer_correct"] and r["tool_selection"])]
    if not failed:
        lines.append("无。")
    else:
        lines.append("| 用例 | 问题 | 工具 | 失败项 | 回答摘要 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in failed:
            reasons = []
            if not row["tool_selection"]:
                reasons.append("工具选择")
            if not row["answer_correct"]:
                reasons.append("答案")
            if row["hallucinated"]:
                reasons.append("幻觉")
            lines.append(
                f"| {row['id']} | {_escape(row['question'])} | {', '.join(row['tools']) or '—'} "
                f"| {'、'.join(reasons)} | {_escape(row['text'][:90])} |"
            )
    RESULTS_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _pct(value: float | None) -> str:
    return "不适用" if value is None else f"{value:.1%}"


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def main() -> int:
    cases = load_cases()
    with connect() as conn:
        mapping_rows = conn.execute("SELECT count(*) AS n FROM school_mapping").fetchone()["n"]
        if mapping_rows == 0:
            print(
                "school_mapping is empty. Run: python -m db.bootstrap && "
                "python -m data_backend.matching.build",
                file=sys.stderr,
            )
            return 2

        first_pass = [run_case(conn, case) for case in cases]
        second_pass = [run_case(conn, case) for case in cases]
        scored = [score_case(conn, case, result) for case, result in zip(cases, first_pass)]

    differences = [
        one["id"]
        for one, two in zip(first_pass, second_pass)
        if signature(one) != signature(two)
    ]
    determinism = {"identical": not differences, "differences": differences}
    metrics = summarize(scored, determinism)

    RESULTS_JSON.write_text(
        json.dumps(
            {
                "mode": "fallback",
                "metrics": metrics,
                "cases": scored,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    write_markdown(metrics, scored)

    print(f"cases: {metrics['cases']}")
    print(f"tool selection accuracy: {metrics['tool_selection_accuracy']:.1%}")
    print(f"answer accuracy:         {metrics['answer_accuracy']:.1%}")
    print(f"source consistency:      {_pct(metrics['source_consistency'])}")
    print(f"hallucination rate:      {metrics['hallucination_rate']:.1%}")
    print(f"failure recovery rate:   {_pct(metrics['failure_recovery_rate'])}")
    print(f"determinism:             {'OK' if determinism['identical'] else differences}")
    print(f"wrote {RESULTS_JSON.name} and {RESULTS_MD.name}")

    return 0 if determinism["identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
