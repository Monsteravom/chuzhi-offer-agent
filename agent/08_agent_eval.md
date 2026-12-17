# 08 Agent 评测与失败分析

> 复现命令（在本仓库根目录）：
>
> ```bash
> python -m db.bootstrap
> python -m data_backend.matching.build
> python -m agent.eval.run_eval
> ```
>
> 结果文件：修复前快照 `agent/eval/results_baseline.json`（对应提交 `bf3d392`），修复后 `agent/eval/results.json` 与 `agent/eval/results.md`。本文每个数字都来自这两份文件，由 `agent/eval/run_eval.py` 直接产出。

## 结论（先行）

1. **修复前基线**：24 条用例，工具选择 100%、答案正确 91.7%（22/24）、来源一致 100%、幻觉率 8.3%（2/24）、失败恢复 100%、不确定性标注 91.7%，两次运行完全一致。
2. **两条失败同源**：都出在确定性规划器的「校名 token 抽取 + 实体路由」，不是工具契约、数据或模型问题。M3 把多词全名截成 `University`，M4 把中文校名截成 `浙江` 并按申请学校实体解析。
3. **已修复并验证**：修复 token 抽取与本科实体路由后重跑，答案正确率 **100%**、幻觉率 **0%**、不确定性标注 **100%**；全量 90 个测试通过。
4. **当前只覆盖 fallback 模式**：24 条评测固定以 `mode=fallback` 运行；LLM 路径由 #12 的 7 条 mock 测试保证事件结构，真实模型未进入评测（见「评测局限」）。

## 评测集与指标

| 类别 | 用例数 | 用例 |
|---|---:|---|
| 查询 | 6 | Q1 校名检索、Q2 缩写+年份+学期+截断、Q3 结果过滤、Q4 单条详情、Q5 标准校名检索、Q6 未匹配名按原文检索 |
| 统计 | 4 | S1 录取率、S2 历年分布、S3 按专业、S4 歧义校名统计 |
| 校名匹配 | 5 | M1 别名、M2 歧义、M3 多词全名、M4 中文校名、M5 未匹配 |
| 缺失/歧义 | 3 | A1 OSU 三候选、A2 UW 双候选、A3 缺失字段详情 |
| 越界 | 3 | O1 天气、O2 写诗、O3 预约 |
| 工具失败 | 3 | F1 检索超时、F2 解析失败、F3 统计超时 |

**判定规则**（与 `run_eval.py` 一致）：

- **工具选择正确**：实际工具序列与 `expected_tools` 完全一致。
- **答案正确**：`must_include` 全部出现、`must_not_include` 全部不出现、不确定性等级符合预期。
- **来源一致**：需要来源的 8 条用例必须返回非空来源、每个 id 都存在于申请记录中（Q4/A3 还要求指定 id）。
- **幻觉率**：出现任一 `must_not_include` 字符串，或越界问题调用了工具。
- **失败恢复率**：3 条模拟工具失败的用例不抛异常、有答案、失败步骤 `ok=false` 且错误码匹配、不确定性为 medium/high。
- **确定性**：每例跑两遍，两次的工具、文本、来源、不确定性、步骤结果完全一致才算通过。

失败注入方式：评测器只在用例执行期间 `patch` 规划器的 `call_tool`，对应工具返回 `TOOL_TIMEOUT` 或 `DB_ERROR`（`retryable=true`），不改业务代码。

## 评测结果

| 指标 | 修复前（`results_baseline.json`） | 修复后（`results.json`） |
|---|---:|---:|
| 用例数 | 24 | 24 |
| 工具选择正确率 | 100.0% | 100.0% |
| 答案正确率 | 91.7%（22/24） | **100.0%** |
| 来源一致率 | 100.0%（8/8） | 100.0%（8/8） |
| 幻觉率 | 8.3%（2/24） | **0.0%** |
| 失败恢复率 | 100.0%（3/3） | 100.0%（3/3） |
| 不确定性标注正确率 | 91.7% | 100.0% |
| 两次运行一致性 | 一致 | 一致 |

> 修复前数据可用 `git show bf3d392:agent/eval/results.json` 核对；修复后数据由当前 `run_eval` 重新生成。

## 失败案例

### M3：多词英文全名被截成 `University`

