# 11: SSE 对话 API 与轨迹重取

**What to build:** 把 CLI 的问答链路暴露成 HTTP 流式接口：`POST /api/chat` 按固定顺序推送 `meta`、工具起止、回答增量、来源引用、不确定性、`done` 或 `error`；带心跳；客户端断开即取消并记为 `cancelled`；`GET /api/runs/{id}` 可取回完整轨迹，`GET /api/health` 报告状态。HTTP 缝测试就位。

**Blocked by:** 10（边界与失败路径）

**Status:** ready-for-agent

- [ ] 事件顺序符合契约
- [ ] 断开连接后运行状态为 cancelled
- [ ] 重取轨迹与流中步骤一致
- [ ] 错误事件含可重试标记
- [ ] HTTP 测试通过
