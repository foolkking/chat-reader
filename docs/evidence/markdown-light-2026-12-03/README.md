# Markdown、附件预览与插件布局

2026-12-03（北京时间）的本地实施和测量记录。
Reader 从用户确认的 `2c4fc515e1726735a51c7d171a5475672243fbb3` 建立独立
`codex/markdown-light-1203` 工作树；插件从桌面对应的
`6a6929eca8d1e2d78817dfee3477f972ac7bb446` 建立 `codex/plugin-layout-1203`。
原开发树的未提交文件清单逐项未变，原发版审查树仍在确认 SHA。
本次测量时桌面为 0.3.10。下列性能数据使用本机样例。

2026-12-04 已部署 Reader v0.1.31，并将桌面插件原位替换为 0.3.11。插件 CI 提供的中立参考摘要与实例包验证器结果一致。[双端精确 CI、恢复演练和桌面读回](production.json) · [Context 恢复与追加](context-append.md)。

**最终复审已收尾：** [发现、修复及效果复核](ux-final-review.md)记录正文 PDF 链接
漏接预热的问题和补丁 `40d9ef16`；该精确提交重新通过 358 项 Node、58 项 Reader、
121 项编辑器浏览器及 lint/typecheck/build，插件布局复跑 27 项通过。
[最终命令、时间、SHA 与截图摘要](final-review.json)。下方早期性能及失败记录仍保留。

## 1. 已实施及独立提交

| 范围 | 改动及实际边界 | 代码提交 |
| --- | --- | --- |
| Reader / GFM | 实际依赖从 2.1.1 定向固定到 2.1.2；检查发布包的按位置索引实现，未整体升级渲染依赖 | `23fd91e3` |
| Reader / 数学兼容 | 两种 display-math 候选各扫描全文一次；无候选不递归该路径；保持转换顺序、源位置和正文 | `66236ef3` |
| Reader / 工具栏 | 常驻带、展开命令带及选区浮条各自单行；宿主宽度约束、局部横滚、键盘滚入；两种附件入口保留 | `6138b32b` |
| Reader / 表格工具 | 现有对话框接 TSV/CSV，严格完整扫描、字面编码、真实 Markdown 管线逐格验证；同一网格及一次 Undo/Redo | `fe8e614b` |
| Reader / 表头 | 原 `thead` 在所属表内有界平移；同一横向滚动和自然列宽，无第二张表、无表内纵向滚动、无 React 逐帧更新 | `cf2db953` |
| Reader / 文内跳转 | `<a id="b-st39"></a>[ST39](#st39)` 等作者链接接既有“返回阅读”；Reader、Offline 数据源、Share；脚注独立往返不变 | `c09b3bce` |
| Reader / PPTX、ODP | 完整 ZIP 目录预算先验证，文本预览只解压所需 XML，不解压不使用的媒体；保留关系顺序与拒绝策略 | `002cb54a` |
| Reader / PDF | 明确打开 PDF 后，并行加载公共 PDF.js 模块与受权限约束的元数据；不提前读附件、不启动 worker、不改 64 KiB 范围读取；复审补齐正文可信 PDF 链接入口 | `ac3571fa`、`40d9ef16` |
| Reader / 账号合同 | 设备交换/刷新只增加当前授权账号的可空 `email`；保留旧 `account`，无迁移、无授权或权限变化 | `399055b7` |
| 插件 / 设置 | 连接与授权、导入偏好分组；身份只取邮箱；旧服务无邮箱时仅显示连接状态，不猜用户名 | `5a7ec41a` |
| 插件 / 导入 | 选择区优先；只有项目映射部分内部滚动，主要导入动作保持可达；低频项目管理折叠 | `525d8390` |
| 插件 / 打包 | 候选版本 0.3.11，与页面及分发测试一致，扩展 ID、绑定域名及权限保持 | `b6ce5d53` |

相关源码分别在 `apps/web/features/{editing,conversations,rich-markdown,attachments,sharing}`、
`apps/api/app/services/extension_access.py` 与插件仓库 `reader/{panel,center,client}.*`。
完整路径及摘要见 [verification.json](verification.json)。
不增加 AI、通用增强框架或虚拟化库。原设计“不改后端”仅因用户后来要求显示真实
授权邮箱而增加上述向后兼容字段；不以显示名冒充邮箱。

### 表格转换的保真边界

- 附件的 `parseDelimitedPreview()` 仍是有截断预算的预览器，**不用于完整导入**。
- 保留空格子、尾空列、首行表头/数据选择、引号内分隔符、前导零、公式样字符串。
  网格分页不截断最终应用，75 行最后一页编辑后也完整序列化。
