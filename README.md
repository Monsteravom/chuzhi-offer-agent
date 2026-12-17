# 初至科技 Agent 开发笔试 · 留学申请数据 Agent

本仓库完成线上面试题的三个方向各 1 题，并让三题串成一条线：

- **A2｜学校实体匹配工具**：把 `application_details.json` 的申请校名匹配到 `school_rank.json`，把本科院校匹配到 `软科总榜单.csv`；四层漏斗 + 复核队列 + 30 条人工裁定。
- **B1｜Agent Demo**：4 个只读工具、确定性 **降级规划器** 与 OpenAI 兼容 LLM 路径（失败自动降级）、SSE 流式服务、CLI；每次运行的工具轨迹落库。
- **C2｜Agent 对话界面**：Vite + React，`fetch + ReadableStream` 解析 SSE；展示回答增量、工具轨迹、来源与不确定性，支持重试/中断/移动端。
- **通用**：`AI_COLLAB.md`（所有人必须附）与这份 `README.md`。

核心数字（均可由下方命令复现）：

| 指标 | 结果 | 出处 |
|---|---:|---|
| 原始数据 | 9,191 申请记录 / 382 申请学校参考 / 839 软科院校 | `python -m db.bootstrap` |
| 匹配覆盖（记录级） | 申请学校 **71.9%**；本科院校 **65.4%** | `data_backend/03_mapping.md` |
| 30 条人工复核 | fuzzy 自动通过 10/10；复核可解 9/10；未匹配可回收 5/10；人工推翻 AI 建议 9 处 | `data_backend/school_mapping_review.csv` |
| Agent 评测 · fallback（24 条） | 工具选择 100%、答案正确 **100%**、来源一致 100%、幻觉率 **0%**、失败恢复 100%、两次运行一致 | `agent/08_agent_eval.md`、`agent/eval/results.json` |
| Agent 评测 · LLM（24 条，1 遍） | 工具选择 **100%**、答案正确 **100%**、来源一致 100%、幻觉率 **0%**、失败恢复 100%、不确定性 **100%**；22 llm / 2 降级 fallback；时延 avg 24.1s / p50 13.8s | `agent/08_agent_eval.md`「LLM 模式评测」、`agent/eval/results_llm.md` |
| 测试与断言 | `pytest` 98 通过；前端 `vitest` 13 通过；映射断言 6/6 | `pytest -q`、`npm --prefix frontend/agent_chat test`、`python -m db.run_checks` |

> LLM 行是 SenseNova 顺序跑完 24 条后、用当前语义断言经 `--rescore` 对同一批已保存输出重新打分的结果（不重新调用模型）；2 例（S2/O3）因 Provider 调用失败降级 fallback 并如实标注。语义断言覆盖 16 条 `llm_must_include` 同义备选与 3 条 `llm_expect_uncertainty`；严格字面口径此前曾将答案/不确定性低估为 33.3% / 79.2%。详见 `agent/08_agent_eval.md`「LLM 模式评测」。

---

## 数据准备（原始数据不随仓库分发）

本仓库已从 git 历史中移除原始申请数据。运行前请从笔试材料取得以下三份文件并放入 `data/`（已加入 `.gitignore`，不会被提交）：

- `data/application_details.json`
- `data/school_rank.json`
- `data/软科总榜单.csv`

```bash
sha256sum -c data/SHA256SUMS
```

## 快速开始（从零复现）

前置：已按上方「数据准备」把三份原始文件放入 `data/`；Docker Desktop 正在运行（PostgreSQL 16 容器）；Python 3.13；Node.js（验证于 v26.14.0；≥20 应可）。Windows 上以下命令在 Git Bash / PowerShell 均可执行。

