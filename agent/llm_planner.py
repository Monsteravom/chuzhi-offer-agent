"""LLM tool-calling planner (OpenAI-compatible API, temperature 0).

The model sees tool schemas and capped tool envelopes only — never the raw
table (ADR-0002). Any model/API failure raises LLMPlannerError; the runner
then degrades to the deterministic planner and relabels the run, so the
recorded mode always names whoever produced the answer.
"""

from __future__ import annotations

import json

from agent.planner import AgentAnswer
from agent.tools import TOOLS, call_tool

MAX_TOOL_ROUNDS = 6
MAX_TOOL_ROUNDS_EXCEEDED = "MAX_TOOL_ROUNDS_EXCEEDED"

SYSTEM_PROMPT = """你是留学申请数据的问答助手，只能通过调用工具回答问题。

数据说明：
- application_details：9,191 条 2013–2025 年的美国研究生申请结果记录（20 个字段）。
- application_result 只有五类：AD无奖、AD小奖、Offer、Reject、Waiting。
- Waiting（待定）不是失败；offer_stats 已把它单列且不计入录取率分母。
- school_mapping 提供"原始校名 → 标准校名/档位"的解析；缩写可能有歧义（如 CMU、OSU），
  解析器会以 needs_review 标注，你必须如实转述歧义，不得替用户挑选。

规则：
1. 只依据工具返回的数据回答；工具没给你的数字，一个也不要编。
2. 工具结果有行数上限与截断标记；如被截断要向用户说明。
3. 与留学申请数据无关的问题：直接说明你的能力范围，不调用工具。
4. 引用具体记录时给出记录 id（#编号）。
5. 用中文回答。"""


class LLMPlannerError(RuntimeError):
    """Model or API failure; the runner degrades to the fallback planner."""


class LLMPlanner:
    def __init__(self, client=None):
        self._client = client

    def _default_client(self):
        from common.config import OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL

        if not OPENAI_API_KEY:
            raise LLMPlannerError("no OPENAI_API_KEY configured")
        from openai import OpenAI

        return OpenAI(api_key=OPENAI_API_KEY, base_url=OPENAI_BASE_URL), OPENAI_MODEL

    def _resolve_client(self):
        if self._client is not None:
            return self._client, "mock-model"
        return self._default_client()

    def _tool_schemas(self) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": entry["description"],
                    "parameters": entry["schema"],
                },
            }
            for name, entry in TOOLS.items()
        ]

    def answer(self, conn, question: str, on_event=None) -> AgentAnswer:
        client, model = self._resolve_client()

        def emit(event_type: str, payload: dict) -> None:
            if on_event:
                on_event(event_type, payload)

        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
        steps: list[dict] = []
        source_ids: list[int] = []

        for _ in range(MAX_TOOL_ROUNDS):
            try:
                response = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    tools=self._tool_schemas(),
                    temperature=0,
                )
            except Exception as error:  # noqa: BLE001 - any SDK/network failure degrades
                raise LLMPlannerError(f"model call failed: {error}") from error

            message = response.choices[0].message
            tool_calls = message.tool_calls
            if not tool_calls:
                text = (message.content or "").strip()
                if not text:
                    raise LLMPlannerError("model returned an empty answer")
                return AgentAnswer(
                    question=question,
                    mode="llm",
                    text=text,
                    sources=source_ids,
                    uncertainty={"level": "low", "reason": ""},
                    steps=steps,
                )

            messages.append({
                "role": "assistant",
                "content": message.content,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    }
                    for call in tool_calls
                ],
            })

            for call in tool_calls:
                name = call.function.name
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                emit("tool_start", {"tool": name, "args": args})
                result = call_tool(conn, name, args if isinstance(args, dict) else {})
                step = {
                    "tool": name,
                    "args": args,
                    "ok": bool(result.get("ok")),
                    "duration_ms": None,
                    "row_count": (
                        len(result["data"].get("rows", []))
                        if result.get("ok") and isinstance(result.get("data"), dict)
                        and isinstance(result["data"].get("rows"), list)
                        else None
                    ),
                    "truncated": (
                        result["data"].get("truncated")
                        if result.get("ok") and isinstance(result.get("data"), dict)
                        else None
                    ),
                    "error_code": result.get("error_code"),
                    "summary": _summarize(result),
                }
                steps.append(step)
                emit("tool_end", {"step_no": len(steps), "step": step})
                if result.get("ok") and isinstance(result.get("data"), dict):
                    rows = result["data"].get("rows")
                    if isinstance(rows, list):
                        source_ids.extend(r["id"] for r in rows if isinstance(r, dict) and "id" in r)
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })

        raise LLMPlannerError(MAX_TOOL_ROUNDS_EXCEEDED)


def _summarize(result: dict) -> str:
    if not result.get("ok"):
        return f"{result.get('error_code')}: {result.get('message')}"
    data = result["data"]
    if isinstance(data, dict) and "rows" in data:
        return f"total={data['total']} returned={len(data['rows'])}"
    if isinstance(data, dict) and "groups" in data:
        return f"groups={len(data['groups'])}"
    if isinstance(data, dict) and "standard_name" in data:
        return f"{data['standard_name'] or '(unresolved)'} review={data['needs_review']}"
    return "ok"
