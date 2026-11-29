# 实现模块如何映射到 Reader

固定对象 `1e5657aaec1b74a4341950b97ce227e6a7d34feb`。按 `file` 连接[行段与分支](file-sections.tsv)，按 `module` 连接[能力决策及测试](capabilities.tsv)；不能把映射到同一能力的实现文件或 CSS 声明重复计成功能。此表解释代码意图，不是对外部项目的认证。

| 上游实现（`src/` 下，共 20 个） | 输入 → 输出；分支 / 失败 / Reader 取舍 |
|---|---|
| `render.ts` | 源文、严格换行选项 → 配置后的 Markdown-It、HTML；拆 BOM/前置属性、链接、图片、单元格。Reader 保留自己的安全同源组件、聊天软换行和原文；不照搬 frontmatter 剥离。 |
| `ofm-block.ts` | 源行、缩进和中断规则 → 注释块或显示数学；开闭边界和未闭合行为分开。沿用 KaTeX，不将 `%%` 变成删除正文的指令。 |
| `ofm-core.ts` | 块 token → callout、块 ID、任务项、去空段；括号边界、嵌套以及空/异常标记影响普通正文。仅引入经正反例验证的 callout 识别边界及附注。 |
| `ofm-inline.ts` | 字符/定界符和 token 列表 → 高亮、六色、标签、数学、注释、wiki/嵌入及尺寸。Reader 独立实现转义/行内格式；保留色点，拒绝按文件名找附件。普通等号与不匹配标记保留。 |
| `ofm-footnote.ts` | 定义、引用、匿名脚注、续行 → 编号与回链；同名/重复/无定义不是一类。复用 GFM 身份及作用域；增加行内脚注和真正能往返的正文目标。 |
| `draw.ts` | 已渲染的数学/代码/图表节点 → 按需加载、转换和着色；绘制异常保留可读内容。在 Reader 保留 Shiki、KaTeX、Mermaid 及虚拟化触发边界。 |
| `tex.ts` | LaTeX、显示模式和局部宏 → 临时节点上的 MathML，成功再替换；字体另加载。保留现有数学渲染器，不分发字体或改变信任策略。 |
| `decorate.ts` | 折叠/图标目标 → 当前状态和图标；处理异步失败。Reader 继续使用可键盘操作的原生展开控件。 |
| `embeds.ts` | 路径、子路径、服务与深度 → 解析章节、生成占位/缺失/嵌入，递归有界。Reader 不做跨资料笔记查找。 |
| `services/note.ts` | 名称 → loader Promise + Result；命中/未找到可缓存，错误释放对应缓存，支持按名/全部失效。账号资料不以笔记名为身份，因此不移植该服务。 |
| `services/icons.ts` | 图标名、解析器、DOM → 转义的 SVG 或可选图标；有无结果、重复请求和过期响应保护。保留 Reader 图标，非交互装饰不新增常驻区域。 |
| `sniff.ts` | 属性值、日期/日期时间、列表、链接或路径 → 可编辑字段类型，真实日期检查和保留字段有专门分支。普通开头日期不是导出元数据证据，不作为移除文字的依据。 |
| `components/ofm-context.ts` | provider → noteService、可选图标、slot；没有宿主服务时不读取外部笔记。Reader 不引入新的全局内容上下文。 |
| `components/ofm-markdown.ts` | value、换行、服务 → 构建/装饰片段和交互事件；区分异步构建、点击和折叠。Reader 不改成全篇重建。 |
| `components/ofm-note.ts` | 源文及类型提示 → 属性面板和正文；编辑属性需重组笔记。Reader 不用该路径回写 canonical 原文。 |
| `components/ofm-frontmatter.ts` | 属性对象/类型 → 多行属性编辑；未知值、只读显示和变更传播。笔记属性编辑不属于聊天阅读。 |
| `components/ofm-proprow.ts` | typed row → 文本/数值/布尔/日期/列表/未知编辑与链接；替代控件与明确提交不同。聊天不新建这些控件。 |
| `result.ts` | 区分 `{ok,value}` 与 `{ok,error}` 的类型；无单独渲染行为，不引入第二套错误或资料模型。 |
| `adopt-sheet.ts` | Lit/native 样式表和文档/影子根 → 去重采用样式表；没有 native sheet 不采用。Reader 保留原样式体系。 |
| `ofm-theme.ts` | Lit CSS → 361 条规则、1,518 条声明、32 个 at-rule；每个选择器、行号和属性值另表记录。标题层次、颜色提示和原生 disclosure 有价值；不整体覆盖 Reader 的阅读密度、字体、代码布局或交互尺寸。 |

**其余 29 个文件同样纳入台账。** 5 个 `.test.ts` 分别约束规范输出、嵌入、图标、笔记缓存和字段识别；规范 #17/#71 在上游主动跳过。示例 HTML 的模块加载、内嵌 AST、交互事件和样式段、两份示例 Markdown、`demo.js`、示例 SVG 与 PNG 都有记录。构建配置、GitHub Actions、包元数据、锁文件每个条目的范围及键、README、字体许可、两份字体的二进制签名和 SHA 均在[清单](file-inventory.tsv)和[行段表](file-sections.tsv)。不是把二进制当作可逐行执行的代码。

**许可与分发。** 固定树的 `LICENSE-MIT` 标为 © 2026 Gordon Brander。`tex.ts` 明确 Latin Modern Math 使用 GUST 字体许可，Temml 字体用于 script capitals；不将仓库 MIT 推定为对所有字体的通用再分发授权。没有复制其组件、字体、图标、主题或演示资源到安装包。审查材料是索引、短样例结果和技术决策，不是上游镜像。
