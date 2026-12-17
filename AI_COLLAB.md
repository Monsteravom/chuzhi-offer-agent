# AI_COLLAB — 人机协作记录

> 题目要求的所有提交必须附 `AI_COLLAB.md` 作为协作证据。本文件记录本次「留学业务 Agent」笔试题中，人与 AI（Claude Code，运行在带文件读写/命令执行能力的 harness 中）如何分工、哪些 AI 输出被修正或拒绝、能力边界与可复现方法，并附一次来自真实运行的完整脱敏 tool trace。
>
> 环境：Python 3.13.9、PostgreSQL 16.16（Docker）、Node v26.14.0；`.env` 配置了 OpenAI 兼容接口（SenseNova，`mode=llm` 可实测），自动化测试仍用 mock、不依赖网络；24 条评测默认跑确定性 fallback，`--mode llm` 评测真实 LLM 路径（最终 SenseNova 实测：工具选择 100%、答案 100%、来源 100%、幻觉 0%、失败恢复 100%、不确定性 100%，22 llm / 2 降级 fallback；详见 `agent/08_agent_eval.md`「LLM 模式评测」）。

---

## 1. 任务拆解与人工判断边界

| 阶段 | 交给 AI 的工作 | 必须由人判断/拍板 | 为什么这样分工 |
|---|---|---|---|
| 审题与事实盘点 | 读题、跑 profiling 脚本统计 9,191 条记录的缺失率/取值分布/精确匹配率 | 选题（A2+B1+C2）、6 小时上限、优先级 | 统计事实可由代码复核；投入多少、做什么方向是人的取舍 |
| 方案设计 | 给出选项与推荐（匹配四层漏斗、SSE 协议、只读工具契约） | 技术选型（PostgreSQL 而非 SQLite、SSE 而非非流式）、`Waiting` 口径、歧义绝不静默裁定 | AI 只能给建议；涉及「背锅」的口径与成本判断由人决定 |
| 校名匹配 | 写规范化、词典、模糊层、测试；生成复核抽样表与候选建议 | **30 条人工复核的最终裁定**；否决 AI 的系统首选 9 处 | 校名歧义的误配成本需要业务判断；AI 首选在复核队列只有 6/10 的采纳率 |
| Agent 与工具 | 写工具、规划器、SSE 服务、测试与失败注入 | 工具边界（只读、无任意 SQL）、是否允许 LLM 直答 | 权限、注入与成本边界是产品决策 |
| 前端 | 写 Vite+React 页面、SSE 解析、状态与走查 | 信息层级、不确定性如何展示、是否可重试 | 交互取舍需要人对用户体验负责 |
| 评测与文档 | 生成 24 条评测用例初稿、评分脚本、报告初稿 | 确认期望答案、判断哪些失败要修、最终提交 | AI 的预期可能错（见 §3 NEU 档位误猜）；提交人对结论负责 |

**人工判断的最低门槛**：所有最终数字必须能对应到一条可执行命令或代码（见 §8）；所有歧义校名必须留给人签字（`school_mapping_review.csv`）；AI 生成的代码和文档需要能被解释与独立复现（关键逻辑见 §6）。

---

## 2. 关键 Prompt 记录（6 条）

### P1 — 审题与第一轮刺探

- **原文**：`/grill-with-docs 你先来看一下面试题说明，其中包含了总体需求和详细的三个任务（这三个任务也有可选方向）`
- **设计意图**：让 AI 先完整读题并自己跑数据事实，不要凭印象提方案；用设计树逐轮把决策问清楚。
- **AI 的输出质量**：AI 先读了 `面试题说明.md` 与三份数据并跑了 profiling（9,191 行 / 20 字段、精确匹配 36%/17%、`Waiting` 269 条、疑似重复 1,343 行等），然后提出 7 个问题并给了推荐。事实部分可信；推荐部分有两个被否决（SQLite、非流式，见 §3）。AI 还发现了 `result_school_country` 是常量字段、`graduate_school_name` 99.96% 为空。
- **如何改进**：用户回答「Q5 使用PostgreSQL；其余全同意」「Q13 我需要SSE流式输出；其余都同意」后，AI 把 PostgreSQL 从可选变主方案（`docker-compose.yml` pin `postgres:16`）、把 SSE 写成 ADR-0003 的固定事件顺序，并在后续所有 ticket 里贯彻。

### P2 — 固化规格

