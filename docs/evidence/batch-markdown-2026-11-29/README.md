# 批量导入与 Markdown：2026-11-29 候选

**源码已实现、本机已验证；不等于 GitHub CI 通过、桌面已替换或生产已部署。** 真实 ChatGPT 账号由用户验收。本目录不保存真实账号正文、凭据或线上任务 ID。全部导入资料是本机合成数据。

## 1. 范围与版本

| 对象 | 基线 / 候选 |
|---|---|
| Reader | 基线 `5206bd8c547e781fbbcff64d859f70f221b945cb`；候选分支 `codex/reader-batch-markdown`，以本文件所属提交为准 |
| 插件 | 基线 `e6731df9f9570d6c12ae78d1aca011faabb003ae`（0.3.6）；候选 `ec068a92e4077388a672d246a72cc74ba6622e4a`（0.3.7），分支 `codex/plugin-batch-rows` |
| 外部参考 | `gordonbrander/obsidian-markdown`，固定 `1e5657aaec1b74a4341950b97ce227e6a7d34feb`（0.5.0） |
| 本机环境 | Windows、Python 3.11、Node 24.22.3、PostgreSQL 17；真实 Edge 158.0.4370.45；附加回归用 Playwright Chromium 151.0.7922.34 |
| 发布状态 | 未发布 tag/镜像，未部署 Reader。桌面目录仍是 0.3.6，待当前 exact CI/制品核验后原位替换并保留回滚 |

## 2. 逐文件审查和模块统计

- [文件清单](file-inventory.tsv)：**49/49**，46 文本、2 字体、1 图片；每个固定 blob 的 SHA-256、字节数、行数和审查段数。
- [逐段索引](file-sections.tsv)：**3,307** 行段记录，包括函数参数、调用/输出、条件与失败行、主题选择器/声明及值、HTML 内嵌代码、锁文件对象范围、许可证和资源。
- [实现意图与边界](component-trace.md)：20 个 TS 实现文件的输入、输出、分支、失败与 Reader 取舍，5 个测试及其余文件的用途。
- [能力/价值表](capabilities.tsv)：去重 **22 项**，**已有且合格 6 / 本轮修复 5 / 本轮新增 2 / 有理由不移植 9**。六色等子能力计入本身模块，不靠拆分灌水。已有项的限定验证范围也在表中。
- [前](examples-before.tsv)/[后](examples-after.tsv)：**71 编号 + 3 最小示例（34m/36m/65m）**，实际进入两版 Reader remark/rehype 管线，记录输出指纹、语义节点与预览。9 行静态输出变化：1、33、36、36m、37、39、41、48、69。这不是“74 项通过”；#17/#71 上游主动跳过的 raw HTML 明确不计通过。

标题在 canonical 组件另做 8 种输入的真实 DOM 核对，包括数字、中文、日期、版本、重复标题、链接/公式及真正列表，并核对复制的完整 Markdown，不用 CSS 伪造编号。时间不再仅凭文本形状删除；旧资料通过渲染直接受益，不回写原文。[结果](heading-matrix.json)也包含读取线对应的真实书签码点偏移和 160 字符 quote。

三轮阅读整改分别是：① 内容保真（编号/日期/转义/金额/边界）；② 六色、行内脚注、附注、H5/H6 的实际组件行为；③ 笔记专属能力、权限与长文性能边界。不移植 vault、整包主题、字体或 Lit 宿主，不扩大虚拟窗口。保留合法安全 HTML 子集、KaTeX、Shiki、Mermaid。

## 3. 批量导入：不是靠“跳过”结束

实际控制器回放使用同样 5 条选择，其中 2 条只存在于旧暂停计划：

| 测量 | 0.3.6 | 0.3.7 |
|---|---:|---:|
| 被错误跳过 | 2 | 0 |
| 提交不同请求键 | 3 | 5 |
| 确认后仍显示原选择列表 | 否 | 是 |
| 保留勾选 | 5 | 5 |

