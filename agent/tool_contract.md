# 工具契约（tool contract）

Agent 只读工具的统一契约（ADR-0002：只读、固定 schema、无任意 SQL）。每个工具：

- 输入经参数校验，违规返回 `INVALID_PARAM`（`retryable=false`）
- 在 **5 秒硬超时**下执行，超时取消查询并返回 `TOOL_TIMEOUT`（`retryable=true`）
- 行数上限 **50**（`search_offers.limit`），超出分页；`truncated=true` 标注截断
- 空结果是**成功空集**（`ok=true, rows=[], total=0`），不是错误
- 未知名工具返回 `UNKNOWN_TOOL`

## 信封

```jsonc
// 成功
{ "ok": true,  "data": <工具负载>, "error_code": null, "message": null, "retryable": false }
// 失败
{ "ok": false, "data": null, "error_code": "...", "message": "...", "retryable": true|false }
```

## 工具

### `resolve_school_name(raw_name, entity_type="applied_school")`

校名解析（A2 的 resolver 同一实现）。返回 `Resolution`：`standard_name / rank_band（申请侧档位或本科软科层次）/ rank_text（本科排名）/ match_method / confidence / needs_review / candidates`。歧义时 `standard_name=null`、`needs_review=true`、`candidates` 非空——调用方不得替用户挑选。

### `search_offers(filters, limit=10, offset=0)`

申请记录检索，只读视图 `v_applications_enriched`。过滤字段白名单：`school`（原文或标准校名精确匹配）、`major`、`degree`、`admission_year`、`admission_semester`（Fall/Spring/Summer）、`application_result`（五值枚举）。返回 `rows`（13 个投影列）、`total`、`limit`、`offset`、`truncated`。

### `offer_stats(group_by, filters, limit=20)`

维度聚合：`group_by ∈ {school, major, degree, admission_year, admission_semester}`（白名单外返回 `INVALID_PARAM`）。每组返回 `applications / offers / admissions(Offer+AD) / rejects / waiting / admit_rate`。**`admit_rate = (Offer + AD) /（applications - Waiting）`——待定单列且不计入分母**；分母为 0 时 `admit_rate=null`。分组上限 50。

### `get_application_detail(id)`

单条申请记录（全部 20 个原始字段）+ 双侧校名匹配结果（标准名/档位/方法/置信度/需复核）。记录不存在返回 `found=false`（成功，非错误）；学校未解析时如实返回 `needs_review=true, standard_name=null`，绝不静默挑选。

## 调用方式

```python
from agent.tools import call_tool
result = call_tool(conn, "resolve_school_name", {"raw_name": "NEU"})
```

## 两种规划器（同一契约）

- **fallback**（确定性规则路由）与 **llm**（OpenAI 兼容接口，temperature=0，最多 6 轮工具调用）产出**结构完全相同**的事件与轨迹。
- 模型只接收：系统提示（数据口径 + 行为规则）、工具 schema、**已封顶的工具返回信封**——绝不发送原始表数据。
- 模型或 API 失败（单次模型请求 30s 超时、最多 1 次重试）→ 运行降级到 fallback，且 `agent_run.mode` 与 SSE `done.mode` 改标为 `fallback`（如实标注谁产出了答案）。
- LLM 路径的 `uncertainty` 不交给模型自报：`LLMPlanner` 从工具信封推导（歧义/未匹配/截断/空结果 → `medium`，工具失败/未调用工具 → `high`）；模型若用歧义校名的候选标准名调用 `search_offers`/`offer_stats`，守卫抛出 `LLMPlannerError` 并降级到 fallback，避免“按候选名查空集就断言没有记录”。
- LLM 工具调用保护：`LLMPlanner` 在执行前对模型给出的工具名/参数做归一化与 schema 校验（修复枚举/数字参数粘连、把可识别的乱码工具名映射回真实工具）；仍无法解析的参数以 `INVALID_PARAM` 回给模型重试，不记为已执行工具步骤。系统提示要求每次只调用一个工具、不自动翻页、不重试失败工具、解析出唯一标准名后用标准名过滤（歧义/未匹配时用原文）、详情只调用 `get_application_detail`。
- 无密钥时 `AGENT_MODE=auto` 自动选 fallback。