- **原文**：`/to-spec`
- **设计意图**：把多轮 grill 的结论压成可施工的 spec，不在新会话里重问一遍。
- **AI 的输出质量**：AI 产出 `.scratch/offer-agent/spec.md`（35 条 user stories、匹配/工具/SSE/前端实现决策、两个测试缝、Out of Scope）。质量高；但 AI 在写 spec 前主动确认测试缝，得到了用户「两个缝（推荐）」的确认，避免了先写实现后补测试。
- **如何改进**：早期 `checks.sql` 曾把覆盖率下限写成唯一名口径 ≥90%/≥65%；#5 实测发现唯一名口径不可达（840 个未匹配名多为海本/一次性错拼/非校名输入），改为记录级 70%/65% 并在 #5 关闭评论存档原始期望（见 §3）。

### P3 — 拆 ticket（被要求细化）

- **原文**：`/to-tickets` → 用户反馈「粒度偏粗」→ `粒度合适，按这个发布`
- **设计意图**：把 spec 拆成一张张 tracer bullet，每张可独立验证。
- **AI 的输出质量**：第一版只拆了 9 张，颗粒偏粗（一张里含多层）。用户指出后，AI 重拆成 19 张（01–19），每张带 Blocked by / 验收清单；用户确认后按本地 `.scratch/offer-agent/issues/` 发布。
- **如何改进**：认识是「第一版按层切，第二版按垂直切片切」；19 张的依赖链精确到「01→02→…→07」「08→09→10→11，12 与 13 并行」等。

### P4 — 仓库 Issue 与 GitHub 对齐

- **原文**：`/ask-matt` 参数 `github仓库中并未提交对应的issues`
- **设计意图**：用户发现 GitHub 仓库里没有 issue，指出 AI 之前按本地 markdown tracker 发布的选择与实际不符。
- **AI 的输出质量**：AI 之前确实按 `/setup-matt-pocock-skills` 选了本地 tracker，把 ticket 写进 `.scratch/` 而没有创建 GitHub Issue。被指出后 AI 做了三件事：写脚本把 19 张票同步为 GitHub Issues #1–#19（带 `ready-for-agent` 标签与原生 blocked-by 关系，并逐条验证 `blocked_by` 数量）；把 `docs/agents/issue-tracker.md` 与 `CLAUDE.md` 切到 GitHub；补了标签词表（含 `wontfix`）。后续所有 ticket 都直接在 GitHub 跟踪（提交 `f638fe5`）。
- **如何改进**：用户早先选择了「Local markdown（推荐）」，但仓库要求最终在 GitHub 上可见；说明「tracker 选择」需要和交付/协作对象绑定，不能只看本机方便。

### P5 — 逐票施工 + 两轴 code review

- **原文**：`/implement #1`
- **设计意图**：按 ticket 交付，每张票跑 `tdd` 红绿循环并在完成前跑 `/code-review`（Standards 轴 + Spec 轴）。
- **AI 的输出质量**：实现本身一次通过；code review 两个子代理发现了真实问题：`sha256sum -c data/SHA256SUMS` 在仓库根目录跑不通（文件内是裸文件名，AI 之前的关闭评论声称通过，不属实）、缺少「一条命令」基线、发布脚本漏 `wontfix`、两套 SQL 切分方式等。AI 修复并提交 `014078e`，在 #1 追加评论纠正记录。
- **如何改进**：从此约定「报告里的每个数字必须由命令复核」，后续每张票都用同样的 seam 测试 + review 流程。

### P6 — 评测集先行

- **原文**：`开始 #16`
- **设计意图**：把「没有评测集的 Agent 怎么知道它变好了」落成 24 条用例 + 自动评分。
- **AI 的输出质量**：AI 先探测规划器真实行为再写期望，避免期望与实现脱节；基线跑出工具选择 100%、答案 91.7%、幻觉 8.3%，并把 2 个真实失败（M3 多词全名、M4 中文校名）暴露出来。随后 `继续 #17` 中 AI 修复了规划器 token 抽取与实体路由，答案 91.7%→100%、幻觉 8.3%→0%。
- **如何改进**：评测暴露的问题比「报告看起来完整」更有价值；AI 在 #17 的报告里如实记载 before/after 与局限（当时只覆盖 fallback，后来已补 `--mode llm` 与语义断言修复）。

---

## 3. 被修正、补充或拒绝的 AI 输出

