"""LLM tool-calling planner (OpenAI-compatible API, temperature 0).

The model sees tool schemas and capped tool envelopes only — never the raw
table (ADR-0002). Any model/API failure raises LLMPlannerError; the runner
then degrades to the deterministic planner and relabels the run, so the
recorded mode always names whoever produced the answer.

Ambiguity and uncertainty are not left to the model's self-report:
- if the model queries search_offers/offer_stats with a candidate standard
  name of an ambiguous school (instead of the raw spelling), the run raises
  LLMPlannerError and degrades to the deterministic fallback planner;
- the ambiguity notice and the uncertainty level/reason are derived
  deterministically from the tool envelopes observed in this run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from agent.planner import AgentAnswer
from agent.tools import STATS_MAX_GROUPS, TOOLS, call_tool

MAX_TOOL_ROUNDS = 6
MAX_TOOL_ROUNDS_EXCEEDED = "MAX_TOOL_ROUNDS_EXCEEDED"
# Keep a hung model request from stalling a run (and a 24-case eval) forever:
# the SDK raises, LLMPlannerError is raised, and the runner degrades to fallback.
LLM_REQUEST_TIMEOUT_SECONDS = 30.0
LLM_MAX_RETRIES = 1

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
5. 用中文回答。
6. 当 resolve_school_name 返回 needs_review=true 且 candidates 非空时：
   - 必须在回答中列出全部候选校名，并明确说明没有替用户选择其中之一；
   - 需要检索或统计时，filters.school 必须使用用户问题中的原始写法（raw_name），
     不得用候选标准名代替；
   - 不要因为按候选标准名查询得到空集就断言「没有记录」。
7. 工具失败、结果为空或被截断时，必须如实说明。"""


class LLMPlannerError(RuntimeError):
    """Model or API failure; the runner degrades to the fallback planner."""


def _fold_name(value: str) -> str:
    return " ".join(value.casefold().split())


def _candidate_names(data: dict) -> list[str]:
    names: list[str] = []
    for candidate in data.get("candidates") or []:
        if isinstance(candidate, dict):
            name = candidate.get("standard_name")
        else:
            name = candidate
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return names


@dataclass
class _Evidence:
    """Deterministic facts extracted from the tool envelopes of one run."""

    tool_calls: int = 0
    failures: list[str] = field(default_factory=list)
    truncations: list[str] = field(default_factory=list)
    empties: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    missing_records: list = field(default_factory=list)
    detail_review: int = 0
    ambiguities: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    school_queries: list[tuple[str, str]] = field(default_factory=list)

    def record(self, name: str, args: dict, result: dict) -> None:
        self.tool_calls += 1
        if not result.get("ok"):
            self.failures.append(f"{name}:{result.get('error_code')}")
            return
        data = result.get("data")
        if not isinstance(data, dict):
            return

        if name == "resolve_school_name":
            raw = data.get("raw_name") or (args.get("raw_name") if isinstance(args, dict) else "") or ""
            candidates = _candidate_names(data)
            if data.get("needs_review") and candidates:
                self.ambiguities.append((str(raw), tuple(candidates)))
            elif not data.get("standard_name"):
                self.unresolved.append(str(raw))
        elif name in ("search_offers", "offer_stats"):
            filters = args.get("filters") if isinstance(args, dict) else None
            if isinstance(filters, dict):
                school = filters.get("school")
                if isinstance(school, str) and school.strip():
                    self.school_queries.append((name, school.strip()))
            if data.get("truncated") or (
                name == "offer_stats"
                and isinstance(data.get("groups"), list)
                and len(data["groups"]) >= STATS_MAX_GROUPS
            ):
                self.truncations.append(name)
            if name == "search_offers" and data.get("total") == 0:
                self.empties.append(name)
            if name == "offer_stats" and not data.get("groups"):
                self.empties.append(name)
        elif name == "get_application_detail":
            if data.get("found") is False:
                self.missing_records.append(args.get("id") if isinstance(args, dict) else None)
            else:
                school_match = data.get("school_match") or {}
                if isinstance(school_match, dict) and school_match.get("needs_review"):
                    self.detail_review += 1