[机器记录](picker-replay.json)和[旧](picker-before.png)/[新](picker-after.png)截图是**实际插件控制器 + 隔离存储/来源/回执的合成回放**，由真实浏览器绘制；不是用户真实 ChatGPT 截图。随后把新版产生的同样 5 个请求键送入隔离 PostgreSQL，使用真实 transfer → analysis → confirm → worker → receipts：**5 accepted、5 committed、600 条 canonical 消息、5 个独立保存结果**。请求键不持久化到本目录。

旧计划、已有本地任务和已接收服务端任务不再混淆。先只读核对，未发送的沿原键入队；原任务跟踪原回执；冲突和不明回执仅影响本行。真实上传锁保留，任务明细只在第 4 步主动打开。断网、晚到、跨批次、范围追加、失效目标等由插件回归覆盖；不使用没有分母的阶段百分比。

## 4. Reader 真并发及内存边界

隔离 PostgreSQL 在 `messages INSERT` 触发器记录 `clock_timestamp()`。两包各 120 条消息，完成后查真实 committed 回执，不以同时 queued/processing 作为证据。时间为 **UTC**，北京时间需加 8 小时。

| 情况 | 实际写入区间 | 结果 |
|---|---|---|
| 独立小包，同一设备 | A `05:37:59.956052–05:38:00.880240`，B `05:37:59.953039–05:38:00.837630` | 重叠 **0.881578 s**；2 committed |
| 可用内存低于门槛 | 两区间间隔 **3.088221 s** | 单槽；2 committed |
| 共享同一个附件根 | 两区间间隔 **4.220940 s** | 单槽；2 committed |
| 上述 5 条所选任务 | 5 个原请求键、5 accepted、5 committed、600 messages | 无漏项或重复结果 |

`scripts/ci/local_windows_worker_envelope.py` 将 pytest 与其所有执行子进程放进同一个 **640 MiB 硬限制 Windows Job**，峰值 **425.41 MiB**（446,074,880 B），5 个测试通过。PostgreSQL 在预算外，与服务部署的数据库分离；低内存项是显式控制准入读数的压力回退测试，不伪装为 Linux cgroup 压力实测。真实双进程正文写入、全任务硬内存限制和 committed 都已测；生产吞吐及 Linux 同预算仍待 CI/部署验收。

保留单一监督者和设备上传锁，两个独立租约/取消/过期保护；未知包、大包、相同来源/目标、部分包、共享资产和维护单槽。补充了事务尾部目录排序分配和数据库资产冲突原子处理，没有中途发布不完整对话。无需 migration，单一 head/current 为 `20261125_0065`。

## 5. 真实本机浏览器验收

- Reader / Share / Offline 使用同一短文，编号、日期、金额、嵌套强调高亮、六色、行内脚注和前后键盘跳转均核对。[前版](browser-reading-before.json)、[候选](browser-reading-after.json)。Offline 包下载后切断网络并重新加载，再核对正文与脚注。
- [桌面前](before-desktop.png) / [后](after-desktop.png)，[窄屏前](before-narrow.png) / [后](after-narrow.png)。
- 同一 **102 轮**长文在旧/新构建都为：初始挂载 **6** / 解析 **35**，空闲解析不增长，滚动后挂载 **10** / 解析 **49**；重开恢复同一真实消息，误差旧 **1px**、新 **0px**。[计数与长任务原始观测](browser-long-window.json)。
- 长文的四种组合均有截图：`long-{before,after}-{desktop,narrow}-{light,dark}.png`。最终观测长任务旧 2 次/最长 122ms，新 2 次/最长 125ms。**不宣称跑得更快**；确认没有用扩大挂载或额外解析换效果。单次性能采样不是统计显著性结论。
- Playwright parser/合同/间距 17 项通过；固定 Chromium 上附加 11 项通过：复杂数学、100 公式、无效输入隔离、Markdown/图片附件 Viewer、1440/375px 正文源码复制、公开 PNG 预览与删除撤销，以及 Reader/Share 的格式化选区跨块复制。

