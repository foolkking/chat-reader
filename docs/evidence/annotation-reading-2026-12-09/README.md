# 批注整体复审与插件附件 — 发布候选

应用基线 Reader `c5eea07ebd790eb7cb4073b6485d27421dc109fc`，插件 `4589f6d8941234fef979d259efc6c306ad1c4c01`。最终发布SHA/CI/部署另记回执，本文件不代表已上线。

## 审查及落地

[改前六项审查](../../execution/ux-audit-annotations-2026-12-09.md)先于改动；[参考源码/许可与方案](../../planning/ANNOTATION_READING_2026-12-09.md)。不复制Zotero/Hypothesis源码，不增加依赖。

- FLOW01：删除独立预览/旧操作弹窗。当前批注、编辑、全部列表共用一处工作区；连续点标记只更新当前项。
- VIS01：默认只留搜索、筛选、管理、选项；导出与窗口设置按需显示。短批注实测274px高；首条列表距离窗口顶部由约354px降到155px，不靠缩小正文或触摸目标。
- FLOW02：评论编辑直接可见；样式、上下文、笔记、删除归入更多操作，仍可键盘到达。保存失败、未知回执、草稿和冲突保护保持。
- NAV01/02：单项选中、返回列表恢复筛选/滚动/展开状态；区分空列表与无匹配。关闭回到原文焦点。旧定位结果不能覆盖新定位/关闭。
- STATE01：375px中文、800px和1440px英文，深浅色各一组；移动端内容高度受限，编辑器只滚动批注区域，不推动原文。桌面窗口缩小时重新限制边界。
- 复审补修：初次阅读尚未打开批注面板也能显示标记（仅延后读批注，不提前读笔记）；迟到读取重挂选区监听时恢复待处理选择，避免创建入口偶发丢失。

## 可复现验证

- `node --test scripts/ux/annotation-workspace-reads.test.mjs scripts/ux/annotation-comment-drafts.test.mjs scripts/ux/annotation-sync-isolation.test.mjs scripts/ux/annotation-document-parity.test.mjs`：107通过，无跳过。
- `READER_ANNOTATIONS_ONLY=1 node scripts/ux/reader-interaction-browser.mjs`：真实组件+合成HTTP，Chrome158，6/6通过；也纳入默认完整浏览器门禁。见`browser.json`。
- 覆盖当前项切换、实际选区创建、编辑焦点、503后保留草稿/重试仅两次请求、长摘录、失联警告、筛选/滚动恢复、管理/导出/笔记/书签、展开/视口变化/关闭回原文。未把未知回执认作保存成功。
- `corepack pnpm run typecheck`、`corepack pnpm run lint`、`corepack pnpm --filter web build`全部退出0，命令和UTC时刻见`commands.json`。
- 截图`before/`及`after/`均为合成资料，包含手机深色编辑失败和桌面列表。实际内置浏览器另观察过本地合成工作区，不冒充生产账号操作。

## 保留失败与边界

原始失败保留在任务目录`E:\chat-reader-temp\annotation-reading-1209`：旧版没有统一窗口；早期105测试中的1项沿用中文加载文案但测试语言是英文，改成正确语言后保留原断言语义；浏览器第一轮隐藏筛选选择器缺includeHidden；第三轮暴露原生选择监听竞态，修业务而非增加延时；早期插件全量一项5ms预算在同时构建/浏览器负载下失败，未调阈值，另一项静态卡片误判附件已修。最终失败记录不删除。

插件独立下载/定位及可靠大小由另一仓交付：不预抓二进制、不持久化签名链接/令牌，点击时核实来源消息、账号、分支与当前页面，复用downloads权限。真实ChatGPT附件获取仍由用户验收；合成回归和CI不能证明私有端点在每个账号可用。

本次未改数据库、离线包版本、Share权限、虚拟轮次范围或正文导航所有权。专门离线真实断网/同步跨设备以及用户真实资料的大量批注体感仍需验收；既有数据合同回归不能冒充这些实机验证。

## 首轮CI修复
精确提交7647ab4265c445b849ebf0202a71cc08e8f87b92，run48120462043/1，Web shard1 job147669343549：旧搜索回放测试提取新effect时缺少detailAnnotationId/restoreListRef绑定。补齐夹具并增加负例，同时修复显式搜索回放应离开旧当前项且取消旧列表位置恢复的行为，未弱化断言。完整UX Node2692/2692及新版六组浏览器回归通过；typecheck/lint退出0。首次CI失败保留，不将局部重试算整体成功。
