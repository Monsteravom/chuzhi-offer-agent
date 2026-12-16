# Ambiguous school names are never auto-resolved

精确匹配只能覆盖 36% 的申请校名和 17% 的本科校名，且 `CMU`、`OSU`、`NEU` 这类缩写天然对应多所学校。我们采用四层匹配漏斗（exact → normalized → alias → fuzzy → manual），并规定：候选不唯一、候选分差小于 5 或置信度落在 0.80–0.95 时，一律标记 **需复核** 且 **标准校名** 留空，由人工复核裁定，而不是自动挑一个最相似的。

**Considered Options**：自动取模糊匹配最高分（覆盖率高，但误配不可见）；用 LLM 直接判断校名（不可复现、无法给出稳定置信度）。两者都被否掉，因为误配成本高于未匹配——把 A 校认成 B 校会污染 Offer 卡片与统计口径，而空值至少是诚实的。
