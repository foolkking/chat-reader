# 保留 Reader 本地编辑的增量候选 — 复核检查点

Reader 工作树 `codex/reader-preserve-local-1205`，基线
`ffa9b84c32012d40d0367f185b78ace40a7177bc`；插件工作树
`codex/plugin-preserve-local-1205`，基线 `c01b80c1fef7dfb401c329bb3425cd8e909f1a4b`。
两者均有尚未提交的候选修改，不能把基线 SHA 当作新候选的 CI 资格。
当前接口行为见[插件合同](../../system/BROWSER_EXTENSION.md#保留-reader-本地编辑的增量候选2026-12-06未发布)。

2026-12-06 平板补充工作时的附带复核（不是全量发布验收）：

- 真实隔离 PostgreSQL 的本地编辑增量测试 **5/5** 通过，原库未用于写入。
- 插件 Node 测试 **582 通过／63 个既有跳过／0 失败**。
- 插件 0.3.17 两次独立构建相同，68 文件；ZIP SHA-256：
  `0857ea0f1b10b280915a777512cad1f87019222cac0797f566cca73318235fb2`。
  安装 ID、实例域名和权限未变；这不是桌面安装回执。
- API 清单实际为新增 16 项本地编辑、5 项 PostgreSQL；修正旧候选的源摘要和误记为 4
  项的 PG 计数。覆盖计划总数 7615、预期通过 7612，原 3 项跳过保留。
  清单 Node 测试 3/3、Python 证据测试 7/7；没有修改冻结调度基线。
- 另一次 34 项 SQLite 本地编辑／重试测试因执行缓慢被主动中止，**不计通过**。
  单独诊断的编辑用例通过（67.38 秒）；20 秒栈在 SQLite 进度写入的 UPDATE 上，
  未为加速该测试改业务代码、断言或超时。完整 API 门禁仍需精确候选 CI 验证。

本机原日志及 ZIP：`E:/chat-reader-temp/tablet-reader-1206`。
`pg-five.log/xml`、`plugin-final.log`、`coverage.log`、`ci-python.log`、
`api-interrupted.txt`、`api-control.log` 保留成功、跳过与未完成信息。
[平板补充记录及源码摘要](../tablet-input-2026-12-06/README.md)单独描述本轮 Web 改动。

未查询远端 CI，未部署 Reader，未替换桌面插件，未代验用户真实账号。
