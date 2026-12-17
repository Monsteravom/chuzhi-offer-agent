# Agent 评测结果

- 用例数：24（llm 模式，每例跑 1 遍）
- 工具选择正确率：100.0%
- 答案正确率：100.0%
- 来源一致率：100.0%
- 幻觉率：0.0%
- 失败恢复率：100.0%
- 不确定性标注正确率：100.0%
- 确定性：未检查（仅跑 1 遍）
- 实际产出模式：llm 22 / fallback 2
- 时延：平均 24052.8 ms，p50 13775.5 ms

## 判定规则

- **工具选择**：实际工具序列与 `expected_tools` 完全一致。
- **答案正确**：归一化文本命中 `must_include`（LLM 使用 `llm_must_include` 及其同义备选）、`must_not_include` 不出现、不确定性等级落在 `llm_expect_uncertainty` / `expect_uncertainty` 允许范围内。
- **来源一致**：声明需要来源的用例必须返回非空来源，且每个 id 都存在于申请记录中（指定 id 的用例必须包含它）。
- **幻觉**：出现任一 `must_not_include` 字符串，或越界问题调用了工具。
- **失败恢复**：模拟工具失败的用例不抛异常、有答案、对应工具步骤 `ok=false` 且错误码匹配、不确定性为 medium/high。
- **失败注入（llm）**：同时 patch `agent.llm_planner.call_tool` 与 `agent.planner.call_tool`，覆盖降级 fallback 的路径。
- **实际产出模式**：模型/守卫降级时 `mode` 会如实标注为 `fallback`，该用例仍按实际答案评分。

## 失败用例

无。