| # | AI 的输出/建议 | 怎么发现的 | 问题 | 处理 |
|---|---|---|---|---|
| 1 | 推荐 **SQLite** 作为运行库（零配置、便于复现） | 用户在 Q5 直接否决 | 与题目推荐 PG/MySQL 8 不符，且用户要求真实 PostgreSQL | 改用 `postgres:16` Docker Compose（healthcheck、命名 volume）；`db/bootstrap.py` 等全部适配 PG |
| 2 | 推荐 **非流式** `POST /api/chat` JSON | 用户在 Q13 直接否决，要求 SSE 流式 | 前端需要实时展示工具轨迹与增量回答 | 改为 SSE 固定事件顺序（`meta→tool_start/tool_end→delta→sources→uncertainty→done`），前端 `fetch + ReadableStream` 解析，写入 ADR-0003 |
| 3 | #1 关闭评论声称 `sha256sum -c data/SHA256SUMS` 通过 | code-review Spec 轴子代理在仓库根目录实际执行失败 | `SHA256SUMS` 里是裸文件名，只能 `cd data` 后跑；这是不实的验收声明 | SHA256SUMS 改为根相对路径；在 #1 追加评论纠正；修复提交 `014078e` |
| 4 | L1 精确索引把 `Taizhou University` 解析为「泰州学院」 | TDD 测试断言歧义时发现（软科参考数据中台州学院与泰州学院共用英文名；五邑大学与武夷学院共用 `Wuyi University`） | 同名参考静默覆盖，违反 ADR-0001（歧义不静默裁定） | 精确索引也改成碰撞检测：多候选 → `needs_review=true`、标准校名留空；后续所有词典条目加载时强校验目标存在 |
| 5 | 复核队列的系统首选候选（如 `University of Michigan→Flint 0.889`、`Chicago→Loyola`、`University of Minnesota→Maine`、`Bentley→Belmont/Bradley`） | 30 条人工复核逐条审阅，**人工推翻 9 处**；系统首选采纳率仅 6/10 | 模糊首选把校区/同名城市排错，甚至指向不存在的参考校 | 人工裁定写回为 `match_method=manual`，改判时刷新档位；复核结论写入 `school_mapping_review.csv`，并在 03_mapping.md 披露 |
| 6 | 单测里写 `NEU` 档位为 `Top 31-50` | 运行测试失败（实际是 `Top 51-100`） | AI 凭印象写了期望值 | 以参考数据 `school_rank.json` 为准改正测试；不再手写未经核对的数字 |
| 7 | Agent 搜索测试「通过」 | 后续详情测试失败，发现测试库未构建 `school_mapping`，view 为空，搜索退化成空集恒真 | 空映射下的假通过会掩盖真实故障 | 加 `tests/agent/conftest.py` 自动构建映射，测试不再空转 |
| 8 | 评测 M3/M4 的规划器行为 | `python -m agent.eval.run_eval` 基线失败 | 全名被截成 `University` 误报 Adelphi；中文校名截成 `浙江` 且默认申请学校实体 | 修复 token 抽取（多词拉丁短语/保留大学学院后缀）与实体路由；加 2 条回归测试；重跑评测 100% |
| 9 | 工具契约声称超时返回 `TOOL_TIMEOUT` 可重试信封 | 自查时直接给 `call_tool` 挂慢工具探测 | `run_with_timeout` 抛的是内置 `TimeoutError`，而 `call_tool` 只捕获 `psycopg` 异常，超时会直接冒泡崩溃；原测试只断言 `run_with_timeout` 抛 `TimeoutError`，没有走 `call_tool`，属于测试盲区 | 在 `call_tool` 捕获 `TimeoutError` 并返回 `TOOL_TIMEOUT`（`retryable=true`）；把单测改为经 `call_tool` 断言信封 |
| 10 | LLM 路径对歧义校名的处理与不确定性标注 | 用 `.env` 的 SenseNova 在 `mode=llm` 下实跑 `CMU 2021 年秋季的申请结果有哪些？`，回答「没有记录」而原文实际 85 条，且 `uncertainty` 恒为 `low` | 模型用候选标准名调用 `offer_stats` 得到空集后误答；`LLMPlanner` 把不确定性硬编码为 `low`，没有利用工具返回的歧义/截断/失败证据 | 系统提示补歧义规则；新增 `_Evidence` 证据跟踪与 `_uncertainty_for` 确定性标注；`_ambiguity_guard` 拒绝用候选标准名查询歧义校名并降级 fallback；答案缺候选时补歧义说明；新增 5 条 mock 回归测试；复测真实模型命中 85 条、`medium` |
| 11 | LLM 路径工具选择正确率偏低（修复前 66.7%，8/24 工具序列不匹配） | 分析 `results_llm.json` 失败步骤并核对数据库 `agent_step` 参数 | 模型自动翻页、额外解析详情页、重试失败工具、对歧义只澄清不统计；Provider 偶发乱码工具名/参数（`INVALID_PARAM`/`UNKNOWN_TOOL`） | 系统提示新增工具调用纪律（一次一个、最少工具、不自动翻页、不重试失败工具、详情只调 `get_application_detail`、歧义仍按原文统计、解析出唯一标准名后按标准名过滤、中文校名/本科用 `undergraduate_school`）；新增 `_canonical_tool_name`/`_normalize_tool_args` 归一化乱码名、枚举与数字参数，无法修复的调用回 `INVALID_PARAM` 让模型重试且不记为工具步骤；新增 3 条 mock 测试（共 98）；最终重跑 24 条：工具选择 100%、答案 100%（语义断言）、22 llm + 2 fallback；详见 `agent/08_agent_eval.md` |

