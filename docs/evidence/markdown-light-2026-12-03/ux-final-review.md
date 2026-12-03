# Reader Markdown / 附件与插件布局：完成度及效果复审

日期：2026-12-03（Asia/Shanghai）。审查代码基准：
Reader `ece81ab5206a0ad7d5acf2ddbaee307e2970745c`（功能代码截至
`c93de820979e183028bf42b49422efdf863663aa`）；插件
`8628b0e2634f62e93459f3710f9a76729c0e40f1`（功能代码截至
`b6ce5d5339cdcead5120c848025a01ebd6009530`）。

**复审收尾：** 修改前报告先提交于 `97507294`，下述 PERF-01 随后在
`40d9ef160babb89daffcb510df3bbfa0614f5206` 修复；本 SHA 的专项测试、构建与浏览器
复跑均通过。第 3 节保留发现时的原记录，第 9 节记录修复与效果复核。
这只是本地候选收尾，不是 CI、生产或真实账号验收通过。

## 1. 范围与证据

**审查范围：** 已确认的 Markdown/Reader 轻量化实施设计、文内标签跳转返回阅读、PDF/PPTX/ODP 预览启动优化，以及插件设置与导入布局。按混合受众的日常阅读/编辑任务评价；不审查整个产品。

**证据：** 当前源码及调用链；已记录的本机 Chrome/Edge 真实组件与合成数据浏览器回归、几何测量、性能对照和前后截图，见本目录 `README.md`、`fragment-return.md` 及其 JSON/PNG。代码可观察事实标为 Observed (code)，本机呈现/测量只在对应夹具范围内标为 Observed (rendered/measured)。

**未审查：** 生产 Reader、用户真实账号和真实长对话；Windows Excel/WPS 实际剪贴板互操作；真实触屏、Safari/Firefox；200% 原生浏览器缩放完整路径；全 PWA 离线包；CI。不得将合成数据或本机浏览器回归当作这些验收。

## 2. 结论

本地候选中的已选功能均有对应实现和专项回归；单行工具栏、表格转换、固定表头、ST39 文内链接返回以及插件窄视口布局，在已覆盖的浏览器夹具中呈现目标行为。PDF/PPTX/ODP 加速有明确性能实验，但它们不是生产或真实文件普遍收益的证明。**初次复审发现一条 PDF 快启动覆盖缺口：正文 Markdown 中通过可信附件 occurrence 打开的链接未传 PDF 类型提示，因此不会触发新加的并行 PDF.js 预热。** 这不阻断预览，但让该条常见打开路径错过改进。该遗漏现已修复并重测；其余更大范围人工验收仍待用户/真实环境完成。

## 3. 复审发现（修改前）

### PERF-01 · Markdown 正文附件链接没有使用 PDF 预热

| | |
|---|---|
| **维度** | 感知性能（D14） |
| **严重度** | Medium |
| **置信度** | Observed (code); 用户可感知的耗时影响 Inferred |
| **工作量** | S |
| **位置** | `apps/web/features/conversations/markdown-renderer.tsx:1178–1182`; `apps/web/features/attachments/attachment-viewer.tsx:91–94` |

**证据。** Reader、Share 和 Offline 的 Markdown 附件 occurrence 已携带 `mimeType`（`markdown-renderer.tsx:52–65`）。正文 `SafeMarkdownLink` 打开查看器时只传 `access`、附件 ID 和 occurrence key，没有传 `initialKind`；而 PDF.js 预热只在 `initialKind === "pdf"` 时开始。附件块与文件面板入口则传入已解析类型（`attachment-block.tsx:115–121`、`attachment-viewer.tsx:963`）。

**对使用者的影响。** 用户通过 Markdown 正文中的 PDF 引用打开时，预览仍可工作，但 PDF.js 模块加载无法与该路径上的元数据请求并行；因此新增的首开优化没有覆盖这个入口。

