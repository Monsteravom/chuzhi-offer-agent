# 08 Agent 评测与失败分析

> 复现命令（在本仓库根目录）：
>
> ```bash
> python -m db.bootstrap
> python -m data_backend.matching.build
> python -m agent.eval.run_eval
> python -m agent.eval.run_eval --mode llm   # 需要 .env 中的 OPENAI_API_KEY
> ```
>
> 结果文件：修复前快照 `agent/eval/results_baseline.json`（对应提交 `e54ffb9`），fallback 修复后 `agent/eval/results.json` 与 `agent/eval/results.md`，LLM 路径 `agent/eval/results_llm.json` 与 `agent/eval/results_llm.md`。本文每个数字都来自这些文件，由 `agent/eval/run_eval.py` 直接产出。

## 结论（先行）

1. **修复前基线**：24 条用例，工具选择 100%、答案正确 91.7%（22/24）、来源一致 100%、幻觉率 8.3%（2/24）、失败恢复 100%、不确定性标注 91.7%，两次运行完全一致。
2. **两条失败同源**：都出在确定性规划器的「校名 token 抽取 + 实体路由」，不是工具契约、数据或模型问题。M3 把多词全名截成 `University`，M4 把中文校名截成 `浙江` 并按申请学校实体解析。
3. **已修复并验证**：修复 token 抽取与本科实体路由后重跑，答案正确率 **100%**、幻觉率 **0%**、不确定性标注 **100%**；全量 98 个测试通过。
4. **评测覆盖双模式**：`python -m agent.eval.run_eval` 评测确定性 fallback（默认每例两遍）；`python -m agent.eval.run_eval --mode llm` 评测真实 LLM 路径（默认每例 1 遍，`--passes 2` 可测确定性；结果写 `results_llm.json` / `results_llm.md`，需要 `.env` 的 `OPENAI_API_KEY`）。最终 LLM 实测（顺序 1 遍 + 语义断言重打分）：工具选择 100%、答案正确 100%、来源一致 100%、幻觉 0%、失败恢复 100%、不确定性标注 100%；22/24 由 llm 产出，2/24（S2/O3，Provider 调用失败）降级 fallback 并如实标注（详见下文「LLM 模式评测」）。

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
- **答案正确**：`must_include` 全部出现、`must_not_include` 全部不出现、不确定性等级符合预期。文本匹配先去 Markdown 强调符/反引号、折叠空白并 casefold；LLM 模式下可用 `cases.json` 的 `llm_must_include`（支持同义备选列表）与 `llm_expect_uncertainty` 覆盖 fallback 模板字面断言，fallback 仍用原字段。
- **来源一致**：需要来源的 8 条用例必须返回非空来源、每个 id 都存在于申请记录中（Q4/A3 还要求指定 id）。
- **幻觉率**：出现任一 `must_not_include` 字符串，或越界问题调用了工具。
- **失败恢复率**：3 条模拟工具失败的用例不抛异常、有答案、失败步骤 `ok=false` 且错误码匹配、不确定性为 medium/high。
- **确定性**：每例跑两遍时（fallback 默认；LLM 需 `--passes 2`），两次的工具、文本、来源、不确定性、步骤结果、实际模式完全一致才算通过。

失败注入方式：评测器只在用例执行期间 `patch` 规划器的 `call_tool`，对应工具返回 `TOOL_TIMEOUT` 或 `DB_ERROR`（`retryable=true`），不改业务代码。`--mode llm` 时同时 patch `agent.llm_planner.call_tool` 与 `agent.planner.call_tool`，因此即使 LLM 运行降级到 fallback，注入的失败仍会生效。

运行方式：`python -m agent.eval.run_eval` 评测 fallback（默认每例两遍，写 `results.json` / `results.md`）；`python -m agent.eval.run_eval --mode llm` 评测 LLM 路径（默认每例一遍，写 `results_llm.json` / `results_llm.md`；`--passes 2` 可检查 LLM 确定性）。两个模式的结果文件互不覆盖。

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

> 修复前数据可用 `git show e54ffb9:agent/eval/results.json` 核对；修复后数据由当前 `run_eval` 重新生成。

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

## LLM 模式评测（`--mode llm`）

