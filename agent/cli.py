"""CLI entry: answer a question, print the answer, sources and tool trace.

Usage:
    python -m agent.cli "NEU 是什么档位的学校？"
    python -m agent.cli "CMU 2021 年秋季的申请结果有哪些？"
"""

from __future__ import annotations

import argparse
import sys

# Windows consoles may default to GBK; the agent speaks Chinese + symbols.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from common.db import connect
from agent.runner import run_agent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question", help="natural-language question about the data")
    args = parser.parse_args(argv)

    with connect() as conn:
        answer = run_agent(conn, args.question)

    print("答案：")
    print(answer.text)
    print()
    print(f"不确定性：{answer.uncertainty['level']}" + (f"（{answer.uncertainty['reason']}）" if answer.uncertainty["reason"] else ""))
    if answer.sources:
        print(f"来源：申请记录 {', '.join('#' + str(i) for i in answer.sources)}")
    print(f"模式：{answer.mode}    run_id: {answer.run_id}")
    if answer.steps:
        print("工具轨迹：")
        for no, step in enumerate(answer.steps, start=1):
            flag = "ok" if step["ok"] else f"FAILED({step['error_code']})"
            extra = f" {step['row_count']}行" if step["row_count"] is not None else ""
            print(f"  #{no} {step['tool']} {flag} {step['duration_ms']}ms{extra} -> {step['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