**建议。** 对可信 occurrence 中经规范化后精确为 `application/pdf` 的 MIME 类型，仅作为“已明确打开 PDF”提示传 `initialKind: "pdf"`；不要把它当作授权或文件真实性证明。查看器仍以受权限约束的实际附件记录决定渲染。为 Reader/Share/Offline 三个访问上下文补回归。

## 4. 本轮已确认有效的效果

- **编辑工具栏：** 浏览器样例在 280px 宿主内按钮保持单行、40px 命中宽度且无页面横向溢出；本轮没有复测 200% 原生缩放和粗指针完整路径。截图：`toolbar-280.png`。
- **TSV/CSV 表格转换：** 现有表格工具展示导入文本、分隔符/表头选项和复用网格；尾页编辑与 Undo/Redo 已覆盖。75 行样例最后页可操作。截图：`delimited-tail.png`。真实 Excel/WPS 剪贴板方言仍未验收；不支持无损表示的字段会拒绝应用，不丢源文。
- **正文固定表头：** 原语义 `thead` 在 Reader 根内固定；横移后列误差实测 0、只保留一份表头、没有新增纵向滚动器。截图/几何：`pinned-header.png`、`pinned-header-geometry.json`。其他没有标记 Reader 滚动根的宿主保留原样回退。
- **文内标签返回：** `ST39`、连续链接和 Share/Offline-source 样例可回到原阅读点；已挂载/未挂载、浅深主题及窄屏案例 12/12。截图：`fragment-return-before.png`、`fragment-return-after.png`、`fragment-return-share.png`。
- **插件：** 320/375/960px、浅深主题中无页面横溢；短视口主操作可滚动到达，四项目映射夹具中主按钮保持可见。已连接身份字段显示邮箱而不显示“Administrator”身份名。截图：`plugin-settings.png`、`plugin-import.png`；这些使用合成账号/授权。

## 5. 完成度与明确保留

| 项目 | 本机状态 | 尚不能声称 |
|---|---|---|
| GFM 2.1.2、数学重复扫描去重 | 实施；依赖/输出等价和四组性能实验通过 | 整个真实长文档渲染都按相同比例加速 |
| 工具栏单行、严格 TSV/CSV 转换、Reader 原表头固定 | 实施；本机专项组件/浏览器回归通过 | 实际 Excel/WPS 互操作及 200%/全部设备验收 |
| 文内标签返回阅读 | 实施；Reader/Share/Offline-source 合成集成回归通过 | 用户真实资料、真实离线下载全链验收 |
| PDF/PPTX/ODP 预览加速 | 实施；有限合成 PDF 与合成 Office 包性能对照 | 真实服务器、各类用户附件的实际提速 |
| 插件设置/导入布局，0.3.11 候选 | 实施；本地 Edge 扩展页面专项回归通过 | Chrome 已加载桌面版或真实 Reader 授权验收 |
| Mermaid 调度优化 | **有意未合入**：实验显示收益不足，最长主线程任务仍约 334–337ms | Mermaid 卡顿已修复 |
| 公式密集表格持续滚动 | **有意保留**：需单独性能调查，不增加新框架 | 已解决滚动卡顿 |
| 发布交付 | Reader/插件本地提交与安装包已生成 | CI、生产部署或桌面替换 |

## 6. 修复优先级

1. 修复并验证 PERF-01，保持 PDF 内容权限和 worker 生命周期不变。
2. 由用户在真实 ChatGPT/Reader、实际 Excel/WPS 及目标设备验收前述边界。
3. CI 通过后再考虑部署/桌面替换；本轮没有进行这些操作。

## 7. 现状良好且未改的部分

表格导入以严格拒绝代替猜测，保住原输入；表头方案没有复制语义表头或增加第二个滚动轴；Mermaid 保留原交互并据实验决定不合入不充分的调度方案；附件预览仍由统一查看器、已有授权边界控制。未发现需要新增入口或扩展本轮功能范围的证据。

