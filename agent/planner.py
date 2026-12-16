"""Deterministic fallback planner (no LLM key required).

Routes a natural-language question to tools and renders an answer purely
from tool outputs — no hardcoded school facts. The LLM path (ticket #12)
produces the same AgentAnswer shape with mode='llm'.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.tools import call_tool

RESOLVE_CUES = ("档位", "档次", "什么档", "层次", "对应哪所", "全称", "是哪所学校", "什么学校")
SEARCH_CUES = ("哪些", "列出", "查", "结果", "申请", "offer", "Offer", "录取", "拒")
STAT_CUES = ("录取率", "比例", "统计", "分布", "多少条", "有多少", "成功率")
STAT_DIM_CUES = (("按专业", "major"), ("历年", "admission_year"), ("按年", "admission_year"),
                 ("每年", "admission_year"), ("按学位", "degree"), ("按学期", "admission_semester"))
DETAIL_RE = re.compile(r"#\s*(\d{1,9})")
YEAR_RE = re.compile(r"(19|20)\d{2}")
SEMESTER_RE = re.compile(r"(秋季|春季|夏季|fall|spring|summer)", re.IGNORECASE)
RESULT_RE = re.compile(r"(AD无奖|AD小奖|Offer|offer|拒绝|被拒|拒信|待定|Waiting|waiting)")
DEGREE_RE = re.compile(r"\b(MS|MEng|Meng|PhD|MA|MPH)\b|硕士|博士")
LATIN_PHRASE_RE = re.compile(
    r"[A-Za-z][A-Za-z.&#@'\-]*(?:\s+[A-Za-z][A-Za-z.&#@'\-]*)*"
)
CJK_SCHOOL_RE = re.compile(r"[一-鿿]{2,6}(?:大学|学院)")
QUOTE_RE = re.compile(r"[「\"“]([^」\"”]+)[」\"”]")
UNDERGRAD_CUES = ("本科", "软科", "陆本")
CJK_SUFFIX_RE = re.compile(r"(大学|学院)$")

# Latin tokens that appear in questions but are not school names.
LATIN_STOP = {
    "ms", "phd", "cs", "ee", "it", "ma", "the", "of", "at", "in", "a", "an", "ok", "w",
    "offer", "fall", "spring", "summer", "waiting",
}


@dataclass
class AgentAnswer:
    question: str
    mode: str
    text: str
    sources: list[int] = field(default_factory=list)
    uncertainty: dict = field(default_factory=lambda: {"level": "low", "reason": ""})
    steps: list[dict] = field(default_factory=list)
    run_id: str | None = None


def _step(tool: str, args: dict, result: dict, elapsed_ms: int) -> dict:
    data = result.get("data") or {}
    rows = data.get("rows") if isinstance(data, dict) else None
    return {
        "tool": tool,
        "args": args,
        "ok": bool(result.get("ok")),
        "duration_ms": elapsed_ms,
        "row_count": len(rows) if rows is not None else None,
        "truncated": data.get("truncated") if isinstance(data, dict) else None,
        "error_code": result.get("error_code"),
        "summary": _summary(tool, result),
    }


def _summary(tool: str, result: dict) -> str:
    if not result.get("ok"):
        return f"{result.get('error_code')}: {result.get('message')}"
    data = result["data"]
    if tool == "resolve_school_name":
        return (
            f"{data['standard_name'] or '(unresolved)'} "
            f"method={data['match_method']} review={data['needs_review']}"
        )
    if tool == "search_offers":
        return f"total={data['total']} returned={len(data['rows'])}"
    return "ok"


def _school_token(question: str) -> str | None:
    quoted = QUOTE_RE.search(question)
    if quoted:
        return quoted.group(1).strip()
    for match in CJK_SCHOOL_RE.finditer(question):
        return match.group(0)
    for match in LATIN_PHRASE_RE.finditer(question):
        # Keep multi-word names intact ("University of Wisconsin-Madison");
        # digits and CJK characters naturally terminate the phrase.
        phrase = match.group(0).strip().rstrip(".&#@'")
        if len(phrase) >= 2 and phrase.lower() not in LATIN_STOP:
            return phrase
    return None


def _entity_type(question: str, token: str | None) -> str:
    """Pick the reference set: undergraduate cues or a Chinese school suffix."""
    if any(cue in question for cue in UNDERGRAD_CUES):
        return "undergraduate_school"
    if token and CJK_SUFFIX_RE.search(token):
        return "undergraduate_school"
    return "applied_school"


SEMESTER_MAP = {"秋季": "Fall", "fall": "Fall", "春季": "Spring", "spring": "Spring", "夏季": "Summer", "summer": "Summer"}


def _extract_filters(question: str) -> dict[str, str]:
    filters: dict[str, str] = {}
    if (year := YEAR_RE.search(question)) and 2013 <= int(year.group(0)) <= 2025:
        filters["admission_year"] = year.group(0)
    if (semester := SEMESTER_RE.search(question)):
        mapped = SEMESTER_MAP.get(semester.group(0).lower())
        if mapped:
            filters["admission_semester"] = mapped
    if (result := RESULT_RE.search(question)):
        word = result.group(0)
        if word in ("拒绝", "被拒", "拒信"):
            filters["application_result"] = "Reject"
        elif word in ("待定", "Waiting", "waiting"):
            filters["application_result"] = "Waiting"
        elif word.lower() == "offer":
            filters["application_result"] = "Offer"
    if (degree := DEGREE_RE.search(question)):
        word = degree.group(0)
        filters["degree"] = {"硕士": "MS", "博士": "PhD"}.get(word, word)
    return {k: v for k, v in filters.items() if v}


class FallbackPlanner:
    """Rule-based routing: school-tier questions resolve, listing questions search."""

    def _emit(self, event_type: str, payload: dict) -> None:
        if getattr(self, "_on_event", None):
            self._on_event(event_type, payload)

    def _call(self, conn, steps: list[dict], name: str, args: dict) -> dict:
        self._emit("tool_start", {"tool": name, "args": args})
        started = _now()
        result = call_tool(conn, name, args)
        step = _step(name, args, result, _since(started))
        steps.append(step)
        self._emit("tool_end", {"step_no": len(steps), "step": step})
        return result

    def answer(self, conn, question: str, on_event=None) -> AgentAnswer:
        self._on_event = on_event
        question = question.strip()
        token = _school_token(question)
        wants_resolve = any(cue in question for cue in RESOLVE_CUES)
        wants_search = any(cue in question for cue in SEARCH_CUES)
        wants_stats = any(cue in question for cue in STAT_CUES)
        detail_match = DETAIL_RE.search(question)

        steps: list[dict] = []
        uncertainty = {"level": "low", "reason": ""}

        if not any((wants_resolve, wants_search, wants_stats, detail_match, token)):
            return AgentAnswer(
                question=question,
                mode="fallback",
                text=(
                    "我只能回答与留学申请数据有关的问题：校名对应与档位查询、"
                    "按学校/专业/学位/年份/结果检索申请记录、按维度统计录取情况。"
                    "这个问题超出了我的能力范围。"
                ),
                uncertainty={"level": "high", "reason": "问题不在数据问答范围内，未调用任何工具"},
                steps=[],
            )

        if detail_match:
            return self._answer_detail(conn, question, int(detail_match.group(1)), steps)

        standard_name: str | None = None
        resolution_note = ""
        if token:
            result = self._call(
                conn,
                steps,
                "resolve_school_name",
                {"raw_name": token, "entity_type": _entity_type(question, token)},
            )
            if result["ok"]:
                data = result["data"]
                standard_name = data.get("standard_name")
                if data.get("needs_review") and data.get("candidates"):
                    names = [c["standard_name"] for c in data["candidates"]]
                    resolution_note = (
                        f"「{token}」可能指多所学校：{'、'.join(names)}。"
                        f"以下结果按原文「{token}」检索，未替你选择其中之一。"
                    )
                    uncertainty = {"level": "medium", "reason": "校名缩写存在歧义，按原文检索"}
                elif standard_name:
                    band = data.get("rank_band")
                    resolution_note = (
                        f"「{token}」→ {standard_name}"
                        + (f"（{band}）" if band else "")
                        + f"，匹配方法 {data['match_method']}，置信度 {data['confidence']}。"
                    )

        if wants_stats:
            return self._answer_stats(
                conn, question, token, standard_name, resolution_note, uncertainty, steps
            )

        if wants_resolve and not wants_search:
            text = resolution_note or f"未能识别「{token}」对应的学校。" if token else "请告诉我你想查询哪所学校。"
            if token and not standard_name and not resolution_note:
                uncertainty = {"level": "medium", "reason": "该写法未能匹配到标准校名"}
            return AgentAnswer(
                question=question, mode="fallback", text=text,
                uncertainty=uncertainty, steps=steps,
            )

        # Search route. A bare token with no search cues only proceeds when
        # resolution produced something usable (a standard name, or an
        # ambiguity worth searching by raw spelling) — garbage tokens stop here.
        if not wants_search and not standard_name and "未识别" not in resolution_note and not (
            "可能指多所" in resolution_note
        ):
            text = resolution_note or (
                f"未能识别「{token}」对应的学校，无法检索。" if token else "请告诉我你想查询哪所学校或哪类记录。"
            )
            if token:
                uncertainty = {"level": "medium", "reason": "该写法未能匹配到标准校名，未执行检索"}
            return AgentAnswer(
                question=question, mode="fallback", text=text,
                uncertainty=uncertainty, steps=steps,
            )

        # Search route.
        filters = _extract_filters(question)
        school_filter = standard_name or (token or "")
        if school_filter:
            filters.setdefault("school", school_filter)
        search = self._call(conn, steps, "search_offers", {"filters": filters})

        if not search["ok"]:
            return AgentAnswer(
                question=question, mode="fallback",
                text=f"检索工具出错：{search['message']}",
                uncertainty={"level": "high", "reason": f"工具失败 {search['error_code']}"},
                steps=steps,
            )

        data = search["data"]
        rows = data["rows"]
        if data["total"] == 0:
            return AgentAnswer(
                question=question, mode="fallback",
                text=(resolution_note or "") + "没有找到符合条件的申请记录。",
                uncertainty={"level": "medium", "reason": "查询无结果：可能是该写法未出现或筛选过窄"},
                steps=steps,
            )

        shown = _render_rows(rows)
        truncation = (
            f"（共 {data['total']} 条，显示前 {len(rows)} 条）" if data["truncated"]
            else f"（共 {data['total']} 条）"
        )
        text = (resolution_note or "") + f"检索到{truncation}：\n{shown}"
        if uncertainty["level"] == "low" and data["truncated"]:
            uncertainty = {"level": "medium", "reason": "结果超出单次显示上限，已截断"}
        return AgentAnswer(
            question=question, mode="fallback", text=text,
            sources=[row["id"] for row in rows], uncertainty=uncertainty, steps=steps,
        )

    def _answer_stats(self, conn, question, token, standard_name, resolution_note, uncertainty, steps):
        # An explicit dimension cue wins; school grouping is the default when
        # the question names a school but no dimension.
        group_by = None
        for cue, dimension in STAT_DIM_CUES:
            if cue in question:
                group_by = dimension
                break
        if group_by is None and token:
            group_by = "school"
        if group_by is None:
            group_by = "admission_year"

        filters = _extract_filters(question)
        school_filter = standard_name or (token or "")
        if school_filter:
            filters.setdefault("school", school_filter)

        stats = self._call(conn, steps, "offer_stats", {"group_by": group_by, "filters": filters})

        if not stats["ok"]:
            return AgentAnswer(
                question=question, mode="fallback",
                text=f"统计工具出错：{stats['message']}",
                uncertainty={"level": "high", "reason": f"工具失败 {stats['error_code']}"},
                steps=steps,
            )

        groups = stats["data"]["groups"]
        if not groups:
            return AgentAnswer(
                question=question, mode="fallback",
                text=(resolution_note or "") + "没有找到符合条件的记录，无法统计。",
                uncertainty={"level": "medium", "reason": "统计无结果：可能是该写法未出现或筛选过窄"},
                steps=steps,
            )

        lines = []
        for row in groups:
            rate = f"{row['admit_rate']:.1%}" if row["admit_rate"] is not None else "不适用"
            lines.append(
                f"- {row['group']}: 申请 {row['applications']} | Offer {row['offers']} | "
                f"AD {row['admissions']} | Reject {row['rejects']} | 待定(Waiting) {row['waiting']} | "
                f"录取率 {rate}"
            )
        text = (
            (resolution_note or "")
            + "统计口径：录取率 = (Offer + AD无奖 + AD小奖) /（申请数 - 待定），待定(Waiting) 单列不计入分母。\n"
            + "\n".join(lines)
        )
        if len(groups) >= 50:
            uncertainty = {"level": "medium", "reason": "分组数达到上限，仅显示前 50 组"}
        return AgentAnswer(
            question=question, mode="fallback", text=text,
            uncertainty=uncertainty, steps=steps,
        )

    def _answer_detail(self, conn, question, app_id, steps):
        detail = self._call(conn, steps, "get_application_detail", {"id": app_id})

        if not detail["ok"]:
            return AgentAnswer(
                question=question, mode="fallback",
                text=f"详情工具出错：{detail['message']}",
                uncertainty={"level": "high", "reason": f"工具失败 {detail['error_code']}"},
                steps=steps,
            )
        data = detail["data"]
        if not data["found"]:
            return AgentAnswer(
                question=question, mode="fallback",
                text=f"没有找到编号为 {app_id} 的申请记录。",
                uncertainty={"level": "medium", "reason": "记录编号不存在"},
                steps=steps,
            )

        record = data["record"]
        school = data["school_match"]
        undergrad = data["undergrad_match"]
        lines = [
            f"- 申请学校：{record.get('school_name')} → {school['standard_name'] or '（未解析）'}"
            + (f"（{school['rank_band']}）" if school["rank_band"] else ""),
            f"- 结果：{record.get('application_result')} | 年份 {record.get('admission_year')} {record.get('admission_semester') or ''}",
            f"- 学位/专业：{record.get('degree')} / {record.get('major')}",
            f"- 项目：{record.get('specific_program_name') or '未填'}",
            f"- 本科院校：{record.get('undergraduate_school_name') or '未填'} → {undergrad['standard_name'] or '（未解析或未填）'}",
            f"- 语言/标化：T {record.get('t_individual_total') or '未填'} | G {record.get('g_individual_total') or '未填'}",
        ]
        text = f"申请记录 #{app_id}：\n" + "\n".join(lines)
        return AgentAnswer(
            question=question, mode="fallback", text=text,
            sources=[app_id], uncertainty={"level": "low", "reason": ""}, steps=steps,
        )


def _render_rows(rows: list[dict]) -> str:
    lines = []
    for row in rows:
        school = row.get("school_standard_name") or row.get("school_name") or "?"
        program = row.get("specific_program_name") or row.get("major") or ""
        line = (
            f"- #{row['id']} {school} | {program} | 结果 {row['application_result']}"
            f" | {row.get('admission_year') or '?'} {row.get('admission_semester') or ''}".rstrip()
        )
        lines.append(line)
    return "\n".join(lines)


def _now() -> float:
    return __import__("time").monotonic()


def _since(started: float) -> int:
    return int((__import__("time").monotonic() - started) * 1000)