### 两次「人拒绝 AI 建议」的过程（明确记录）

1. **SQLite → PostgreSQL**：AI 在 7 问里的推荐答案是「Python + SQLite 做运行态（零配置、可复现）」。用户回复「Q5 使用PostgreSQL；其余全同意」。不同意的理由是题目要求 SQL 方言注明且推荐 PostgreSQL/MySQL 8，使用真实 PostgreSQL 更贴近题面与生产。最终做法：引入 `docker-compose.yml`（`postgres:16`、健康检查、命名 volume、`.env.example`），`python -m db.bootstrap` 等一键启动；所有 SQL 以 PostgreSQL 语法为准。
2. **非流式 → SSE 流式**：AI 推荐「非流式 `POST /api/chat` 返回 JSON，先不做 token 流式」。用户回复「Q13 我需要SSE流式输出；其余都同意」。不同意的理由是 C2 要求实时展示 tool trace、来源引用和不确定性，非流式无法边跑边展示。最终做法：SSE 事件协议 + `fetch`/`ReadableStream` 解析 + 心跳 + 断开取消（状态 `cancelled`）；并在浏览器实测两次流式问答。

### 30 条人工复核：人对 AI 的「签字否决」

人工复核（10 自动通过 / 10 复核队列 / 10 未匹配，`seed=42`）中，AI 预填的建议被人工改判 9 处并在 `school_mapping_review.csv` 中记录理由与时间。结果：fuzzy 自动通过精确率 10/10；复核队列可解性 9/10（Bentley 保持未匹配）；未匹配可回收 5/10。这条流程本身就是「AI 不背结论、人签字」的样本。

---

## 4. AI / Harness 的能力边界

### 适合交给 Agent 的任务

- 读写文件、批量搬移/生成代码骨架、运行命令并读输出（profiling、SQL、测试）。
- 生成初稿：spec、ticket、报告、测试用例初稿、迁移脚本。
- 机械重复但需要一致性的工作：重建映射、导出 CSV、反复跑同一评测脚本。

### 不适合交给 Agent 的任务（本任务中的边界）

- **模糊业务定义**：`Waiting` 是否算负样本、`AD无奖/AD小奖/Offer` 如何合并、`Target` 定义 —— 由人确定口径（本题采用 Waiting 单列、不计入默认录取率分母，并在 `offer_stats` 与 `GLOSSARY.md` 写明）。
- **需要背锅的结论**：录取率的业务解读、误配成本、最终提交判断 —— 人确认。
- **隐私数据**：9,191 条申请自由文本可能包含个人信息，提交前脱敏；工具返回只展示聚合与记录 id；不把全量数据塞给模型「看一眼」。公开仓库已通过 `git filter-repo` 从全部历史移除 `data/` 原始数据（保留 `data/README.md` 与 `SHA256SUMS` 校验哈希），原始文件仅在本地/笔试材料中按需放置且被 `.gitignore` 忽略。
- **强确定性计算**：所有数字必须由 SQL/脚本/测试复核，不能靠模型口算或记忆；`AI_COLLAB` 中的数字都给出处（§8）。

### 上下文长度、工具调用、执行环境、模型版本、温度与随机性

