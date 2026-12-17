"""Run the 24-case agent evaluation and write machine + human readable results.

Usage:
    python -m db.bootstrap
    python -m data_backend.matching.build
    python -m agent.eval.run_eval                    # fallback planner
    python -m agent.eval.run_eval --mode llm         # LLM planner (needs a key)
    python -m agent.eval.run_eval --mode llm --passes 1

Fallback results go to results.json / results.md; LLM results go to
results_llm.json / results_llm.md so the two modes never overwrite each
other. Fallback runs every case twice by default (determinism check); LLM
runs once by default because real model calls cost time/tokens — pass
`--passes 2` to check LLM determinism as well. Results only count as
reproducible when all passes agree on tools, answer, sources, uncertainty,
step outcomes and the planner mode that actually produced the answer.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import psycopg

from agent.runner import run_agent
from common import config
from common.db import connect

CASES_PATH = Path(__file__).resolve().parent / "cases.json"
RESULTS_JSON = Path(__file__).resolve().parent / "results.json"
RESULTS_MD = Path(__file__).resolve().parent / "results.md"
RESULTS_LLM_JSON = Path(__file__).resolve().parent / "results_llm.json"
RESULTS_LLM_MD = Path(__file__).resolve().parent / "results_llm.md"

OUTPUTS = {
    "fallback": (RESULTS_JSON, RESULTS_MD),
    "llm": (RESULTS_LLM_JSON, RESULTS_LLM_MD),
}

FAILURE_SIMULATION = {
    "ok": False,
    "data": None,
    "retryable": True,
}


def load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))


def _failure_patches(simulation: dict, mode: str) -> ExitStack:
    """Patch call_tool in the planner module(s) used by this mode.

    For llm we patch both agent.llm_planner and agent.planner so a run that
    degrades to the deterministic planner still sees the injected failure.
    """
    stack = ExitStack()
    modules = []
    import agent.planner as planner_module

    modules.append(planner_module)
    if mode == "llm":
        import agent.llm_planner as llm_planner_module

        modules.append(llm_planner_module)

    for module in modules:
        real_call_tool = module.call_tool

        def fake_call_tool(inner_conn, name, args, _real=real_call_tool, _sim=simulation):
            if name == _sim["tool"]:
                return {
                    **FAILURE_SIMULATION,
                    "error_code": _sim["error_code"],
                    "message": _sim["message"],
                }
            return _real(inner_conn, name, args)

        stack.enter_context(patch.object(module, "call_tool", fake_call_tool))
    return stack


def run_case(conn: psycopg.Connection, case: dict, mode: str = "fallback") -> dict:
    simulation = case.get("simulate_failure")
    started = time.monotonic()
    try:
        with ExitStack() as stack:
            if simulation:
                stack.enter_context(_failure_patches(simulation, mode))
            answer = run_agent(conn, case["question"], mode=mode)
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
            "answer_mode": None,
            "latency_ms": int((time.monotonic() - started) * 1000),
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
        "answer_mode": answer.mode,
        "latency_ms": int((time.monotonic() - started) * 1000),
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
            "answer_mode": result.get("answer_mode"),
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


def normalize_for_match(text: str) -> str:
    """Make answer text comparable regardless of Markdown emphasis / case."""
    cleaned = (text or "").replace("*", "").replace("`", "")
    return " ".join(cleaned.split()).casefold()


def _matches_requirement(normalized_text: str, requirement) -> bool:
    if isinstance(requirement, (list, tuple)):
        return any(_matches_requirement(normalized_text, item) for item in requirement)
    return normalize_for_match(str(requirement)) in normalized_text


def _requirements_for(case: dict, mode: str) -> tuple[list, list]:
    if mode == "llm":
        must_include = case.get("llm_must_include", case.get("must_include", []))
        must_not_include = case.get("llm_must_not_include", case.get("must_not_include", []))
    else:
        must_include = case.get("must_include", [])
        must_not_include = case.get("must_not_include", [])
    return must_include, must_not_include


def _expected_uncertainty_for(case: dict, mode: str):
    if mode == "llm" and "llm_expect_uncertainty" in case:
        return case["llm_expect_uncertainty"]
    return case.get("expect_uncertainty")


def score_case(
    conn: psycopg.Connection, case: dict, result: dict, mode: str = "fallback"
) -> dict:
    text = result["text"]
    normalized_text = normalize_for_match(text)
    expected_tools = case["expected_tools"]
    tool_ok = result["tools"] == expected_tools
    must_include, must_not_include = _requirements_for(case, mode)
    includes_ok = all(_matches_requirement(normalized_text, req) for req in must_include)
    excludes_ok = not any(_matches_requirement(normalized_text, req) for req in must_not_include)
    expected_uncertainty = _expected_uncertainty_for(case, mode)
    if isinstance(expected_uncertainty, (list, tuple)):
        uncertainty_ok = result["uncertainty"] in expected_uncertainty
    else:
        uncertainty_ok = result["uncertainty"] == expected_uncertainty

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

    scored = {
        "id": case["id"],
        "category": case["category"],
        "question": case["question"],
        "tools": result["tools"],
        "expected_tools": expected_tools,
        "tool_selection": tool_ok,
        "must_include": must_include,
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
    if mode == "llm":
        # Extra fields only for the LLM report so the deterministic fallback
        # results.json stays byte-identical across reruns.
        scored["answer_mode"] = result.get("answer_mode")
        scored["latency_ms"] = result.get("latency_ms")
    return scored


def summarize(scored: list[dict], determinism: dict, mode: str = "fallback") -> dict:
    total = len(scored)
    source_cases = [row for row in scored if row["source_consistency"] is not None]
    failure_cases = [row for row in scored if row["failure_recovery"] is not None]
    metrics = {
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
    if mode == "llm":
        from collections import Counter

        latencies = [row["latency_ms"] for row in scored if row.get("latency_ms") is not None]
        metrics["mode_counts"] = dict(Counter(row.get("answer_mode") or "error" for row in scored))
        metrics["latency_ms_avg"] = round(statistics.mean(latencies), 1) if latencies else None
        metrics["latency_ms_p50"] = round(statistics.median(latencies), 1) if latencies else None
    return metrics


def write_markdown(
    metrics: dict,
    scored: list[dict],
    path: Path = RESULTS_MD,
    mode: str = "fallback",
    passes: int = 2,
) -> None:
    passes_label = "两遍" if passes == 2 else f" {passes} 遍"
    determinism = metrics["determinism"]
    if determinism["identical"] is None:
        determinism_label = f"未检查（仅跑 {passes} 遍）"
    elif determinism["identical"]:
        determinism_label = "两次运行完全一致"
    else:
        determinism_label = "不一致"
    lines = [
        "# Agent 评测结果",
        "",
        f"- 用例数：{metrics['cases']}（{mode} 模式，每例跑{passes_label}）",
        f"- 工具选择正确率：{metrics['tool_selection_accuracy']:.1%}",
        f"- 答案正确率：{metrics['answer_accuracy']:.1%}",
        f"- 来源一致率：{_pct(metrics['source_consistency'])}",
        f"- 幻觉率：{metrics['hallucination_rate']:.1%}",
        f"- 失败恢复率：{_pct(metrics['failure_recovery_rate'])}",
        f"- 不确定性标注正确率：{metrics['uncertainty_accuracy']:.1%}",
        f"- 确定性：{determinism_label}",
    ]
    if mode == "llm":
        counts = metrics.get("mode_counts", {})
        lines.append(f"- 实际产出模式：llm {counts.get('llm', 0)} / fallback {counts.get('fallback', 0)}")
        lines.append(
            f"- 时延：平均 {metrics.get('latency_ms_avg')} ms，p50 {metrics.get('latency_ms_p50')} ms"
        )
    if mode == "llm":
        answer_rule = (
            "- **答案正确**：归一化文本命中 `must_include`（LLM 使用 `llm_must_include` 及其同义备选）、"
            "`must_not_include` 不出现、不确定性等级落在 `llm_expect_uncertainty` / `expect_uncertainty` 允许范围内。"
        )
    else:
        answer_rule = "- **答案正确**：`must_include` 全部出现、`must_not_include` 全部不出现、不确定性等级符合预期。"
    lines += [
        "",
        "## 判定规则",
        "",
        "- **工具选择**：实际工具序列与 `expected_tools` 完全一致。",
        answer_rule,
        "- **来源一致**：声明需要来源的用例必须返回非空来源，且每个 id 都存在于申请记录中（指定 id 的用例必须包含它）。",
        "- **幻觉**：出现任一 `must_not_include` 字符串，或越界问题调用了工具。",
        "- **失败恢复**：模拟工具失败的用例不抛异常、有答案、对应工具步骤 `ok=false` 且错误码匹配、不确定性为 medium/high。",
    ]
    if mode == "llm":
        lines.append(
            "- **失败注入（llm）**：同时 patch `agent.llm_planner.call_tool` 与 `agent.planner.call_tool`，"
            "覆盖降级 fallback 的路径。"
        )
        lines.append(
            "- **实际产出模式**：模型/守卫降级时 `mode` 会如实标注为 `fallback`，该用例仍按实际答案评分。"
        )
    lines += [
        "",
        "## 失败用例",
        "",
    ]
    failed = [r for r in scored if not (r["answer_correct"] and r["tool_selection"])]
    if not failed:
        lines.append("无。")
    else:
        if mode == "llm":
            lines.append("| 用例 | 问题 | 工具 | 失败项 | 模式 | 回答摘要 |")
            lines.append("| --- | --- | --- | --- | --- | --- |")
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
            if mode == "llm":
                lines.append(
                    f"| {row['id']} | {_escape(row['question'])} | {', '.join(row['tools']) or '—'} "
                    f"| {'、'.join(reasons)} | {row.get('answer_mode') or '—'} | {_escape(row['text'][:90])} |"
                )
            else:
                lines.append(
                    f"| {row['id']} | {_escape(row['question'])} | {', '.join(row['tools']) or '—'} "
                    f"| {'、'.join(reasons)} | {_escape(row['text'][:90])} |"
                )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _pct(value: float | None) -> str:
    return "不适用" if value is None else f"{value:.1%}"


def _escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("fallback", "llm"),
        default="fallback",
        help="planner mode to evaluate (default: fallback)",
    )
    parser.add_argument(
        "--passes",
        type=int,
        default=None,
        help=(
            "number of passes per case for determinism checking "
            "(default: 2 for fallback, 1 for llm)"
        ),
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=1,
        help=(
            "parallel cases for --mode llm (default: 1; failure-injection "
            "cases still run sequentially)"
        ),
    )
    parser.add_argument(
        "--rescore",
        type=Path,
        default=None,
        help=(
            "re-score a saved results JSON with the current case assertions "
            "without calling the model (writes results[_llm].json/md)"
        ),
    )
    return parser.parse_args(argv)


def _rescore(path: Path) -> int:
    """Re-apply scoring to saved outputs (e.g. after assertion changes)."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    mode = saved.get("mode", "fallback")
    case_defs = {case["id"]: case for case in load_cases()}
    raw_keys = (
        "tools",
        "text",
        "sources",
        "uncertainty",
        "steps",
        "error",
        "answer_mode",
        "latency_ms",
    )
    with connect() as conn:
        scored = []
        for row in saved["cases"]:
            case = case_defs.get(row["id"])
            if case is None:
                print(f"unknown case id in saved results: {row['id']!r}", file=sys.stderr)
                return 2
            raw = {key: row.get(key) for key in raw_keys}
            scored.append(score_case(conn, case, raw, mode=mode))

    determinism = (
        saved.get("metrics", {}).get("determinism")
        or {"identical": None, "differences": [], "passes": 1}
    )
    passes = saved.get("passes", 2 if mode == "fallback" else 1)
    metrics = summarize(scored, determinism, mode=mode)

    out_json, out_md = OUTPUTS[mode]
    payload = {"mode": mode}
    if mode == "llm":
        payload["passes"] = passes
    payload["metrics"] = metrics
    payload["cases"] = scored
    out_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_markdown(metrics, scored, path=out_md, mode=mode, passes=passes)

    print(f"rescored {metrics['cases']} cases (mode={mode}) from {path.name}")
    print(f"tool selection accuracy: {metrics['tool_selection_accuracy']:.1%}")
    print(f"answer accuracy:         {metrics['answer_accuracy']:.1%}")
    print(f"uncertainty accuracy:    {metrics['uncertainty_accuracy']:.1%}")
    print(f"wrote {out_json.name} and {out_md.name}")
    return 0