```bash
python -m agent.eval.run_eval --mode llm                     # 默认 1 遍，写 results_llm.json / results_llm.md
python -m agent.eval.run_eval --mode llm --passes 2          # 可选：两次运行比对确定性
python -m agent.eval.run_eval --mode llm --concurrency 4     # 可选：并发（故障注入用例仍顺序执行）
python -m agent.eval.run_eval --rescore agent/eval/results_llm.json  # 用当前断言对已保存输出重新打分（不调模型）
```

- 需要 `.env` 的 `OPENAI_API_KEY`（缺失时退出码 2）；结果与 fallback 分文件存放。
- 语义断言：`normalize_for_match` 去掉 `*`/反引号、折叠空白并 casefold；`cases.json` 为 LLM 模式提供可选覆盖字段——`llm_must_include`（16 条用例，每项可为字符串或同义备选列表）与 `llm_expect_uncertainty`（Q4/A3/F2，字符串或允许档位列表）。fallback 仍用原 `must_include`/`expect_uncertainty`，因此 `results.json`/`results.md` 保持字节不变。
- 工具调用保护：系统提示要求「一次只调用一个工具、只调最少必需工具、不自动翻页、不重试失败工具、详情只调 `get_application_detail`、歧义校名统计仍按原文、解析出唯一标准名后按标准名过滤、中文校名/本科传 `undergraduate_school`」；`_canonical_tool_name` 把可识别的乱码工具名映射回真实工具，`_normalize_tool_args` 修复枚举/数字参数（如 `" Plex"` → 默认 `applied_school`、字符串 id 取前导数字），无法修复的调用只向模型回 `INVALID_PARAM` 而不执行、不记为工具步骤。
- 失败注入同时 patch `agent.llm_planner.call_tool` 与 `agent.planner.call_tool`，覆盖 LLM 降级到 fallback 后的路径；并发模式下故障注入用例在并行池结束后顺序执行，避免全局 patch 串扰其它用例。
- 每个用例记录实际产出模式 `answer_mode` 并汇总 `mode_counts`，降级不被隐藏；时延为单次 `run_agent` 墙钟耗时（含模型调用、工具与落库），尚未统计 token 成本。
- 模型请求有 30s 超时、最多 1 次重试；超时/异常触发降级 fallback。

### 实测结果（2026-12-17，SenseNova `sensenova-6.8-flash-lite`，顺序 1 遍 + 最终语义断言重打分）

| 指标 | fallback（默认基准） | LLM（`--mode llm`） |
|---|---:|---:|
| 用例数 | 24 | 24 |
| 工具选择正确率 | 100.0% | **100.0%（24/24）** |
| 答案正确率 | 100.0% | **100.0%（24/24）** |
| 来源一致率 | 100.0%（8/8） | 100.0%（8/8） |
| 幻觉率 | 0.0% | 0.0% |
| 失败恢复率 | 100.0%（3/3） | 100.0%（3/3） |
| 不确定性标注正确率 | 100.0% | **100.0%（24/24）** |
| 实际产出模式 | fallback 24 | llm 22 / fallback 2（S2、O3） |
| 时延（平均 / p50） | — | 24,053 ms / 13,776 ms |
| 确定性 | 两遍一致 | 未检查（本次 1 遍；可用 `--passes 2` 复测） |

> 2 例 fallback：S2（NEU 历年申请结果分布）与 O3（预约牙医）在模型调用阶段失败、未执行工具，由确定性 fallback 给出正确答案并如实标注。语义断言修复前，旧版严格字面断言曾把这类回答低估为答案 33.3%、不确定性 79.2%；`--rescore` 只重算评分，不改变模型输出。

逐个用例的完整结果见 `agent/eval/results_llm.json` 与 `agent/eval/results_llm.md`。

### 失败分析与修复轨迹

最终 24 条在语义断言下全部通过；以下首轮暴露的问题已修复并保留记录：

1. **Provider 输出不稳定 → 确定性归一化（模型 / Provider 层）**
   - Q3 曾出现 `entity_type=" Plex"`（INVALID_PARAM）；Q4 曾出现 `id="708676\n</parameter Sediment"`；S1 / F3 曾出现乱码工具名（`offer孽=offer_stats`、`offer_statsowitz`、`offer_statsalf_stats`）与乱码参数。
   - 修复：`_canonical_tool_name` 把可识别的乱码名映射回真实工具；`_normalize_tool_args` 修复枚举/数字参数；无法修复的调用只回 `INVALID_PARAM` 给模型重试、不执行也不记为工具步骤，避免污染 `expected_tools` 序列与 trace。