- **上下文**：原始 `application_details.json` 7.1 MB，不可整段进上下文；用 profiling 聚合、工具信封（50 行上限）与数据库聚合代替；LLM 路径（`agent/llm_planner.py`）只接收系统提示、工具 schema 与封顶后的工具返回（测试断言每次请求 <100 KB、单条消息 <50 KB）。
- **成本边界**：不把全量数据喂模型（每次请求 <100 KB）、工具返回封顶 50 行、LLM 最多 6 轮、单工具 5 秒超时——从输入量和调用次数两侧限制 token 与时间成本；`.env` 已配置 SenseNova 接口，`--mode llm` 评测会记录时延（本次 24 条平均 24.1s / p50 13.8s），但尚未统计 token 用量与费用成本。
- **LLM 输出不能直接当事实（已发现并修复）**：早期用 `.env` 的 SenseNova 在 CLI 实测 `CMU 2021 年秋季的申请结果有哪些？` 时，模型用两个标准候选名调用 `offer_stats` 得到空集后回答「没有匹配的申请记录」（原文 `CMU` 实际有 85 条），且 `LLMPlanner` 固定标注 `uncertainty=low`。修复：系统提示明确歧义规则（列出候选、按原文检索、不得用候选标准名）；`LLMPlanner` 从工具信封确定性推导 `uncertainty`（歧义/未匹配/截断/空结果 → `medium`，工具失败/未调用工具 → `high`）；用候选标准名检索歧义校名的调用由 `_ambiguity_guard` 拒绝并降级 fallback；答案缺候选时确定性补歧义说明。随后把 `--mode llm` 接入 24 条自动评测（默认 1 遍、独立结果文件、故障注入覆盖 `llm_planner` 与降级后的 `planner`、记录 `answer_mode`/时延）。针对首轮暴露的工具选择问题（自动翻页、详情页额外解析、重试失败工具、歧义只澄清不统计、raw vs 标准名口径、Provider 乱码工具名/参数），加了两层修复：① 系统提示新增工具调用纪律（一次一个、最少工具、不自动翻页、不重试失败工具、详情只调 `get_application_detail`、歧义统计仍按原文、解析出唯一标准名后按标准名过滤、中文校名/本科传 `undergraduate_school`）；② 新增 `_canonical_tool_name`/`_normalize_tool_args` 归一化乱码工具名、枚举与数字参数，无法修复的调用回 `INVALID_PARAM` 给模型重试且不记为工具步骤，并补 3 条 mock 测试（`test_llm.py` 共 15 条，总计 98）。评测断言也做语义化（Markdown/大小写归一化 + 16 条用例 `llm_must_include` 同义备选 + Q4/A3/F2 的 `llm_expect_uncertainty` + `--rescore` 重打分，不调用模型）。最终 SenseNova 顺序重跑 24 条（1 遍 + 重打分）：工具选择 100%、答案正确 100%、来源一致 100%、幻觉 0%、失败恢复 100%、不确定性 100%；22/24 由 llm 产出、2/24（S2/O3）因 Provider 调用失败降级 fallback 并如实标注；时延平均 24.1s / p50 13.8s。详见 `agent/08_agent_eval.md`。
- **工具调用**：只读 4 个工具（`resolve_school_name`、`search_offers`、`offer_stats`、`get_application_detail`）；LLM 路径最多 6 轮工具调用；单次调用超时 5 秒、行数上限 50；失败统一错误包并标记 `retryable`。
- **执行环境**：Windows 11 + Git Bash、Docker Desktop（PostgreSQL 16 容器）、Python venv；Windows 控制台 GBK 编码导致过 `UnicodeEncodeError`，CLI 强制 UTF-8；`localhost` 解析在本机每连接卡 21 秒，统一用 `127.0.0.1`。
- **模型版本 / 温度**：LLM 使用 OpenAI 兼容接口（默认 `OPENAI_BASE_URL=https://api.deepseek.com/v1` / `deepseek-chat`；当前 `.env` 指向 SenseNova `sensenova-6.8-flash-lite`，`temperature=0`）；模型名通过 `OPENAI_MODEL` 配置；fallback 规划器完全确定性。
- **随机性**：复核抽样固定 `seed=42`；fallback 评测每例跑两遍比对签名确认结果一致；LLM 评测默认 1 遍（`--passes 2` 可测确定性）；数据库 `now()` 是事务级时间戳（顺序不稳定），测试改用稳定条件。

### 如何确认 Agent 真的读取了文件、执行了代码，而不是「根据上下文猜」

- 每个断言都要求**命令输出**：行数 9,191/382/839 来自 `python -m db.seed` 与 `db.run_checks`；匹配覆盖率来自 `data_backend/matching/build.py`；评测分数来自 `agent.eval.run_eval` 写出的 `results.json`（`--mode llm` 写 `results_llm.json`）；`pytest` 98 个用例只有真的建库、真的查库才通过。
- 工具调用有**落库证据**：`agent_run` 与 `agent_step` 记录每次运行的 `run_id`、工具名、参数、`ok`、行数、耗时、摘要；可通过 `GET /api/runs/{id}` 重取（本文件 §5 的 trace 即来自数据库）。
- 对 AI 自己的声明保持怀疑：code review 子代理会拿 diff 和验收标准对照；报告数字要与 SQL 结果核对（#1 的 SHA256SUMS 不实声明就是被这条抓到的）。

### 工具调用失败、上下文截断或任务中断时的恢复策略