| 项 | 内容 |
|---|---|
| 输入 | `University of Wisconsin-Madison 是什么档位？` |
| 期望 | 工具 `[resolve_school_name]`；答案含 `University of Wisconsin--Madison`、`Top 31-50`；不确定性 `low` |
| 实际（修复前） | 工具 `[resolve_school_name]`（ok=true）；不确定性 `medium`；答案：`「University」可能指多所学校：Adelphi University、Albizu University--Miami。以下结果按原文「University」检索，未替你选择其中之一。` |
| 轨迹 | 1 步：`resolve_school_name(raw_name="University")` → `needs_review=true`，候选 Adelphi / Albizu |
| 影响 | 用户得到一个完全无关的「歧义」回答；`must_not_include` 命中 `Adelphi University`，计入幻觉 |
| 归因 | **工具调用前的参数构造**（规划器的 token 抽取）。`resolve_school_name` 契约本身工作正常——孤立字符串 `University` 确实是多校前缀。不是 prompt、不是模型、不是数据问题 |
| 根因 | `LATIN_RUN_RE` 只匹配第一个连续拉丁词，遇到空格即停 |

### M4：中文校名被截断且实体默认错误

| 项 | 内容 |
|---|---|
| 输入 | `浙江大学是什么层次？` |
| 期望 | 工具 `[resolve_school_name]` 且 `entity_type=undergraduate_school`；答案含 `浙江大学`、`双一流/985/211`；不确定性 `low` |
| 实际（修复前） | 工具 `[resolve_school_name]`（ok=true）；不确定性 `medium`；答案：`未能识别「浙江」对应的学校。` |
| 轨迹 | 1 步：`resolve_school_name(raw_name="浙江")`（未传 entity_type → 默认 `applied_school`）→ 未匹配 |
| 影响 | 在软科参考集里明明存在的本科院校被回答成「未能识别」；`must_not_include` 命中 `未能识别` |
| 归因 | **工具调用前的参数构造 + 规划器默认值**。解析工具支持 `undergraduate_school`，但规划器从未选择它；正则 `(?=大学|学院)` 只捕获后缀之前的部分 |
| 根因 | `CJK_SCHOOL_RE` 使用前瞻丢弃「大学/学院」后缀；且实体固定为申请学校 |

### 按来源归因汇总

| 来源 | 涉及用例 | 结论 |
|---|---|---|
| Prompt | 0 | fallback 模式无 prompt；错误与提示词无关 |
| 工具 | 0 | 三个工具契约、错误包、截断、超时全部按预期工作 |
| 数据 | 0 | 参考集与映射包含正确目标（Wisconsin--Madison、浙江大学） |
| 模型 | 0 | 未调用模型，答案由确定性规划器生成 |
| **规划器（工具调用前的输入构造/路由）** | M3、M4 | 两例同一层：token 抽取与实体选择；归根结底是「工具调用策略」问题 |

## 改进措施与验证

### 1. 多词英文校名完整抽取（已实施）

- **做法**：把单段拉丁词正则改为短语正则（连续的拉丁词，含 `of/at/&/-` 等），在数字、中文、标点处自然终止；尾部的 `.&#@'` 去掉；整短语作为 `raw_name` 传给解析工具。
- **验证口径**：① M3 用例从失败变为通过（`must_include` 包含 `University of Wisconsin--Madison`、`Top 31-50`，不确定性 `low`，`Adelphi University` 不再出现）；② 新增回归测试 `tests/agent/test_runner.py::test_planner_resolves_multiword_full_school_name`；③ 重跑 `python -m agent.eval.run_eval`，答案正确率 91.7% → 100%，幻觉率 8.3% → 0%。
- **结果**：修复后 M3 回答：`「University of Wisconsin-Madison」→ University of Wisconsin--Madison（Top 31-50），匹配方法 normalized，置信度 0.95。`（归一化吸收单/双连字符差异）

### 2. 中文校名后缀保留 + 本科院校实体路由（已实施）