def _ambiguity_guard(evidence: _Evidence) -> None:
    """Forbid querying an ambiguous school via a candidate standard name."""
    candidate_to_raw: dict[str, str] = {}
    for raw, candidates in evidence.ambiguities:
        for candidate in candidates:
            candidate_to_raw[_fold_name(candidate)] = raw
    for tool_name, school in evidence.school_queries:
        raw = candidate_to_raw.get(_fold_name(school))
        if raw is not None:
            raise LLMPlannerError(
                f"ambiguous school {raw!r} queried via candidate standard name "
                f"{school!r} ({tool_name})"
            )


def _unique_ambiguities(evidence: _Evidence) -> list[tuple[str, tuple[str, ...]]]:
    seen: set[tuple[str, tuple[str, ...]]] = set()
    unique: list[tuple[str, tuple[str, ...]]] = []
    for item in evidence.ambiguities:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique


def _with_ambiguity_notice(text: str, evidence: _Evidence) -> str:
    folded_text = _fold_name(text)
    notes: list[str] = []
    for raw, candidates in _unique_ambiguities(evidence):
        if all(_fold_name(candidate) in folded_text for candidate in candidates):
            continue
        notes.append(
            f"「{raw}」可能指多所学校：{'、'.join(candidates)}。未替你选择其中之一。"
        )
    if not notes:
        return text
    return "\n".join(notes) + "\n" + text


def _uncertainty_for(evidence: _Evidence) -> dict:
    high: list[str] = []
    medium: list[str] = []

    if evidence.failures:
        high.append("工具失败 " + ", ".join(dict.fromkeys(evidence.failures)))
    if evidence.tool_calls == 0:
        high.append("未调用任何工具，答案未基于数据查询")

    for raw, candidates in _unique_ambiguities(evidence):
        medium.append(f"校名存在歧义：{raw}（候选：{'、'.join(candidates)}）")
    if evidence.unresolved:
        medium.append("未能匹配到标准校名：" + "、".join(dict.fromkeys(evidence.unresolved)))
    if evidence.truncations:
        medium.append("结果超出单次显示上限，已截断")
    if evidence.empties:
        medium.append("查询无结果：可能是该写法未出现或筛选过窄")
    if evidence.missing_records:
        medium.append("记录编号不存在")
    if evidence.detail_review:
        medium.append("记录详情中的校名待复核（歧义未裁定）")

    if high:
        level = "high"
    elif medium:
        level = "medium"
    else:
        level = "low"
    return {"level": level, "reason": "；".join(high + medium)}


class LLMPlanner:
    def __init__(self, client=None):
        self._client = client

    def _default_client(self):
        from common.config import OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL

        if not OPENAI_API_KEY:
            raise LLMPlannerError("no OPENAI_API_KEY configured")
        from openai import OpenAI

        return (
            OpenAI(
                api_key=OPENAI_API_KEY,
                base_url=OPENAI_BASE_URL,
                timeout=LLM_REQUEST_TIMEOUT_SECONDS,
                max_retries=LLM_MAX_RETRIES,
            ),
            OPENAI_MODEL,
        )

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
        evidence = _Evidence()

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
                # Policy guard: ambiguous schools are searched by raw spelling,
                # never silently resolved to a candidate standard name.
                _ambiguity_guard(evidence)
                text = _with_ambiguity_notice(text, evidence)
                return AgentAnswer(
                    question=question,
                    mode="llm",
                    text=text,
                    sources=list(dict.fromkeys(source_ids)),
                    uncertainty=_uncertainty_for(evidence),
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
                effective_args = args if isinstance(args, dict) else {}
                emit("tool_start", {"tool": name, "args": args})
                result = call_tool(conn, name, effective_args)
                evidence.record(name, effective_args, result)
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
                    data = result["data"]
                    rows = data.get("rows")
                    if isinstance(rows, list):
                        source_ids.extend(r["id"] for r in rows if isinstance(r, dict) and "id" in r)
                    if name == "get_application_detail" and data.get("found"):
                        record = data.get("record")
                        if isinstance(record, dict) and "id" in record:
                            source_ids.append(record["id"])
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