- **工具失败**：工具返回统一信封 `{ok:false,error_code,message,retryable}`；`TOOL_TIMEOUT`/`DB_ERROR` 可重试，规划器降级为诚实回答（「检索工具出错：…」+ high 不确定性），不崩溃；测试覆盖 F1/F2/F3。
- **模型失败/超时**：单次模型请求 30s 超时、最多 1 次重试；`LLMPlannerError` 触发降级到确定性规划器，并把 `agent_run.mode` 与 SSE `done.mode` 改标为 `fallback`，不冒充 LLM 输出。
- **上下文截断**：长任务通过持久化载体续接：GitHub Issues #1–#19（每张带验收清单与阻塞边）、`.scratch/offer-agent/spec.md`、`GLOSSARY.md`、`docs/adr/`；重开会话按 ticket 读，不依赖模型记忆。
- **任务中断**：SSE 客户端断开后服务端把运行记为 `cancelled`（heartbeat 周期内落定，前端轮询确认）；不做断点续传，重试即重发整问并保留历史。数据库 seed 幂等（`TRUNCATE` 后重载），人工复核裁定跨 `build_all` 重建保留（`preserve_reviewed=True`）。
- **人工任务中断**：复核表可随时继续填；`review --apply` 只写已填行。

### 可复现保障

- **版本与依赖**：`requirements.txt`（psycopg[binary]、rapidfuzz、fastapi、openai 等 pin 主版本）、`frontend/agent_chat/package-lock.json`、`docker-compose.yml` 固定 `postgres:16`；原始数据 `data/SHA256SUMS`。
- **命令**：`docker compose up -d` → `python -m db.bootstrap` → `python -m data_backend.matching.build` → `python -m data_backend.matching.review --apply` → `pytest` → `python -m agent.eval.run_eval` → `npm --prefix frontend/agent_chat run build`。
- **种子与温度**：复核抽样 `seed=42`；LLM `temperature=0`；fallback 评测两次签名比对（LLM 默认 1 遍，可用 `--passes 2`；语义断言重打分用 `--rescore`）。
- **Prompt 记录**：本文件 §2 记录了 6 条关键 prompt 的原文与迭代；会话中的 slash command 与用户指令按时间顺序保留在工作记录中（本文件即摘要）。

---

## 5. 完整 Tool Trace（脱敏）

> 来源：本地 PostgreSQL `agent_run` / `agent_step` 表（`run_agent` 写入，`GET /api/runs/{id}` 可重取）。以下为真实运行记录，仅含公开数据集记录 id 与聚合数字，不含任何姓名、联系方式或账号；问题文本为公开测试问题。时长取数据库记录毫秒值。两个 `run_id` 为修复工具超时契约后在当前本地库重新生成，可用 `GET /api/runs/{id}` 重取；若重建数据库卷，`run_id` 会变化，可用 `AGENT_MODE=fallback python -m agent.cli "<问题>"` 重放（Trace B 的故障注入与 `run_eval` 的 F3 相同）。

### Trace A：正常问答（歧义处理）

- **run_id**：`90348695-cd9c-4113-89fd-8de1ce57307d`
- **模式**：`fallback`；**状态**：`ok`；**问题**：`CMU 2021 年秋季的申请结果有哪些？`
- **入口**：`POST /api/chat`（同一轨迹也可由 `AGENT_MODE=fallback python -m agent.cli "CMU 2021 年秋季的申请结果有哪些？"` 产生）

| 步骤 | 工具 | 目的 | 参数 | 返回 | 状态 / 耗时 |
|---|---|---|---|---|---|
| 1 | `resolve_school_name` | 判断 `CMU` 能否唯一对应标准校名与档位 | `{"raw_name": "CMU", "entity_type": "applied_school"}` | `standard_name=null`，`match_method=alias`，`needs_review=true`，`candidates=[Carnegie Mellon University, Central Michigan University]` | ok / 22 ms |
| 2 | `search_offers` | 按原文 `CMU` + 年份学期筛选申请记录 | `{"filters": {"school": "CMU", "admission_year": "2021", "admission_semester": "Fall"}}` | `total=85`，返回 10 行（`row_count=10`，`truncated=true`）；来源 id：`#708676, #709707, #713282, #714198, #714491, #714791, #714813, #716240, #716534, #718149` | ok / 27 ms |

**处理与「修正」**：步骤 1 返回歧义后，规划器按 ADR-0001 **没有替用户选择** Carnegie Mellon 或 Central Michigan，而是把「可能指多所学校」写入回答并用原文 `CMU` 检索；步骤 2 命中 85 条、单次上限 10 条被截断，回答明确写「共 85 条，显示前 10 条」，不确定性设为 `medium`（原因：校名缩写存在歧义，按原文检索）。**无失败步骤**。

最终回答（节选）：`「CMU」可能指多所学校：Carnegie Mellon University、Central Michigan University。以下结果按原文「CMU」检索，未替你选择其中之一。检索到（共 85 条，显示前 10 条）：- #708676 CMU | INI-MSIN | 结果 AD无奖 | 2021 Fall …`

