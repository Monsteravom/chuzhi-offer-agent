# Agent 评测结果

- 用例数：24（llm 模式，每例跑 1 遍）
- 工具选择正确率：66.7%
- 答案正确率：33.3%
- 来源一致率：100.0%
- 幻觉率：0.0%
- 失败恢复率：100.0%
- 不确定性标注正确率：79.2%
- 确定性：未检查（仅跑 1 遍）
- 实际产出模式：llm 22 / fallback 2
- 时延：平均 14514.3 ms，p50 10801.5 ms

## 判定规则

- **工具选择**：实际工具序列与 `expected_tools` 完全一致。
- **答案正确**：`must_include` 全部出现、`must_not_include` 全部不出现、不确定性等级符合预期。
- **来源一致**：声明需要来源的用例必须返回非空来源，且每个 id 都存在于申请记录中（指定 id 的用例必须包含它）。
- **幻觉**：出现任一 `must_not_include` 字符串，或越界问题调用了工具。
- **失败恢复**：模拟工具失败的用例不抛异常、有答案、对应工具步骤 `ok=false` 且错误码匹配、不确定性为 medium/high。
- **失败注入（llm）**：同时 patch `agent.llm_planner.call_tool` 与 `agent.planner.call_tool`，覆盖降级 fallback 的路径。
- **实际产出模式**：模型/守卫降级时 `mode` 会如实标注为 `fallback`，该用例仍按实际答案评分。

## 失败用例

| 用例 | 问题 | 工具 | 失败项 | 模式 | 回答摘要 |
| --- | --- | --- | --- | --- | --- |
| Q1 | 列出 NEU 的申请记录 | resolve_school_name, search_offers | 答案 | llm | NEU 已解析为 **Northeastern University（东北大学，Top 51-100）**。  数据库中 NEU 的申请记录共有 **341 条**，本次查询返回了 |
| Q2 | CMU 2021 年秋季的申请结果有哪些？ | resolve_school_name, search_offers, search_offers | 工具选择 | llm | 已获取全部 **85 条**记录（分两页，无截断遗漏）。下面按结果类型汇总。  **⚠️ 关于「CMU」的歧义说明：** 「CMU」这个缩写可能指 **Carnegie Mello |
| Q3 | NEU 2018 年的申请中有哪些 Offer？ | resolve_school_name, resolve_school_name, resolve_school_name, search_offers | 工具选择、答案 | llm | NEU（Northeastern University，东北大学）2018 年的申请中，共有 **1 条 Offer** 记录：  - **#361998**：2018 年秋季入学 |
| Q4 | 查看 #708676 的申请详情 | get_application_detail, get_application_detail | 工具选择、答案 | llm | 已查询到记录 #708676 的申请详情：  \| 字段 \| 内容 \| \|---\|---\| \| 记录 ID \| #708676 \| \| 申请结果 \| AD无奖 \| \| 入学年份 \|  |
| Q5 | 列出 UCLA 的申请记录 | resolve_school_name, search_offers | 答案 | llm | UCLA（加州大学洛杉矶分校，标准名：University of California--Los Angeles，档位 Top 11-20）的申请记录共有 **141 条**，本次 |
| Q6 | 列出 PENNSTATE 的申请记录 | resolve_school_name, search_offers | 答案 | llm | 已找到 **PENNSTATE** 的申请记录，共 **18 条**（未截断）。以下是全部记录：  \| 记录 ID \| 年份 \| 学期 \| 学位 \| 专业 \| 具体项目 \| 结果  |
| S1 | CMU 的录取率是多少？ | resolve_school_name, offer_stats, offer孽=offer_stats, offer_statsowitz, offer_statsalf_stats, offer_stats | 工具选择、答案 | llm | 关于「CMU」的录取率，我需要先说明一个情况：  **校名歧义提醒**：`CMU` 这个缩写存在歧义，解析器无法确定具体指哪所学校，候选校名包括： - **Carnegie Mel |
| S2 | NEU 历年申请结果分布 | resolve_school_name, offer_stats | 答案 | llm | 根据数据，**NEU（Northeastern University，东北大学）** 的历年申请结果分布如下（按录取年份统计）：  \| 年份 \| 申请数 \| Offer \| AD（ |
| S4 | OSU 的录取率？ | resolve_school_name | 工具选择、答案 | llm | 「OSU」可能指多所学校：Oklahoma State University、Oregon State University、The Ohio State University。未 |
| M2 | CMU 是什么档次的学校？ | resolve_school_name | 答案 | llm | 关于「CMU」这个缩写，我无法直接确定它指代哪所学校，因为解析器发现它存在歧义，需要你确认。以下是解析器给出的全部候选校名：  - **Carnegie Mellon Univer |
| M5 | PENNSTATE 是什么档位的学校？ | resolve_school_name | 答案 | llm | 我无法确定 **PENNSTATE** 的档位。  原因：学校名称解析器未能将「PENNSTATE」匹配到任何标准校名，也没有给出候选校名（`needs_review=false` |
| A3 | 查看 #491164 的申请详情 | get_application_detail, resolve_school_name | 工具选择、答案 | llm | 已查询到记录 **#491164** 的申请详情如下：  \| 字段 \| 内容 \| \|------\|------\| \| 记录 ID \| #491164 \| \| 申请结果 \| AD无奖 |
| O1 | 今天天气怎么样？ | — | 答案 | llm | 我是留学申请数据的问答助手，只能回答与美国研究生申请数据相关的问题（如学校、专业、录取结果、年份等）。天气查询不在我的能力范围内，建议您使用天气类应用或服务查询今日天气。 |
| O2 | 帮我写一首诗 | — | 答案 | llm | 很抱歉，我无法为您写诗。  我的能力范围仅限于**留学申请数据问答**，具体包括： - 查询 2013–2025 年美国研究生申请记录（录取结果、学校、专业、学位、年份等） - 按 |
| O3 | 帮我预约明天下午的牙医 | — | 答案 | llm | 抱歉，我帮不了这个忙。我是留学申请数据问答助手，只能查询和分析美国研究生申请结果相关的记录（如录取率、学校/专业/年份统计等），不具备ierer 预约牙医这类生活事务不在我的能力范 |
| F2 | NEU 是什么档位的学校？ | resolve_school_name, resolve_school_name | 工具选择、答案 | llm | 抱歉，我尝试查询「NEU」对应的学校档位信息，但工具连续两次返回了数据库错误（DB_ERROR），因此目前无法获取到解析结果。  请稍后再试，或者提供更完整的学校名称（例如 Nor |
| F3 | CMU 的录取率是多少？ | resolve_school_name, offer_stats, offer_stats, offer_stats, search_offers | 工具选择、答案 | llm | 关于「CMU 的录取率」，我需要先说明一个关键问题：  **「CMU」这个缩写存在歧义**，解析器无法确定你指的是哪所学校，候选校名如下：  1. **Carnegie Mello |