- 引号内换行能够完整读出，但当前 GFM 表格不能无损表示，故保留原文、拒绝应用。
  首尾/连续空格、控制字符等亦不静默改写。
- 实测 `remark-gfm` 会把实体解码后的邮箱、URL 样文本自动链接。现阶段若真实
  管线证明它不再是纯字面单元格，则拒绝应用；不把该失败改成“转换成功”。
- 仍沿用现有整表预算；超限不应用前缀。冻结选区、全文版本及待解析状态共同保护提交；
  原普通粘贴、Markdown 表编辑和附件预览语义不变。

## 2. 性能：相同输入的对照，不等于页面流畅度

Node 24.22.3、pnpm 9.15.4；每组五次。A=旧 GFM/旧数学兼容，
B=新 GFM/旧数学兼容，C=旧 GFM/新数学兼容，D=两项均新。
下面是 **Markdown 解析 + 数学兼容处理**中位数，毫秒，不包含 KaTeX/DOM 绘制：

| 8 列样例 | A | B | C | D |
| --- | ---: | ---: | ---: | ---: |
| 普通 100 行 | 59.9 | 45.3 | 50.8 | 37.3 |
| 普通 300 行 | 319.2 | 163.3 | 252.6 | 96.1 |
| 普通 1,000 行 | 9,612.5 | 1,076.2 | 8,769.4 | 287.0 |
| 富文本 1,000 行 | 15,820.3 | 8,325.7 | 8,328.5 | 890.3 |
| 公式 1,000 行 | 4,725.8 | 1,593.4 | 3,474.0 | 271.1 |

九类表格及另外九组边界样例的 AST/HAST 等价检查通过，包括位置数据。
普通 1,000 行两类全文匹配各从 9,011 次变成 1 次；没有跨文档全文缓存。
[四组全部样本、范围及摘要](four-way.json)。
公式密集表格持续滚动的绘制成本仍保留为已知问题，没有用扩大挂载窗口解决。

| 附件实验 | 改前 → 改后中位数 | 验证及限制 |
| --- | --- | --- |
| PDF 冷启动 | 2,525 → 2,309.8 ms | 五次；本机实际 PDF.js/worker/canvas、合成 30 页 PDF、45ms 范围请求延迟、300ms 元数据/180ms 模块延迟；像素摘要、页数一致；仍是 33 请求、2,117,880 字节，不代表线上加速比例 |
| PPTX 文本预览 | 152.3 → 23.6 ms | 五次真实浏览器 worker，80 页合成材料；输出深比较一致，不是幻灯片图片渲染或完整下载时间 |
| ODP 文本预览 | 151.5 → 21.9 ms | 同上 |

PPTX 解压分配由 50,343,984 降至 12,336 字节，ODP 由 50,336,758 降至 5,110 字节。
无用媒体不再解压，因此其解码完整性不在文本预览保证内；原件下载不变。
旧二进制 `.ppt` 不是现有预览格式，本轮未新增转换服务。
[PDF 原始启动数据](pdf-startup.json) · [未合入的分块尺寸实验](pdf-range-experiment.json) ·
[PPT/ODP worker 数据](presentation-browser.json) · [分配对照](presentation-node.json)。

**Mermaid 没有改生产调度。** 独立实验保留当前布局代码，仅包装任务择序及有界空闲启动。
两种远端目标、每种三次：所需图等待中位数 FIFO 530.1ms、优先队列 276.2ms、
空闲启动 270.3ms；滚轮处理延迟分别 803.6/807.4/677.2ms，单个最长主线程任务
中位数仍约 334–337ms。缓存回读无额外布局，SVG 尺寸/标签检查一致。
这是四任务突发的合成实验，**不是完整 Reader 的 IO、取消及视口调度集成验证**；
收益不足以据此修改实际队列。保留现有图表全部交互、缓存和懒加载。
[原始实验](mermaid-scheduling.json)，实验脚本提交 `c93de820`。

## 3. 实际验证与失败保留

