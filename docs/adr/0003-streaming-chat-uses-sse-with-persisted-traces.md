# 流式对话用 SSE，且每次运行持久化 trace

C2 需要实时展示工具轨迹、来源与不确定性。对话接口采用 `POST /api/chat` + `text/event-stream`，事件为 `meta / delta / tool_start / tool_end / sources / uncertainty / done / error`；客户端断开即取消服务端任务，不做续传。每次运行写入 `agent_run` 与 `agent_step`，可用 `GET /api/runs/{id}` 重取完整轨迹。

**Considered Options**：非流式请求（实现更简单，但工具轨迹只能在结束后一次性出现，体验差）；WebSocket（双向能力用不上，且增加连接状态管理）。持久化轨迹则同时服务三件事：前端重试、评测集对齐、以及 `AI_COLLAB.md` 要求的完整 tool trace 证据。
