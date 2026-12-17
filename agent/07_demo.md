# 07 Agent Demo（B1）

> 实现代码位于 `agent/` 下的 `tools.py` / `planner.py` / `llm_planner.py` / `runner.py` / `server.py` / `cli.py`，评测在 `agent/eval/`（见 `agent/08_agent_eval.md`）。本文件对应题目建议交付的 `07_demo.md`；`agent/` 这一组模块就是题目所说的 `agent/demo/` 可运行入口。

## 启动方式

> 运行前请按 README「数据准备」将三份原始文件放入 `data/`（本公开仓库不随仓库分发原始数据）。

```bash
# 1) 数据库与数据（首次）
docker compose up -d
python -m db.bootstrap
python -m data_backend.matching.build
python -m data_backend.matching.review --apply   # 写回 30 条人工复核裁定
python -m data_backend.matching.build

# 2) 后端（FastAPI，8000）
python -m uvicorn agent.server:app --port 8000

# 3) 前端（Vite + React，5173；/api 代理到 8000）
npm --prefix frontend/agent_chat ci
npm --prefix frontend/agent_chat run dev

# 4) CLI（不依赖浏览器）
AGENT_MODE=fallback python -m agent.cli "NEU 是什么档位的学校？"
```

- **模式**：`AGENT_MODE=auto`（默认）在 `.env` 配置了 `OPENAI_API_KEY` 时走 LLM，否则走确定性 fallback；`fallback` / `llm` 可强制模式。模型失败或 6 轮工具调用未终止时自动降级，并在 `mode` 中如实标注 `fallback`。
- 当前 `.env` 配了 SenseNova 接口（OpenAI 兼容）；自动化测试用 mock，不调用真实模型（`conftest.py` 固定 `AGENT_MODE=fallback`）。24 条评测支持 `--mode llm`（默认 1 遍、单独写 `results_llm.json`/`results_llm.md`）；LLM 路径的歧义处理与不确定性标注由 `agent/llm_planner.py` 确定性守卫（见下「边界与失败处理」）及模型请求 30s 超时/1 次重试保护，结果见 `agent/08_agent_eval.md`。
- 演示慢响应/中断：`AGENT_ARTIFICIAL_DELAY_MS=120000 python -m uvicorn agent.server:app --port 8000`（默认 0）。

## 架构

```text
用户问题
  ├─ POST /api/chat (SSE) → server.py → runner.py ─┐
  ├─ CLI (agent.cli) ──────────────────────────────┤
  └─ 评测 (agent.eval.run_eval) ───────────────────┤
                                                   ▼
                         mode=fallback: planner.FallbackPlanner（规则路由 + 模板答案）
                         mode=llm:      llm_planner.LLMPlanner（OpenAI 兼容 tool calling，
                                         最多 6 轮；异常 → 降级 fallback 并改标 mode）
                                                   │  call_tool(conn, name, args)
                                                   ▼
                         agent/tools.py：4 个只读工具，统一信封 / 校验 / 上限 / 超时
                                                   │
                                                   ▼
                         PostgreSQL：applications / school_rank / soft_rank /
                                     school_mapping / v_applications_enriched
```

每次运行写入 `agent_run` 与 `agent_step`（工具名、参数、`ok`、耗时、行数、截断、错误码、摘要）。SSE 事件顺序固定为
`meta → tool_start / tool_end（成对）→ delta → sources → uncertainty → done`，异常为 `error`（`retryable`），每 10 秒心跳；客户端断开后运行记为 `cancelled`。`GET /api/runs/{id}` 可重取完整轨迹，`GET /api/records/{id}` 返回来源记录详情。

## 工具边界

全部只读、固定 schema、**不提供任意 SQL 工具**；参数白名单校验失败返回 `INVALID_PARAM`（不可重试），未知工具返回 `UNKNOWN_TOOL`；单次调用 5 秒硬超时，超时时取消查询并返回 `TOOL_TIMEOUT`（`retryable=true`）；结果统一信封 `{ok, data, error_code, message, retryable}`；空结果是成功空集而不是错误。

| 工具 | 输入 | 返回与边界 |
|---|---|---|
| `resolve_school_name(raw_name, entity_type="applied_school")` | 原始校名；实体类型 `applied_school` / `undergraduate_school` | `standard_name / rank_band / rank_text / match_method / confidence / needs_review / candidates`。歧义或低置信时 `standard_name=null, needs_review=true, candidates` 非空，**调用方不得替用户挑选**（ADR-0001） |
| `search_offers(filters, limit=10, offset=0)` | 白名单过滤：`school`（原文或标准校名）、`major`、`degree`、`admission_year`、`admission_semester`、`application_result` | `rows`（13 个投影列）、`total`、`limit`、`offset`、`truncated`；`limit` 上限 50，超出分页并在 `truncated` 标注 |
| `offer_stats(group_by, filters, limit=20)` | `group_by ∈ {school, major, degree, admission_year, admission_semester}` | 每组 `applications / offers / admissions(Offer+AD) / rejects / waiting / admit_rate`；`admit_rate = (Offer + AD) / (applications - Waiting)`，`Waiting` 单列不计分母，分母 0 时为 `null`；分组上限 50 |
| `get_application_detail(id)` | 正整数记录 id | 原始 20 字段 + 双侧校名匹配结果；不存在返回 `found=false`（成功，非错误）；未解析学校如实返回 `needs_review=true` |

