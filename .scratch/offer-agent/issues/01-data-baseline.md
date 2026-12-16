# 01: 数据基线：起库、灌数、核心断言

**What to build:** 用一条命令起 PostgreSQL 16、应用 schema、把三份原始文件灌入并完成数据层断言，任何人可以从零验证 9,191 条申请记录、382 条申请学校参考、839 条本科院校参考的完整性。原始文件字节不变且校验和可核对；重复灌数不产生重复行。断言拆成数据层（本票全绿）与映射层（留给后续票）。

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] docker compose 启动的 PostgreSQL 16 健康检查通过
- [ ] 灌数连续执行两次，三张表行数一致
- [ ] 数据层断言全部通过：行数、申请结果枚举、常量国家字段、id 唯一、参考表完整
- [ ] `sha256sum -c data/SHA256SUMS` 通过
- [ ] 映射层断言单独分组，不阻塞本票验收