```bash
# 1) 启动数据库（healthcheck 通过后再继续）
docker compose up -d

# 2) Python 环境与依赖
python -m venv .venv
#   Git Bash:   source .venv/Scripts/activate
#   PowerShell: .venv\Scripts\Activate.ps1
source .venv/Scripts/activate
python -m pip install -r requirements.txt

# 可选：复制环境变量模板；默认值即可跑通
cp .env.example .env

# 3) 等库就绪 → 应用 schema → 灌入三份原始文件 → 数据层断言
python -m db.bootstrap

# 4) 构建校名匹配（L1 精确 → L2 规范化 → L3 别名 → L4 模糊）并导出 CSV
python -m data_backend.matching.build

# 5) 写回 30 条已签字的人工复核裁定（读取仓库内 school_mapping_review.csv）
python -m data_backend.matching.review --apply

# 6) 重建映射（保留人工裁定）并重新导出 school_mapping.csv
python -m data_backend.matching.build

# 7) 断言：核心 5 条 + 映射 6 条
python -m db.run_checks

# 8) 测试：98 个用例（自动创建/销毁独立 lab_test 库）
pytest -q

# 9) fallback 评测：24 条用例，每例跑两遍，写出 results.json / results.md
python -m agent.eval.run_eval
#    LLM 路径评测（需 .env 中 OPENAI_API_KEY；默认 1 遍，写 results_llm.json / results_llm.md）：
# python -m agent.eval.run_eval --mode llm
#   修复断言后对已保存 LLM 输出重新打分（不调用模型）：
# python -m agent.eval.run_eval --rescore agent/eval/results_llm.json

# 10) 前端依赖、自动化测试与构建
npm --prefix frontend/agent_chat ci
npm --prefix frontend/agent_chat test
npm --prefix frontend/agent_chat run build
```

预期：`db.bootstrap` 结束 `all 5 checks passed`；`run_checks` 结束 `all 11 checks passed`；`pytest` 98 passed；前端 `vitest` 13 passed；评测输出 `answer accuracy: 100.0%`、`hallucination rate: 0.0%`、`determinism: OK`；前端 `vite build` 通过。

> 强制校验原始文件未被改动（仓库根目录执行）：`sha256sum -c data/SHA256SUMS`。

## 运行应用

```bash
# 后端 FastAPI（8000）
python -m uvicorn agent.server:app --port 8000
# 或：.venv/Scripts/python.exe -m uvicorn agent.server:app --port 8000

# 前端 Vite 开发服务器（5173，/api 代理到 127.0.0.1:8000）
npm --prefix frontend/agent_chat run dev
```

打开 <http://localhost:5173>，可点示例问题或自行提问；`.claude/launch.json` 也可一键启动 dev server。

- **模型模式**。默认无密钥时 `AGENT_MODE=auto` 走确定性 **降级规划器**；在 `.env` 填入 `OPENAI_API_KEY`（OpenAI 兼容接口，默认 `OPENAI_BASE_URL=https://api.deepseek.com/v1`、`OPENAI_MODEL=deepseek-chat`、`temperature=0`、最多 6 轮工具调用）后自动走 LLM，失败会自动降级并在 `mode` 中如实标注。
- **演示慢响应/中断**（可选）：`AGENT_ARTIFICIAL_DELAY_MS=120000` 启动后端，前端会在 4 秒后显示「仍在处理…」，用于走查慢响应与中断；默认 0。
- **CLI**：`python -m agent.cli "NEU 是什么档位的学校？"`，输出答案、不确定性、来源、工具轨迹与 `run_id`。

### HTTP 接口

| 方法与路径 | 用途 |
|---|---|
| `POST /api/chat` | SSE 流式问答。事件顺序固定：`meta → tool_start / tool_end（成对）→ delta → sources → uncertainty → done`；异常为 `error`（`retryable`）；每 10 秒心跳；客户端断开后运行记为 `cancelled` |
| `GET /api/runs/{id}` | 重取一次运行的完整工具轨迹（`agent_run` / `agent_step`） |
| `GET /api/records/{id}` | 来源记录详情（原始校名、匹配结果、项目、成绩） |
| `GET /api/health` | 数据库与当前模式 |

示例：

```bash
curl -N -X POST http://127.0.0.1:8000/api/chat -H "Content-Type: application/json" \
  -d '{"question":"NEU 是什么档位的学校？"}'
```

---

## 交付物导航