| 检查 | 结果 | 边界 |
| --- | --- | --- |
| 既有表格 Node 基线 | 87 通过 | 修改前记录 |
| 复审前相关 Node 回归 | 357/357 | 保留精确代码 `c93de820979e183028bf42b49422efdf863663aa` 的原结果 |
| 最终相关 Node 回归 | 358/358 | 精确代码 `40d9ef160babb89daffcb510df3bbfa0614f5206`，含 PDF 正文入口补回归 |
| 实际 Editor/CodeMirror/表格浏览器 | 基线 117；候选及最终复跑均 121/121 | Chrome 158.0.8127.37；HTTP/Next 与外围显式适配；三个 HTTP 错误是测试主动注入 |
| 完整 Reader 交互脚本 | 候选及最终复跑均 58/58 | 实际 Reader/Share/virtualizer，合成数据；包括 12 组文内返回 |
| 文内返回专项 | 12/12；旧代码回放失败 | 375/1440px、浅深主题、Reader/Offline/Share；三种返回误差均 ≤1px，原阈值未放宽 |
| API 插件合同专项 | 19/19 | 隔离合成 API 数据，未跑完整 API suite |
| 插件 Node 全套 | 527 通过、0 失败、63 既有缺私有夹具跳过 | 精确 `b6ce5d5339cdcead5120c848025a01ebd6009530` |
| 插件真实扩展页面 | 320/375/960px、浅深、低高度、断网/未连接、键盘/焦点检查通过 | Edge 扩展加载；合成授权与本地包，不是真实账号 |
| Web lint/typecheck/生产构建 | 全部退出 0 | 本地编译；不是 CI 或生产部署 |

插件 375px 导入夹具：目录区域从 274px 增至 410px；100 条/多个项目时主按钮从
视口下方变为可见。设置保持原组件和配色，不增加状态卡或常驻说明。
[改前测量](plugin-layout-before.json) / [改后测量](plugin-layout-after.json)；
[设置前](plugin-settings-before.png) / [后](plugin-settings.png)，
[导入前](plugin-import-before.png) / [后](plugin-import.png)。
[280px 单行工具栏](toolbar-280.png) · [尾页转换](delimited-tail.png) ·
[原表头](pinned-header.png) / [列对齐测量](pinned-header-geometry.json)。

保留的失败包括：数学计数测试脚本最初语法错误、控制字符正则的 lint 拒绝、
GFM 自动链接导致的字面校验失败，以及文内返回的夹具/Share 顶栏遮挡失败。
已分别修正测试脚本、用码点检查替代正则、明确拒绝未能无损转换的格值、
修复 Share 阅读线；没有删除失败记录或放宽门槛。
[文内返回专报](fragment-return.md)记录其失败过程；其他日志摘要见 verification。
插件安装依赖审计另有既有开发依赖 `ws <8.23.0` 的 high 告警（经 puppeteer-core），
本轮未升级该锁文件；安装包不含 node_modules。不能宣称依赖审计全绿。

## 4. 本地验证范围与人工验收

- 两仓改动分别提交。插件 0.3.11 的实例 ZIP 已逐文件读回 62 个成员：
  SHA-256 `08b0d61b07c63526fb06c9868005ca498fac6ae34d1787e70eb3e4bf6b95aad3`。
  本地中立参考包摘要 `904e25458a991bf06145d2bb0999aaa76f323ec4569b85dd278396a04ff7300e`，
  **不是 CI 制品**。域名、权限与扩展 ID 核对记录在 verification。
- 尚未验证：真实 Excel/WPS 剪贴板互操作、200% 原生缩放的完整操作矩阵、
  真实触屏/WebKit/Gecko、生产真实长表/PDF/PPT，以及真实用户的完整 PWA 下载。
  表头专用处理需要 Reader 滚动根；没有此根的 Share 等宿主保持原回退，不冒充已修复。
- 优先人工验收：ST39 → 下一标签 → 返回是否回到原句；真实长表横滚/读到第 51 行；
  Excel/WPS 空列、引号和不支持字段是否保留原文；大 PPTX/PDF 首屏及后续翻页；
  插件窄侧栏的项目映射、导入与断网重连。
- 实验脚本在 `scripts/performance/{markdown-light-compare,presentation-preview-compare,pdf-range-compare,mermaid-scheduling-experiment}.mjs`；
  表格、Reader 和插件浏览器脚本分别为 `scripts/ux/source-editor-table-browser.mjs`、
  `scripts/ux/reader-interaction-browser.mjs`、插件 `scripts/reader-settings-layout-check.cjs`。
  运行前使用 Node 24、设置批准任务目录的 `TEMP`/`TMP`，依赖与命令见 verification。
  GFM 四组另需 `BASELINE_DEPS` 指向固定基准的 frozen install、`PERF_OUTPUT` 指向新的输出文件。
- 回退按上表独立提交处理；依赖回退必须同时回退 manifest/lockfile并重新 frozen install。
  不在用户原工作树执行恢复、合并或部署。