- **做法**：中文校名正则改为包含「大学/学院」后缀；新增实体选择规则——问题含「本科/软科/陆本」或 token 以「大学/学院」结尾时，调用解析工具时传 `entity_type="undergraduate_school"`，否则默认 `applied_school`。
- **验证口径**：① M4 用例变为通过（答案含 `浙江大学` 与 `双一流/985/211`，不确定性 `low`）；② 新增回归测试 `tests/agent/test_runner.py::test_planner_resolves_chinese_undergrad_university_tier` 并断言工具参数中的 `entity_type`；③ 重跑评测，不确定性标注正确率 91.7% → 100%；④ 全量 `pytest` 90 通过。
- **结果**：修复后 M4 回答：`「浙江大学」→ 浙江大学（双一流/985/211），匹配方法 exact，置信度 1.0。`

### 3. 补齐别名与校区消歧规则（未实施，给出验证方式）

- **做法**：把 #6 人工复核中改判的写法收进别名词典（如 `ECNU→华东师范大学`、`UB→University at Buffalo--SUNY`、`ITP@NYU→New York University`、`UMD→University of Maryland, College Park`、`RPI`、`BNU→北京师范大学`），并针对「未限定校区」写法（`University of Michigan`、`University of Minnesota`）建立主校区优先规则（仍走复核，但首选项正确）。
- **验证口径**：① 实施前后重复运行 `python -m data_backend.matching.build` 比较记录级覆盖率（当前 applied 71.9%、undergrad 65.4%）；② #6 复核队列首选采纳率从 6/10 提升到 ≥9/10；③ 新增 3 条评测用例（如 `ECNU 是什么档位？`、`University of Michigan 是什么档位？`）加入 `cases.json` 后 `run_eval` 对应通过；④ 回归 `mapping` 断言的 4 项完整性检查。
- **为何本轮不做**：属于 A2 映射质量改进，不影响当前 24 条评测的通过状态；按性价比应作为下一轮迭代。

### 4. 用真实密钥执行 LLM 模式评测（未实施）

- **做法**：配置 `OPENAI_API_KEY` 与 `AGENT_MODE=llm`，对同一 24 条用例运行 LLM 路径评测（`run_eval` 增加 `--mode llm` 参数）。
- **验证口径**：① 与 fallback 对比工具选择、答案正确率、幻觉率；② 事件形状与 `results.json` 字段一致；③ 若 LLM 失败降级，确认 `mode` 如实标注为 `fallback`；④ 记录平均时延与 token 成本。
- **为何本轮不做**：评测脚本尚未实现 `--mode llm` 的评分路径，且真实模型的工具选择与输出需要单独的配额、成本与不确定性记录；本轮评测范围固定为 fallback。

## 评测局限

1. **只覆盖 fallback 模式**：24 条评测固定以 `mode=fallback` 运行，真实 LLM 工具调用未进入自动评分；LLM 路径现有 12 条 mock 测试（工具执行、事件形状、降级、轮数上限，加 5 条歧义守卫与不确定性回归）。已修复实测暴露的问题：`LLMPlanner` 不再固定 `uncertainty=low`，而是从工具信封推导（歧义/未匹配/截断/空结果 → `medium`，工具失败/未调用工具 → `high`）；模型用候选标准名查询歧义校名时守卫拒绝并降级 fallback；答案缺候选时补确定性歧义说明。手工用 `.env` 的 SenseNova 复测 `CMU 2021 年秋季的申请结果有哪些？`：`mode=llm` 按原文命中 85 条，`uncertainty=medium`（歧义 + 截断），来源 50 条。仍缺 `--mode llm` 的 24 条自动评测与平均时延/成本统计。
2. **样本量小**：24 条为课程式小评测，不能代表全部真实问法；专项覆盖了六类场景与几个典型陷阱（歧义、未匹配、缺失字段、越界、工具失败）。
3. **规则型期望值依赖数据快照**：`共 403 条`、`共 85 条`、`共 154 条`、`56.1%` 等数字来自当前数据与映射；若再改词典或参考表，需要同步更新用例期望。
4. **中文/英文混合与多轮对话未覆盖**：评测只测单轮问题；多轮记忆、追问省略主语不在当前 Agent 能力范围内。
5. **没有性能与成本指标**：本例仅测正确性与确定性；时延/成本需在真实 LLM 模式下补充。
6. **演示钩子不影响评测**：`AGENT_ARTIFICIAL_DELAY_MS` 默认 0。
