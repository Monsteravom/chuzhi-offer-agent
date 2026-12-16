# 13: 对话主流程：SSE 增量回答

**What to build:** 浏览器里的对话主流程：Vite + React 页面，用 `fetch` + ReadableStream 解析 SSE，发送问题并流式渲染回答；页面构建通过，数据全部来自真实接口。

**Blocked by:** 11（SSE 对话 API 与轨迹重取）

**Status:** ready-for-agent

- [ ] 浏览器中完成一次真实问答，回答逐段出现
- [ ] 无硬编码数据
- [ ] 前端构建通过
- [ ] 开发环境代理可访问后端