## 6. 保留的失败与三轮实质复审

最终本机回归：API 四组 **23 + 36 + 47 + 71 = 177** 通过；有界并发/五选实际写入另 **5** 通过，共 **182**，1 条既有 Alembic 配置弃用警告。Markdown/复制/虚拟化/表格 Node **130/130**；Web lint、typecheck、build、migration 检查均退出 0。真实浏览器专项 **17 + 11** 通过，另有上述三面/长文/书签独立脚本；这些不是整个 monorepo 的全量 CI。

| 发现 | 修复 / 结论 |
|---|---|
| 老插件 5 选只发 3 条 | 旧源码回归确实失败；候选无跳过并保留原键。原测试输出保留在任务临时目录，不改断言。 |
| 双执行状态但正文仍串行 | 目录排序锁贯穿正文事务；改为同事务发布前分配位置，真实写入区间变为重叠。 |
| 两包含相同资产触发唯一冲突 | 保留唯一约束，采用 PG 原子 insert/conflict；共享资产不放入双槽。 |
| 结束时监控短锁，子进程退出 2 | 原 `SKIP LOCKED` 把尚未拿到行等同无法收尾。只对同一 token 的回执做 3 次有界核对，不重跑导入。新增真实 PG 持锁回归；原失败不删。 |
| 新字段令三项精确旧回执断言失败 | 无实测计数/终态不添加空字段，保留原合同；断言不放宽。 |
| SSR 有脚注，但实际组件目标 ID 丢失 | 保留 `li` 的 scoped ID，实测三面链接目标和键盘往返。 |
| 首次 baseline Offline HTTP 403 | 测试域与允许的 Origin 不同；原局部结果保留为 `browser-reading-before-partial.json`，同源重跑三面完整结果另存。 |
| 浏览器测试期间误并行重建 `.next` | 属于测试运行环境冲突，不调整业务等待门槛；停旧进程、完成构建后重新启动并复测。 |
| 附加受保护浏览器测试先遇 403 | 复用合成账号会话并显式使用本地合法 Origin；不关闭鉴权。 |
| Edge 的外部 about:blank 图片加载为 0 | PNG API 200 但该浏览器回归失败；保留 2 失败/7 通过记录。项目固定 Chromium 原断言 9/9 通过；不宣称 Edge 该路径已通过。 |
| 扩展全量在 Node20 失败 | 项目 CI 指定 Node24；在相同主版本重跑 574 项：511 通过、63 既有条件跳过、0 失败。跳过不算通过。 |
| 独立测试试图一次读取虚拟化窗外全部标题 | 拆成短标题矩阵和独立长文书签；不扩大挂载窗口、不改变正文。 |
| Reader CI `46232615603/1`：2 个 Web 分片通过，API 四分片和 Web 第一分片失败 | 新增用例放入了冻结的原测试文件，且没有登记新增覆盖。原完整性门禁在执行前正确拒绝。将新增 5 项原样移至独立文件，三个旧测试文件逐字恢复到基线；登记这 5 项和并发 5 项，原 7,500 项及 3 个允许跳过项不变。完整收集核对为 7,510 项；本机新增恢复 5/5、Python 门禁 42/42、Node 门禁 65/65 通过。没有删除失败记录、弱化断言或修改分片边界。 |

第一轮核对逐项身份/回执、目录锁和正文保真；第二轮实际组件/键盘/离线/长文计数，发现脚注 ID 和布局假设；第三轮取消、终态锁、权限、回执兼容和精确打包。修复后重跑对应原门禁；详细命令、结果及日志指纹在 `verification.json`。

## 7. 复跑与交付条件