## 边界与失败处理

- **空结果**：`ok=true` 空集；规划器回答「没有找到符合条件的记录」并把不确定性设为 `medium`。
- **工具报错/超时**：工具返回统一错误包；`call_tool` 把超时（`run_with_timeout` 抛出的 `TimeoutError`，以及数据库 `QueryCanceled`）映射为 `TOOL_TIMEOUT`（`retryable=true`），规划器不崩溃、不伪造数字，回答说明工具出错并标 `uncertainty=high`；失败步骤仍落库（`ok=false` + 错误码）。
- **结果过大**：行数上限 50、默认 10，`truncated=true` 时答案写明「共 N 条，显示前 K 条」并标 `medium` 不确定性。
- **问题超出范围**：不调用任何工具，直接说明能力范围，`uncertainty=high`。
- **LLM 工具调用畸形/冗余**：模型偶发乱码工具名/参数时，`_canonical_tool_name` 把可识别的乱码名映射回真实工具，`_normalize_tool_args` 修复枚举/数字参数（如 `" Plex"` → 默认 `applied_school`、`id` 字符串提取数字），无法修复的调用只回 `INVALID_PARAM` 给模型重试而不记为已执行工具步骤；系统提示约束「一次一个工具、不自动翻页、不重试失败工具、详情只调 `get_application_detail`、歧义统计用原文、解析出唯一标准名后用标准名过滤」。
- **校名歧义/低置信**：不静默裁定；fallback 列出候选并改按原文检索，`uncertainty=medium`；详情与检索结果保留 `needs_review`。LLM 路径同样受约束：系统提示要求列出候选并按原文检索；`_ambiguity_guard` 发现模型用候选标准名查询歧义校名时抛出 `LLMPlannerError` → 降级 fallback 并改标 `mode=fallback`；答案缺候选时由 `_with_ambiguity_notice` 补确定性说明。
- **不确定性标注**：LLM 路径不信任模型自报，`_uncertainty_for` 从本次运行的工具信封推导——工具失败或未调用任何工具 → `high`；校名歧义、未匹配、结果截断、空结果、详情待复核/不存在 → `medium`；证据干净才 `low`。
- **模型失败**：LLM 调用异常 / 空答案 / 超过 6 轮工具调用 → 降级到确定性 fallback，`agent_run.mode` 与 SSE `done.mode` 改标为 `fallback`。

## 设计取舍

1. **确定性 fallback 与 LLM 双路径、同一契约**：两者产出相同的事件与轨迹结构，没有密钥也能完整演示与评测；LLM 只拿系统提示、工具 schema 与封顶后的工具信封，绝不发送原始表数据（单次请求 <100 KB，单条消息 <50 KB 有测试断言）。
2. **只读 + 固定 schema 工具**：放弃 `run_sql` 的灵活性，换取权限、注入、超时与成本边界清晰；每个回答都能对应到明确参数与可复现返回值（ADR-0002）。
3. **歧义不静默裁定**：误配成本高于未匹配；`needs_review=true` 时标准名留空、候选显式展示，人工复核用 `manual` 写回且跨重建保留（ADR-0001）。
4. **SSE + 轨迹落库**：`fetch + ReadableStream` 解析（EventSource 不支持 POST）；`done` 后前端重取 `/api/runs/{id}` 核对轨迹；来源 id 可点击拉取记录详情，不确定性显式展示（ADR-0003）。
5. **统计口径集中**：`Waiting` 单列、不计入录取率分母，口径写在工具返回、`GLOSSARY.md` 与 UI 说明中。

## 验证

```bash
python -m db.run_checks          # 11 条数据/映射断言
pytest -q                        # 98 个用例
npm --prefix frontend/agent_chat test   # 前端 13 个用例（C2 界面）
python -m agent.eval.run_eval            # fallback：24 条，每例两遍比对确定性 → results.json
python -m agent.eval.run_eval --mode llm # LLM：需密钥，默认 1 遍 → results_llm.json（--passes 2 / --concurrency N 可选）
```

LLM 路径 24 条实测（SenseNova，1 遍；最终语义断言经 `--rescore` 重打分）：工具选择 100%、答案正确 100%、来源一致 100%、幻觉 0%、失败恢复 100%、不确定性 100%，22 例 llm / 2 例降级 fallback（S2/O3，Provider 调用失败，如实标注），时延平均 24.1s / p50 13.8s；24 条全部命中 `expected_tools`、答案与不确定性断言。过程中发现并修复的模型乱码工具调用、自动翻页、重试失败工具与查询口径问题见 `agent/08_agent_eval.md`「LLM 模式评测」。

评测与失败分析详见 `agent/08_agent_eval.md`；工具契约详见 `agent/tool_contract.md`。