## 8. 可复现证据索引

- 总体修改、性能数值、全部测试/缺口、包摘要：`README.md`
- ST39 修复链路和负向回归：`fragment-return.md`
- 插件窄屏/短窗口/状态检查：`plugin-layout-after.json`、`plugin-settings.png`、`plugin-import.png`
- 表格和表头呈现：`delimited-tail.png`、`pinned-header.png`、`pinned-header-geometry.json`
- 工具栏窄宿主呈现：`toolbar-280.png`

## 9. 修复与最终效果复核

### PERF-01：已修复，不改变权限

正文附件链接仅对可信 occurrence 的精确 PDF MIME（忽略大小写、外围空白及参数）
传入 `initialKind: "pdf"`。点击前不打开或预热；没有 MIME、普通文本和
`application/pdfx` 不按文件名猜类型。现有查看器继续读取受权限约束的附件记录，
不把提示作为内容或权限的证明。

实际 `SafeMarkdownLink` 处理函数的回归在改前失败：
`undefined !== 'pdf'`，见 [改前日志](review-pdf-link-before.log)；
修复后覆盖 Reader/Share/Offline 三种上下文、5 种 MIME 情况，核对打开次数、
原 access 对象、附件/occurrence 身份、权限和焦点返回 trigger，
见 [改后日志](review-pdf-link-after.log)。
最初测试装配缺少 `exports` / `useContext` 的两次失败仍保存在任务证据目录；
它们不是产品缺陷证据，未混入上述真实回归。

### 最终精确版本复跑

| 检查 | 本次结果 |
| --- | --- |
| Reader 专项 Node 回归 | **358/358**，0 失败、0 跳过 |
| lint / typecheck / production build | **均退出 0** |
| Reader 完整交互脚本 | **58/58**，含文内标签往返 12 组 |
| 真实 Editor / CodeMirror / 表格组件浏览器 | **121/121** |
| 插件 Edge 扩展设置/导入布局 | **27/27**，源码未再改动 |

Reader 均运行于 `40d9ef16`，插件运行于 `8628b0e2`；精确 SHA、时间与时区、
命令/退出码、源文件及输出摘要见 [final-review.json](final-review.json)。
旧测试及性能记录未被这些新结果覆盖；本轮功能复跑有并行任务，
**不从这些运行重新推导性能提升比例**。

### 逐图复核的效果

- [280px 工具栏](review-toolbar.png)：顶部与选区工具各占一行；低宽度没有挤压为不可用小按钮。截图中的草稿告警来自既有合成状态，不是新常驻提示。
- [表格尾页](review-delimited-tail.png)：第 75 行仍能改值，原空末列保留，应用动作可见；自动化同时验证了整表应用及一次撤销/重做。
- [正文表头](review-pinned-header.png)：读取到第 51 行时表头仍对应原列，横向裁剪属于表格自己的横滚；6 组几何检查列偏差均为 0、无新增纵向滚动。**该专项使用实际共享渲染器和合成 Reader 根，未新增完整 Reader 中专注模式/移动顶栏切换的表头组合验收。**
- [ST39 跳转](review-fragment.png)：目标位于实际顶栏/引导条下方，顶部可见返回操作；Reader/Share/Offline-source 12 组返回误差仍在原 ≤1px 门槛内。
- [320px 深色设置](review-plugin-settings.png)：长邮箱可换行，重新连接/管理/断开仍可达；[375px 导入](review-plugin-import.png)中选择与目标共存、主导入按钮可见，不再被四个项目映射挤到视口下方。

本次已确认功能的本地实施与复审已收尾；未找到需要新增入口、通用框架或再次重构的证据。
Mermaid 调度、公式密集滚动，以及第 1/5 节列出的实际环境验收仍保持明确未完成，
不会用本机通过代替它们。原两工作树、桌面插件和生产均未改动。