| 方向 | 交付物 |
|---|---|
| A2 学校实体匹配 | `data_backend/03_mapping.md`、`data_backend/school_mapping.csv`、`data_backend/school_mapping_review.csv`、`data_backend/matching/`（resolver、词典 `aliases_*.csv`、策略常量 `policy.py`、构建/复核/导出）、`tests/matching/` |
| B1 Agent Demo | `agent/07_demo.md`（启动/架构/工具边界/取舍）、`agent/tools.py`（4 个只读工具）、`agent/tool_contract.md`、`agent/planner.py`（降级规划器）、`agent/llm_planner.py`（LLM 工具调用）、`agent/runner.py`（轨迹落库）、`agent/server.py`（SSE）、`agent/cli.py` |
| B2 加分：评测 | `agent/eval/cases.json`（24 条）、`agent/eval/run_eval.py`（`--mode llm` / `--passes` / `--concurrency` / `--rescore`）、`agent/eval/results.json`、`agent/eval/results_llm.json`、`agent/eval/results_baseline.json`、`agent/08_agent_eval.md` |
| C2 Agent 对话界面 | `frontend/agent_chat/`（Vite + React；`src/*.test.*` 13 条 Vitest + React Testing Library 自动化测试）、`frontend/C2_agent_ui.md`（协议、取舍、业务价值/风险/指标、自动化测试与手动走查清单） |
| 数据与数据库 | `data/README.md` + `data/SHA256SUMS`（原始三文件不随公开仓库分发，按数据准备放置）、`db/schema.sql`、`db/seed.py`、`db/bootstrap.py`、`db/checks/{core,mapping}.sql`、`db/run_checks.py`、`docker-compose.yml` |
| 通用 | `AI_COLLAB.md`、`README.md`、`GLOSSARY.md`、`docs/adr/0001–0003`、`.scratch/offer-agent/spec.md` |
| 过程记录 | GitHub Issues #1–#19（`Monsteravom/chuzhi-offer-agent`，带原生 blocked-by 关系） |

## 目录结构（要点）

```text
.
├── README.md / AI_COLLAB.md / GLOSSARY.md / CLAUDE.md
├── data/                     README + SHA256SUMS（原始三份数据不随仓库分发）
├── docker-compose.yml        postgres:16（healthcheck、命名 volume）
├── db/                       schema、seed、bootstrap、checks（core/mapping）
├── data_backend/
│   ├── matching/             resolver / normalize / aliases / build / review / policy
│   ├── 03_mapping.md         匹配质量报告
│   └── school_mapping*.csv   映射表 + 30 条复核记录
├── agent/
│   ├── tools.py              4 个只读工具（统一信封、上限、超时）
│   ├── planner.py            确定性规划器
│   ├── llm_planner.py        OpenAI 兼容工具调用 + 降级
│   ├── runner.py             运行与步骤落库
│   ├── server.py             SSE / runs / records / health
│   ├── cli.py                命令行入口
│   ├── eval/                 24 条评测用例、评分脚本与结果（results*.json/md）
│   ├── 08_agent_eval.md      评测与失败分析报告
│   ├── 07_demo.md            B1 说明：启动、架构、工具边界与取舍
│   └── tool_contract.md      工具契约
├── frontend/
│   ├── agent_chat/           Vite + React 对话界面（Vitest 测试 13 条）
│   └── C2_agent_ui.md        界面说明与走查清单
├── tests/                    pytest（matching + agent，共 98 个）
├── docs/adr/                 3 条 ADR + agent 配置
└── .scratch/offer-agent/     spec、ticket 草稿、GitHub Issue 映射
```

## 关键设计（详见 `GLOSSARY.md` 与 `docs/adr/`）