### Trace B：工具失败与降级（评测 F3 的故障注入运行）

- **run_id**：`e350880f-116c-45f9-9546-2866a77a01a1`
- **模式**：`fallback`；**状态**：`ok`（回答降级但运行未崩溃）；**问题**：`CMU 的录取率是多少？`
- **故障说明**：评测脚本对 `agent.planner.call_tool` 做了临时替换，仅让 `offer_stats` 返回 `TOOL_TIMEOUT`（`retryable=true`），用于验证失败恢复路径（`agent/eval/cases.json` 的 F3）；业务代码未改。

| 步骤 | 工具 | 目的 | 参数 | 返回 | 状态 / 耗时 |
|---|---|---|---|---|---|
| 1 | `resolve_school_name` | 解析 `CMU` | `{"raw_name": "CMU", "entity_type": "applied_school"}` | 歧义：`needs_review=true`，候选 Carnegie Mellon / Central Michigan | ok / 16 ms |
| 2 | `offer_stats` | 按学校聚合申请结果与录取率 | `{"group_by": "school", "filters": {"school": "CMU"}}` | 错误信封：`ok=false, error_code=TOOL_TIMEOUT, message="tool timed out", retryable=true` | **失败** / 0 ms |

**失败与恢复**：规划器捕获失败后返回「统计工具出错：tool timed out」，不确定性 `high`，`agent_step` 保留失败记录（`ok=false`、错误码 `TOOL_TIMEOUT`），未抛异常、未伪造数字。前端可显示失败步骤并允许重试（F3 用例判定失败恢复通过）。

### 评测驱动的修复轨迹（M3 / M4，来自 `results_baseline.json` → `results.json`）

| 用例 | 修复前（真实运行） | 修复后（真实运行） |
|---|---|---|
| M3 `University of Wisconsin-Madison 是什么档位？` | 1 步 `resolve_school_name(raw_name="University")` → 误报 `Adelphi University` 等歧义，`medium` | 1 步 `resolve_school_name(raw_name="University of Wisconsin-Madison")` → `University of Wisconsin--Madison（Top 31-50），normalized，0.95`，`low` |
| M4 `浙江大学是什么层次？` | 1 步 `resolve_school_name(raw_name="浙江")` → `未能识别「浙江」对应的学校。`，`medium` | 1 步 `resolve_school_name(raw_name="浙江大学", entity_type="undergraduate_school")` → `浙江大学（双一流/985/211），exact，1.0`，`low` |

---

## 6. 关键逻辑自述（可独立解释）

- **匹配漏斗**（`data_backend/matching/resolver.py`）：L1 精确 → L2 规范化（NFKC + casefold + 折叠标点）→ L3 别名词典（一个别名多行 = 多目标）→ L4 rapidfuzz（仅 ≥5 字符，≥0.95 且分差 ≥0.05 自动通过，0.80–0.95 进复核，分数中段或边界均不静默裁定）→ 人工（`match_method=manual`）。索引按 `standard_name` 碰撞检测，同名参考（台州/泰州等）进复核。
- **工具契约**（`agent/tools.py`、`agent/tool_contract.md`）：4 个只读工具，统一信封 `{ok, data, error_code, message, retryable}`；参数白名单 + required 校验；行数上限 50；5 秒硬超时并 `conn.cancel()`（`call_tool` 将 `TimeoutError` 与 `QueryCanceled` 都映射为 `TOOL_TIMEOUT`，`retryable=true`，并有经 `call_tool` 的单测）；空结果是成功空集；`offer_stats` 的录取率 = (Offer + AD)/(申请数 − Waiting)，Waiting 单列不计分母。
- **规划器**（`agent/planner.py`、`agent/llm_planner.py`）：fallback 规则路由（resolve / search / stats / detail / 拒答）；LLM 路径 OpenAI 兼容、temperature=0、最多 6 轮工具调用，只给 schema 与工具信封；失败降级并改标 `fallback`。LLM 的 `uncertainty` 由 `_Evidence`/`_uncertainty_for` 从工具信封推导（失败或未调工具 → `high`；歧义/未匹配/截断/空结果/待复核 → `medium`）；`_ambiguity_guard` 拒绝用候选标准名检索歧义校名（触发即降级 fallback），`_with_ambiguity_notice` 补确定性歧义说明。
- **SSE 服务**（`agent/server.py`）：工作线程 + 队列生成器，事件固定顺序 `meta → tool_start/tool_end → delta → sources → uncertainty → done`，10s 心跳；客户端断开在心跳周期后记为 `cancelled`；`GET /api/runs/{id}` 重取轨迹，`GET /api/records/{id}` 核对来源。
- **评测**（`agent/eval/run_eval.py`）：24 条用例、六类场景；fallback 每例跑两遍比对签名且 `results.json` 跨运行字节一致；`--mode llm` 默认 1 遍（`--passes 2` 测确定性），支持 `--concurrency` 并发与 `--rescore` 重打分；LLM 使用语义断言（归一化 + `llm_must_include` 同义备选 + `llm_expect_uncertainty`），记录 `answer_mode`/`mode_counts` 与平均/p50 时延（token 成本未统计）。