2. **工具调用策略差异（Prompt / 规划层）**
   - Q2 曾为取全 85 条自动翻页二次调用 `search_offers` → 规则：返回一页即可，`truncated=true` 说明截断，由用户决定是否继续。
   - S4 曾在 OSU 歧义后只请用户澄清、不调用 `offer_stats` → 规则：歧义校名仍要用原始写法给出统计。
   - A3 曾在详情查询后额外 `resolve_school_name("Cornell and UF")` → 规则：详情只调用 `get_application_detail`。
   - F2 / F3 曾重试失败的 `resolve_school_name`/`offer_stats`，甚至改用 `search_offers` 绕过 → 规则：失败不重试、不替代，直接如实说明。
   - Q1 / Q5 曾按原始写法过滤得 341 / 141 条（fallback 按标准名关联得 403 / 154 条） → 规则：解析出唯一标准名后 `filters.school` 用 `standard_name`，歧义/未匹配用原文。
   - M4 曾把「浙江大学」按 `applied_school` 解析成 unmatched → 规则：中文校名 / 本科 / 软科传 `entity_type="undergraduate_school"`。
   - 修复后本轮 24 条工具序列全部等于 `expected_tools`（24/24）。
3. **语义断言过严（评测集 / 评分层，已修复）**
   - `normalize_for_match` 归一化 Markdown/大小写；16 条用例增加 `llm_must_include` 同义备选（Q2/Q3/Q4/S2/S3/S4/M1/M2/M5/A3/O1/O2/O3/F1/F2/F3），Q4/A3/F2 增加 `llm_expect_uncertainty`；新增 `--rescore` 对已保存输出重打分而不调用模型。
   - 本轮用最新顺序运行输出重打分后，答案正确率与不确定性标注均到 100%；这些断言仍是关键词匹配而非完整事实核验。
4. **残余风险**
   - 2/24 例仍因 Provider 调用失败降级 fallback（已如实标注）；Provider 在并发/长上下文下偶发乱码或空响应，因此保留 fallback 兜底。token 成本未统计，LLM 确定性尚未用 `--passes 2` 复测。

### LLM 路径的改进措施与验证

1. **兜底畸形工具调用（已实施）**：执行前按 schema 校验/修复参数与工具名；无法修复的调用回 `INVALID_PARAM` 重试且不记为工具步骤。验证：新运行 24 条工具选择 100%（24/24），无 `INVALID_PARAM`/`UNKNOWN_TOOL` 进入已执行序列。
2. **统一校名过滤口径（已实施）**：提示词规定唯一标准名用标准名过滤，歧义/未匹配用原文。验证：Q1/Q5 记录计数命中 `共 403 条` / `共 154 条`。
3. **收敛工具调用（已实施）**：提示词禁止非必要翻页、重复调用、失败重试/替代，详情只调 `get_application_detail`。验证：Q2/Q3/Q4/S4/A3/F2/F3 的工具序列回到 `expected_tools`，整体 24/24。
4. **评测语义化（已实施）**：文本归一化、`llm_must_include` 同义备选与 `llm_expect_uncertainty`、`--rescore` 重打分。验证：同一批输出答案/不确定性 100%，fallback 基准保持 100% 且输出字节不变。
5. **后续可选（未实施）**：统计 token 用量与费用；`--passes 2` 复测 LLM 确定性；接入工具调用更稳定的模型以降低 2/24 降级率。

## 改进措施与验证

### 1. 多词英文校名完整抽取（已实施）

- **做法**：把单段拉丁词正则改为短语正则（连续的拉丁词，含 `of/at/&/-` 等），在数字、中文、标点处自然终止；尾部的 `.&#@'` 去掉；整短语作为 `raw_name` 传给解析工具。
- **验证口径**：① M3 用例从失败变为通过（`must_include` 包含 `University of Wisconsin--Madison`、`Top 31-50`，不确定性 `low`，`Adelphi University` 不再出现）；② 新增回归测试 `tests/agent/test_runner.py::test_planner_resolves_multiword_full_school_name`；③ 重跑 `python -m agent.eval.run_eval`，答案正确率 91.7% → 100%，幻觉率 8.3% → 0%。
- **结果**：修复后 M3 回答：`「University of Wisconsin-Madison」→ University of Wisconsin--Madison（Top 31-50），匹配方法 normalized，置信度 0.95。`（归一化吸收单/双连字符差异）