所有本机临时文件放到 `E:\chat-reader-temp\batch-md-1129\tmp`，命令前设置进程级 `TEMP/TMP`，不用系统 Temp。源码有五个独立复跑入口：

```text
node scripts/ux/audit-ofm-reference.mjs <reference checkout> <evidence directory> after
node scripts/ux/batch-picker-replay.cjs <old plugin> <new plugin> <Reader root> <evidence directory>
node scripts/ux/reader-markdown-comparison.mjs <loopback before> <loopback after> <evidence directory> after
node scripts/ux/reading-window-comparison.mjs <loopback before> <loopback after> <long-result.json> <screenshot directory>
node scripts/ux/run-protected-reading-tests.cjs ai-rich-markdown-attachment.spec.ts ai-rich-markdown.spec.ts message-markdown-copy.spec.ts reader-markdown-copy.spec.ts
```

浏览器脚本只接受回环地址；合成账号先在隔离数据库注册，通过 `READER_QA_PASSWORD` 提供密码，不写进证据。前后构建不能共享 `.next`，不在服务器运行时覆盖 build。真实插件 UI 测试的回执与真实数据库写入分两阶段；它们不代表真实 ChatGPT 来源解析成功。

数据库：`SETTINGS_POSTGRES_INTEGRATION=1` 和明确的测试 `DATABASE_URL`，运行 `python -m pytest -s tests/test_extension_parallel.py`（显式 `--basetemp`）。Windows 640MiB 脚本仅允许命名本地测试数据库和已批准的临时目录，不连生产。约束强度不因 CI 或本地平台而放宽。

**发布包 0.3.7：**

```text
neutral:    134e5ba7e90f5a2f1b326684e17294dc651042f9e384c5f07c45cc267cb76ac4
configured: 5f3f66a681c31e9b4389b5ff07a0a9c1769511f097832cba7775dd6be1306cff
```

62 个文件，ZIP 读回与 neutral/configured 原点转换比对通过。上述是**本机**摘要，不当成独立 CI 摘要。插件推送触发 `Reader private extension contract`；Reader 新的只读候选 workflow 调用原 API 四分片和 Web 三分片，不构建/发布镜像，不跳过原质量门禁。

**CI 补核（北京时间 2026-11-29 14:43 起）：** 用户允许使用本机现有 `gh` 只读查询和下载 Actions。插件 `ec068a92e4077388a672d246a72cc74ba6622e4a` 的 `46228573749/1` 已确认成功，提供独立 neutral 校验值制品；配置安装包步骤未执行，不能称本机安装 ZIP 是 CI 下载包。本机配置包需经原校验器与该 CI neutral 值独立比对。Reader `4c683eb02192be98b8863ef1542a1e903806024a` 的首次失败及修复见上表；`verification.json` 和旧源码清单只认证该初始本机候选，不替代新提交的精确 CI。

**2026-11-29 候选与桌面交付。** Reader `e03e3c93e2fb753a144c1c29b4c9427fb6208789` 的 `46235360471/1` 共 7 个作业通过。API 有 7,507 项通过、3 项既有跳过，Web 14 项检查通过。桌面插件已替换为 0.3.7，安装目录及 0.3.6 回滚目录分别读回 62 个文件。真实 ChatGPT 账号的来源、附件及完整目录仍由用户验证。

`v0.1.13` 的 19 个镜像资格作业通过。两个升级演练在下载同一 Docker 测试镜像时遇到注册表流量限额，签名步骤跳过。后续修复增加了 Docker 官方仓库作为同摘要的备用来源。[原始运行、失败步骤与摘要核对](v0.1.13-release-rehearsal.json)

**Reader 发布与生产分开验收。** `v0.1.14` / `0ffab119` 已完成两个隔离升级演练并签名发布。因生产备份和镜像同盘、容量不足，未传包或切换；线上仍是 `v0.1.12`。[运行、SHA-256、生产容量及健康核对](v0.1.14-production-admission.json)。