def _run_case_isolated(case: dict, mode: str) -> dict:
    """Run one case on its own connection (used for concurrent LLM cases)."""
    conn = connect()
    try:
        result = run_case(conn, case, mode=mode)
        conn.commit()
        return result
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.rescore is not None:
        return _rescore(args.rescore)
    mode = args.mode
    passes = args.passes if args.passes is not None else (2 if mode == "fallback" else 1)
    concurrency = args.concurrency
    if passes < 1:
        print("--passes must be >= 1", file=sys.stderr)
        return 2
    if concurrency < 1:
        print("--concurrency must be >= 1", file=sys.stderr)
        return 2
    if mode == "llm" and not config.OPENAI_API_KEY:
        print(
            "--mode llm requires OPENAI_API_KEY (set it in .env or the environment).",
            file=sys.stderr,
        )
        return 2

    out_json, out_md = OUTPUTS[mode]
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

        pass_runs = []
        if mode == "llm" and concurrency > 1:
            from concurrent.futures import ThreadPoolExecutor

            tasks = [
                (pass_no, index, case)
                for pass_no in range(passes)
                for index, case in enumerate(cases)
                if not case.get("simulate_failure")
            ]
            results_by_slot: dict[tuple[int, int], dict] = {}
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                for (pass_no, index, _), result in zip(
                    tasks, pool.map(lambda t: _run_case_isolated(t[2], mode), tasks)
                ):
                    results_by_slot[(pass_no, index)] = result
            # Failure injection patches module-level call_tool, so run those
            # cases sequentially after the pool is closed to avoid touching
            # other in-flight cases.
            for pass_no in range(passes):
                for index, case in enumerate(cases):
                    if case.get("simulate_failure"):
                        results_by_slot[(pass_no, index)] = _run_case_isolated(case, mode)
            for pass_no in range(passes):
                pass_runs.append([results_by_slot[(pass_no, i)] for i in range(len(cases))])
        else:
            for _ in range(passes):
                pass_runs.append([run_case(conn, case, mode=mode) for case in cases])
        first_pass = pass_runs[0]
        scored = [
            score_case(conn, case, result, mode=mode)
            for case, result in zip(cases, first_pass)
        ]

    if passes >= 2:
        differences = [
            one["id"]
            for later in pass_runs[1:]
            for one, two in zip(pass_runs[0], later)
            if signature(one) != signature(two)
        ]
        differences = list(dict.fromkeys(differences))
        determinism = {"identical": not differences, "differences": differences}
    else:
        determinism = {"identical": None, "differences": [], "passes": 1}
    metrics = summarize(scored, determinism, mode=mode)

    payload = {"mode": mode}
    if mode == "llm":
        payload["passes"] = passes
    payload["metrics"] = metrics
    payload["cases"] = scored
    out_json.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_markdown(metrics, scored, path=out_md, mode=mode, passes=passes)

    print(f"cases: {metrics['cases']} (mode={mode}, passes={passes})")
    print(f"tool selection accuracy: {metrics['tool_selection_accuracy']:.1%}")
    print(f"answer accuracy:         {metrics['answer_accuracy']:.1%}")
    print(f"source consistency:      {_pct(metrics['source_consistency'])}")
    print(f"hallucination rate:      {metrics['hallucination_rate']:.1%}")
    print(f"failure recovery rate:   {_pct(metrics['failure_recovery_rate'])}")
    if mode == "llm":
        print(f"answer modes:            {metrics['mode_counts']}")
        print(
            f"latency ms avg/p50:      {metrics['latency_ms_avg']} / {metrics['latency_ms_p50']}"
        )
    if determinism["identical"] is None:
        print(f"determinism:             skipped (passes={passes})")
    else:
        print(
            "determinism:             "
            f"{'OK' if determinism['identical'] else determinism['differences']}"
        )
    print(f"wrote {out_json.name} and {out_md.name}")

    return 0 if determinism["identical"] is not False else 1


if __name__ == "__main__":
    raise SystemExit(main())
