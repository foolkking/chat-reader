# 文内标签跳转返回阅读（本地候选）

日期：2026-12-03，Asia/Shanghai。代码：
`c09b3bcee5b95b770f04aa99f72becac12a7b656`，
`codex/markdown-light-1203`。原实施基准
`2c4fc515e1726735a51c7d171a5475672243fbb3`，独立工作树；
没有修改原开发/发版工作树，没有推送、派发 CI 或部署生产。

## 原因与修改

`SafeMarkdownLink → jumpMarkdownFragment` 已经正确按消息查找作者锚点，
并为未挂载块获取现有 virtualizer lease，但未经过 TOC 的检查点入口。
所以原版能够到达 `ST39`，却没有“返回阅读”。

- `markdown-fragment.ts`：在任何异步加载/滚动前通知宿主捕获位置，
  仅稳定定位成功后提交检查点，失败/取消清除本次待定捕获。
- `conversation-reader.tsx`：沿用既有 return ref、提示生命周期及
  `returnToTocOrigin`。关联当前导航 token、访问代次和 Reader 身份。
  连续跳转不覆盖最初的位置，过期完成不能更新新页面。
- `share-readonly-reader.tsx`：同样复用原 Return。实际浏览器回归还发现
  原文内跳转的 12px 落点会被分享页 64px 顶栏遮住，现使用分享页已有的
  96px 阅读线。不是简单延长等待。
- 脚注继续使用既有引用往返；未改变 Markdown、路由 hash、数据保存、
  虚拟窗口、目录深度、附件或插件。

## 可重复检查

设置任务专属 `TEMP`/`TMP`，Node 24.22.3、pnpm 9.15.4。工作目录为
本分支仓库根目录。

```powershell
$env:TEMP='E:\chat-reader-temp\markdown-light-fragment-replay'
$env:TMP=$env:TEMP
New-Item -ItemType Directory -Force $env:TEMP | Out-Null

# 仅运行新增的 12 组正文标签回归；不删除/跳过原完整门禁。
$env:READER_FRAGMENT_ONLY='1'
node scripts/ux/reader-interaction-browser.mjs

# 同一断言回放改动前的三处导航源码，预期非零退出：
$env:READER_FRAGMENT_BASELINE_SHA='cf2db95391a86c1bfe1c4b8934453d715fbdb657'
node scripts/ux/reader-interaction-browser.mjs
Remove-Item Env:READER_FRAGMENT_BASELINE_SHA

node --test scripts/ux/markdown-fragment-return.test.mjs scripts/ux/reader-navigation-alignment.test.mjs scripts/ux/reader-interaction-policy.test.mjs scripts/ux/chatgpt-rich-text.test.mjs
corepack pnpm run lint
corepack pnpm run typecheck
corepack pnpm --filter web build
```

旧源码回放确实到达目标，但在“返回阅读应出现”断言失败，退出 1；
没有把它当作通过。三处回放模块外的依赖及测试与候选相同，
不是旧版本完整发布环境的重建。

最终浏览器回归：**12/12**，Reader / Offline 数据源模式 / Share，
375/1440px，浅色/深色。每组使用 180 块的回答，先断言远端目标尚未挂载；
覆盖显式空锚点、连续 ST39→ST40、编码中文标题、不存在的锚点、
脚注往返，以及两个快速 DOM 激活的取消竞态。恢复误差门槛未放宽：
三个往返断言均 ≤1 CSS px。精确测量见 `fragment-return-browser.json`。
快速 DOM 激活不是可信用户输入模拟；其余通过 Chrome 常规点击。

Node **164/164**（其中新增宿主生命周期 7 项），无跳过。
最终 Web lint、typecheck、生产 build 退出 0；build 是本机编译，不是部署。
命令、来源摘要、原失败与输出摘要见 `fragment-return-verification.json`。

## 失败保留与边界

- 第一次夹具只有 90 个短块，没有达到原虚拟化阈值。改为 180 块，
  仍要求目标未挂载，未更改产品阈值。
- 第二次测试错误假定所有闪烁高亮同时只有一个。改查实际焦点目标，
  不将上一目标尚未到期的 1.4 秒提示当作当前定位结果。
- 第三次原始结果在脚注往返后才记录“第一次返回误差”，采样时点错误；
  实际即时断言通过，但不引用该数值。最终每次在对应返回完成时取样。
- 第四次实际发现 Share 顶栏遮挡，保留失败截图并修正宿主落点。
- 原失败日志、截图、最终结果均保留在本任务目录，摘要清单另存。

这是真实 Chrome 中的实际 Reader/Share/Markdown/virtualizer 组件，
但 complete-turn 数据、HTTP、Next 路由及部分外围依赖为明确的合成适配。
Offline 验证的是相同 Reader 的离线数据源模式，不是 PWA 全链离线下载；
没有操作真实账号、用户原对话或生产服务。本次未运行完整 PWA/API 套件，
未认证真实手机、Safari/Firefox；未宣称 CI 成功。

本记录只交付新增的文内返回问题。PDF/PPT 预览加速、插件设置/导入布局
不包含在本提交，不因本回归通过而算作完成。