- **校名匹配**：`exact → normalized → alias → fuzzy → 人工`；所有歧义（多候选、分差 <0.05、分数 0.80–0.95）一律 `needs_review=true` 且标准校名留空，绝不静默裁定（ADR-0001）。参考数据自身的同名冲突（台州/泰州、五邑/武夷共用英文名）按此规则处理。分数 ≥0.95 且分差 ≥0.05 才自动通过；短缩写不参与模糊匹配。
- **Agent 工具**：只读、固定 schema、无任意 SQL 工具；统一错误包 `{ok,data,error_code,message,retryable}`；行数上限 50；5 秒硬超时（超时取消查询）；空结果是成功空集（ADR-0002）。
- **统计口径**：录取率 = `(Offer + AD无奖 + AD小奖) / (申请数 − Waiting)`，`Waiting` 单列不计入分母；`application_result` 五类枚举固定。
- **SSE 契约**：固定事件顺序、心跳、断开取消；每次运行写 `agent_run`/`agent_step`，`done` 后前端重取 `/api/runs/{id}` 核对轨迹一致（ADR-0003）。
- **LLM 路径**：模型只拿到系统提示、工具 schema 与封顶后的工具信封，绝不发送原始表数据；失败或 6 轮未终止则降级到 fallback 并改标 `mode`。不确定性由工具信封确定性推导（歧义/未匹配/截断/空结果 → `medium`；工具失败/未调用工具 → `high`）；模型若用歧义候选的标准名检索，守卫会拒绝并降级 fallback。执行前对模型工具名/参数做归一化与 schema 校验（乱码工具名映射、枚举/数字修复；无法修复的调用回 `INVALID_PARAM` 重试且不记为工具步骤），提示词约束一次一个工具、不自动翻页、不重试失败工具。
- **确定性与可复现**：复核抽样 `seed=42`；fallback 评测每例跑两遍比对签名且 `results.json` 跨运行字节一致；LLM 评测默认 1 遍（`--passes 2` 可测确定性），同一批保存输出可用 `--rescore` 复算分数；`db.bootstrap`/`build` 幂等；人工裁定跨 `build_all` 重建保留。

## 已知边界

- LLM 路径已通过 OpenAI 兼容接口（SenseNova，见 `.env`）在 CLI 与 SSE 接口上实测（`mode=llm`）；自动化测试仍使用 mock，不依赖网络与密钥（`conftest.py` 固定 `AGENT_MODE=fallback`；`run_eval` 默认评测 fallback，`--mode llm` 评测 LLM）。填好 `.env` 后 `AGENT_MODE=auto` 即按 LLM 启用。歧义与不确定性已加确定性保护：系统提示要求歧义时列出候选并按原文检索；`LLMPlanner` 从工具信封推导 `uncertainty`（歧义/未匹配/截断/空结果 → `medium`，工具失败/未调用工具 → `high`），若模型用候选标准名检索歧义校名则触发守卫、降级 fallback 并改标 `mode=fallback`；答案缺候选时会确定性补上歧义说明；单次模型请求 30s 超时、最多 1 次重试。24 条自动评测支持 `--mode llm`（需 `.env` 密钥；默认 1 遍，`--passes 2` 可测确定性、`--concurrency N` 可并发、`--rescore` 重打分；写 `results_llm.json` / `results_llm.md`）。最终 SenseNova 实测（1 遍 + 语义断言重打分）：工具选择 100%、答案正确 100%、来源一致 100%、幻觉 0%、失败恢复 100%、不确定性标注 100%；22 例 llm / 2 例降级 fallback（S2/O3，Provider 调用失败，如实标注），平均时延 24.1s（p50 13.8s，未统计 token 成本）。LLM 模式用 16 条用例的 `llm_must_include` 同义备选与 3 条 `llm_expect_uncertainty`，且仍是关键词匹配而非完整事实核验；Provider 偶发失败会降级 fallback。默认演示与基准对比仍建议 fallback。
- 评测为 24 条小样本，期望数字与当前数据快照绑定；fallback 为默认基准（每例跑两遍），`--mode llm` 单独产出 `agent/eval/results_llm.json` / `results_llm.md`（默认 1 遍，`--passes 2` 可测确定性）。fallback 使用字面断言；LLM 额外支持语义断言（文本归一化、`llm_must_include` 同义备选、`llm_expect_uncertainty`），LLM 结果与失败分析见 `agent/08_agent_eval.md`。
- 对话为单轮问答；不含多轮记忆、用户鉴权、SSE 断点续传。
- 本公开仓库的 git 历史已移除原始申请数据；`data/` 仅保留 `README.md` 与 `SHA256SUMS`，三份原始文件被 `.gitignore` 忽略、需按「数据准备」自行放置后运行与校验。

## 数据哈希校验

```bash
sha256sum -c data/SHA256SUMS
# data/application_details.json: OK
# data/school_rank.json: OK
# data/软科总榜单.csv: OK
```