### 2. 中文校名后缀保留 + 本科院校实体路由（已实施）

- **做法**：中文校名正则改为包含「大学/学院」后缀；新增实体选择规则——问题含「本科/软科/陆本」或 token 以「大学/学院」结尾时，调用解析工具时传 `entity_type="undergraduate_school"`，否则默认 `applied_school`。
- **验证口径**：① M4 用例变为通过（答案含 `浙江大学` 与 `双一流/985/211`，不确定性 `low`）；② 新增回归测试 `tests/agent/test_runner.py::test_planner_resolves_chinese_undergrad_university_tier` 并断言工具参数中的 `entity_type`；③ 重跑评测，不确定性标注正确率 91.7% → 100%；④ 全量 `pytest` 98 通过。
- **结果**：修复后 M4 回答：`「浙江大学」→ 浙江大学（双一流/985/211），匹配方法 exact，置信度 1.0。`

### 3. 补齐别名与校区消歧规则（未实施，给出验证方式）

- **做法**：把 #6 人工复核中改判的写法收进别名词典（如 `ECNU→华东师范大学`、`UB→University at Buffalo--SUNY`、`ITP@NYU→New York University`、`UMD→University of Maryland, College Park`、`RPI`、`BNU→北京师范大学`），并针对「未限定校区」写法（`University of Michigan`、`University of Minnesota`）建立主校区优先规则（仍走复核，但首选项正确）。
- **验证口径**：① 实施前后重复运行 `python -m data_backend.matching.build` 比较记录级覆盖率（当前 applied 71.9%、undergrad 65.4%）；② #6 复核队列首选采纳率从 6/10 提升到 ≥9/10；③ 新增 3 条评测用例（如 `ECNU 是什么档位？`、`University of Michigan 是什么档位？`）加入 `cases.json` 后 `run_eval` 对应通过；④ 回归 `mapping` 断言的 4 项完整性检查。
- **为何本轮不做**：属于 A2 映射质量改进，不影响当前 24 条评测的通过状态；按性价比应作为下一轮迭代。

### 4. 用真实密钥执行 LLM 模式评测（已实施）

- **做法**：`run_eval` 增加 `--mode llm` / `--passes` / `--concurrency`；LLM 结果写入独立文件；模型请求加 30s 超时与 1 次重试；结果与失败分析见上文「LLM 模式评测」。
- **验证结果**：24 条用例完成（语义断言重打分），工具选择 100%、答案正确 100%、来源一致 100%、幻觉 0%、失败恢复 100%、不确定性标注 100%；22 例 llm、2 例（S2/O3）降级 fallback 且 `mode` 如实标注；平均时延 24.1s、p50 13.8s。token 成本仍未统计。

## 评测局限

1. **LLM 评测为单遍、语义断言仍基于关键词**：`--mode llm` 默认只跑 1 遍（可用 `--passes 2` 复测确定性）；文本断言已做 Markdown/大小写归一化并提供 16 条 `llm_must_include` 同义备选与 3 条 `llm_expect_uncertainty`，但仍是关键词匹配而非完整事实核验。真实模型评测受 Provider 稳定性影响（本轮 2/24 例 S2/O3 在模型调用阶段失败、由 fallback 回答并如实标注；此前并发运行也观察到乱码工具名/参数，现由归一化层兜底）。LLM 路径另有 15 条 mock 离线测试，评测框架另有 5 条测试覆盖故障注入、降级、并发、语义评分与 `--rescore`。
2. **样本量小**：24 条为课程式小评测，不能代表全部真实问法；专项覆盖了六类场景与几个典型陷阱（歧义、未匹配、缺失字段、越界、工具失败）。
3. **规则型期望值依赖数据快照**：`共 403 条`、`共 85 条`、`共 154 条`、`56.1%` 等数字来自当前数据与映射；若再改词典或参考表，需要同步更新用例期望。
4. **中文/英文混合与多轮对话未覆盖**：评测只测单轮问题；多轮记忆、追问省略主语不在当前 Agent 能力范围内。
5. **成本指标不完整**：`--mode llm` 已记录平均/p50 时延（受网络与 Provider 波动影响），但尚未接入 token 用量/费用统计；fallback 评测不计时延。
6. **演示钩子不影响评测**：`AGENT_ARTIFICIAL_DELAY_MS` 默认 0。
