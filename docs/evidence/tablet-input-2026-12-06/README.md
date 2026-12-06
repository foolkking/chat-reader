# Reader 平板多页与项目改名 — 本地候选

日期：2026-12-06；本机日志使用 +08:00，机器时区与任务显示的 America/New_York 不同。
基线：`codex/reader-preserve-local-1205`，HEAD
`ffa9b84c32012d40d0367f185b78ace40a7177bc` 加未提交修改。该 SHA **不包含**本次修复。
源码摘要、命令、退出码与日志摘要见 `verification.json`。
[发布前限制及恢复边界复审](release-review.md)单独记录同设备多页与设备额度的区别。
用户未提供平板限制提示原文；下面是实际复现的阻塞路径，不冒充已确认其全部实机原因。

## 改前审查 → 改动

| 问题 | 改前证据 | 处理及边界 |
| --- | --- | --- |
| 新标签页卡在验证登录 | 同一浏览器第一页持有真实 IndexedDB outbox 写事务，第二、三页在 12 秒门槛内无法进入在线工作区 | 在线认证与恢复离线队列分开；身份、退出清理、generation 校验保留。没有删除离线数据或放宽权限。 |
| 长按链接不能用原生操作 | 合成触摸事件后 `contextmenu` 被取消，dnd-kit 接管手势 | 行手势过滤触摸链接，保留普通点击、鼠标拖拽、键盘排序；不增加按钮。 |
| 改名出现拖拽浮卡 | 名称框长按后侧栏 drag overlay 出现，contextmenu 被取消；初始焦点落到关闭按钮 | 行事件核对真实 DOM 归属并排除表单及 portal；使用现有初始焦点、恢复焦点机制。空白校验保留，不删除有效空格或标点。 |

相关代码：`list-row-gestures.ts`、`use-linear-selection.ts`、三处项目／对话列表、
`project-settings-dialog.tsx`、`project-action-menu.tsx`、`auth-client.ts`、`auth-boundary.tsx`。
均在 `apps/web`；未改服务端设备限额、数据库版本、离线包合同或插件代码。

## 验证

- Node 24.22.3；Next 16.4.5；React 19.2.8；Playwright 1.62.0；本机 Edge。
- 本地 **production build**，模拟 API 与账号；IndexedDB 和 React／Next 页面为真实实现。
- `auth-recovery.spec.ts` 与 `tablet-project-interactions.spec.ts`：**24/24 通过，0 跳过**。
  覆盖三个同浏览器页面、长按事件不被取消、实际新标签导航、拖拽保留、改名输入／IME、
  空白拒绝、单次保存、焦点恢复，以及原有退出、跨账号、离线及授权过期回归。
- Web lint、typecheck、production build：退出码 0。共享 Node/UX 回归 **2670/2670**。
- 原有 candidate 的 API/插件改动不是本轮新增；其单独复核不作为平板实机证据。

## 失败保留

全部原日志留在 `E:/chat-reader-temp/tablet-reader-1206`，未覆盖原门槛或增加跳过：

- `before.log`：旧版 outbox 阻塞与链接长按失败；另有一项测试选择器不精确，后改为 exact。
- `rename-baseline.log`：旧版输入焦点、长按触发浮卡失败。
- `after-interaction.log`：夹具遗漏 active 状态，正文列表没有合成对话；补全夹具后通过。
- `row-regressions.log`：严格组件加载器未登记新依赖；改为加载实际 helper 后通过。
- `ux-suite.log`：旧候选新增 API 测试清单摘要失配；按实际源文件及 5 项 PG 用例更新
  additive 清单，没有更改冻结基线或既有 3 项跳过。复跑 `ux-suite2.log` 全部通过。
- `after-auth-and-tablet.log`：dev 模式注册组件删除 chat-reader 缓存，导致已有 legacy
  cache 身份断言失败。正式构建复跑同一断言、同一套 24 项全部通过；不是删掉失败用例。
- 旧增量候选的附加 SQLite 整组检查被主动中止，保留 `api-interrupted.txt` 和单例
  诊断栈；没有计为通过。单例和隔离 PG 结果见[该候选检查点](../preserve-local-2026-12-06/README.md)。

## 用户验收与交付边界

尚未提交、查询远端 CI、部署或替换桌面插件。实际平板浏览器的系统长按菜单、软键盘、
PWA 多窗口和用户原始限制提示未代验。合成触摸事件只证明本应用没有拦截，不证明 OS 菜单。

上线后请在同一平板：
1. 同时打开多个 Reader 页面，不退出登录；各页应可继续阅读，不因另一页离线同步而卡登录。
2. 长按项目或对话链接，核对浏览器的新标签操作；普通点击仍可打开。
3. 项目改名输入中文、空格及标点，长按选字、保存、取消；不应出现侧栏拖拽浮卡。
若仍有限制，请记录完整提示及浏览器名称；不能从本次复现排除浏览器私密模式或存储故障。