---

## 7. 如果重来一次，会如何调整任务拆解与 prompt

1. **先确认外部依赖再拆 spec**：如果一开始就问清「最终是否要推到 GitHub / 是否有模型 key」，就不会出现本地 tracker 事后迁移、以及最初评测只覆盖 fallback 的遗憾（后来补了 `--mode llm` 与语义断言修复）。下次在 P1 的 grill 问题里加入「交付载体与密钥可用性」一项。
2. **评测前置到 Agent 第一张票之后**：M3/M4 的 token/实体缺陷如果早一点用 24 条评测暴露，就不必拖到 #17；下次在 #8/#9 完成后立刻建最小评测集（哪怕只有 12 条），后续每张票都跑一遍回归。
3. **prompt 里显式要求「期望值先查数据再写」**：NEU 档位被 AI 凭印象写成 `Top 31-50`（实际 `Top 51-100`）说明测试期望也需要事实来源；后续所有测试数值都从数据库/SQL 读出后再固化。
4. **把「报告数字→命令」写进每个文档模板**：03_mapping.md 的每段带复现命令非常有效，应在 spec 阶段就作为强制格式，而不是事后补。
5. **人工复核流程再早一点**：复核表与写回机制在 #6 才建，若在 #3/#4 词典设计时就预留「待复核可签字表」，能减少一次沟通往返并让别名质量更早可见。

---

## 8. 数字出处（全部可复现）

| 数字/结论 | 出处命令或文件 |
|---|---|
| 9,191 申请记录 / 382 申请学校参考 / 839 软科院校 | `python -m db.bootstrap`；`db/checks/core.sql` |
| 覆盖率 applied 71.9% / undergrad 65.4%（记录级） | `python -m data_backend.matching.build`；`python -m db.run_checks mapping`；`data_backend/03_mapping.md` |
| 30 条复核：fuzzy 自动通过 10/10、复核可解 9/10、未匹配可回收 5/10；人工推翻 9 处 | `python -m data_backend.matching.build` 后 `python -m data_backend.matching.review --generate/--apply`；`data_backend/school_mapping_review.csv` |
| 评测修复前 91.7% / 8.3% | `agent/eval/results_baseline.json`（提交 `e54ffb9`）；`git show e54ffb9:agent/eval/results.json` |
| 评测修复后 100% / 0% | `python -m agent.eval.run_eval` → `agent/eval/results.json`、`agent/eval/results.md` |
| LLM 路径 24 条评测（最终语义断言重打分）：工具选择 100% / 答案 100% / 来源 100% / 幻觉 0% / 失败恢复 100% / 不确定性 100%；22 llm + 2 fallback；时延 avg 24.1s / p50 13.8s | `python -m agent.eval.run_eval --mode llm` → `agent/eval/results_llm.json`、`agent/eval/results_llm.md`；重打分 `--rescore` |
| LLM 语义断言修复后重打分（同一批输出，不调模型） | `python -m agent.eval.run_eval --rescore agent/eval/results_llm.json` |
| LLM 评测故障注入/降级/并发/语义评分/重打分的离线回归（5 条） | `pytest -q tests/agent/test_eval.py` |
| 前端自动化测试 13 条（SSE 解析 / API 客户端 / 界面状态与轨迹） | `npm --prefix frontend/agent_chat test` |
| 98 个测试通过 | `pytest -q` |
| 工具超时返回 `TOOL_TIMEOUT` 可重试信封 | `pytest -q tests/agent/test_tools.py -k timeout` |
| LLM 歧义守卫、不确定性标注与工具调用归一化（15 条 mock 回归） | `pytest -q tests/agent/test_llm.py` |
| LLM 实测 `CMU 2021 年秋季…` 命中 85 条、`uncertainty=medium` | `AGENT_MODE=llm python -m agent.cli "CMU 2021 年秋季的申请结果有哪些？"` |
| 映射断言 6/6 | `python -m db.run_checks mapping` |
| 原始文件未改 | `sha256sum -c data/SHA256SUMS`（仓库根目录） |
| tool trace A / B | PostgreSQL `agent_run`/`agent_step`，run_id 见 §5；或 `python -m agent.cli "<问题>"` 重放（trace B 的失败需评测注入） |
