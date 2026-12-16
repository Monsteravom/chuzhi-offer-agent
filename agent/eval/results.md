# Agent 评测结果

- 用例数：24（fallback 模式，每例跑两遍）
- 工具选择正确率：100.0%
- 答案正确率：91.7%
- 来源一致率：100.0%
- 幻觉率：8.3%
- 失败恢复率：100.0%
- 不确定性标注正确率：91.7%
- 确定性：两次运行完全一致

## 判定规则

- **工具选择**：实际工具序列与 `expected_tools` 完全一致。
- **答案正确**：`must_include` 全部出现、`must_not_include` 全部不出现、不确定性等级符合预期。
- **来源一致**：声明需要来源的用例必须返回非空来源，且每个 id 都存在于申请记录中（指定 id 的用例必须包含它）。
- **幻觉**：出现任一 `must_not_include` 字符串，或越界问题调用了工具。
- **失败恢复**：模拟工具失败的用例不抛异常、有答案、对应工具步骤 `ok=false` 且错误码匹配、不确定性为 medium/high。

## 失败用例

| 用例 | 问题 | 工具 | 失败项 | 回答摘要 |
| --- | --- | --- | --- | --- |
| M3 | University of Wisconsin-Madison 是什么档位？ | resolve_school_name | 答案、幻觉 | 「University」可能指多所学校：Adelphi University、Albizu University--Miami。以下结果按原文「University」检索，未替你选 |
| M4 | 浙江大学是什么层次？ | resolve_school_name | 答案、幻觉 | 未能识别「浙江」对应的学校。 |
