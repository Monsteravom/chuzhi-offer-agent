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

### 规划中的工具（#9）

- `offer_stats(group_by, filters)`：维度聚合，`Waiting` 单列且不计入录取率分母
- `get_application_detail(id)`：单条完整记录

## 调用方式

```python
from agent.tools import call_tool
result = call_tool(conn, "resolve_school_name", {"raw_name": "NEU"})
```
