# 部署与运行环境

开发版生产 Compose 将 API、worker 和迁移凭据分开。新装与既有 `0074` 实例先按[数据库身份切换](../deployment.md#database-roles)准备并验证角色。宿主备份[独立配置](CORE_BACKUP.md#backup-role)。生产 `.86` 尚未切换。

## 当前生产：排序／搜索／导入26b35501 / 0062 — 2026-11-18

已按新授权部署精确26b35501，数据库单head为`20261117_0062`。
16:13:43 +08:00原子发布，16:18:42备份后新鲜运行态复核通过。fresh7134/0061停写备份、
0062迁移／预期回填、91表既有列及四业务卷保全、匹配镜像和API／Web／worker健康均已核验。
生产env、Compose、Nginx、PostgreSQL与其他服务不变；worker为640MiB内存、
1280MiB内存加swap总上限、45秒stop timeout。仅删除批准的两份旧传输包，新旧两份备份均保留。
CI44235842239成功由用户确认，17项前置质量证据／五项内存门禁／精确制品在本地复验；
不是Git SSH对Actions状态的实时查询。不得自动downgrade、删旧批次或重放本次部署。
[完整证据](../evidence/navigation-search-import-2026-11-17/production-release-26b35501.json) /
[产品验收边界](NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md) /
[Next16.4.5与依赖例外](NEXT_LTS_MIGRATION_CONTRACT.md)。

## 历史生产：71342129 / schema0061 — 已部署并独立验证（2026-11-16）

2026-11-16 21:46 +08:00原子发布指针切换到71342129；21:49独立复核精确候选镜像、
完整运行配置、API/Web健康、真实worker heartbeat、HTTPS/TLS/匿名访问边界及备份保护。
没有migration，数据库head仍为`20261112_0061`。worker继续使用640MiB memory、1280MiB swap和45秒stop timeout。
[本次脱敏发布证据](../evidence/reliability-2026-11-16/ci-zip-markdown-production-release.json)。
此次部署不表示用户产品验收、真实用户ZIP/设备验收或备份恢复演练已完成。
后续唯一工程目标为保留原质量/资源门禁的CI调度优化和新完整CI实测；详见
[Small Host状态台账](SMALL_HOST_IMPROVEMENT_STATUS.md)。

## 部署前检查点：ZIP Markdown修复CI通过、生产仍2463/0061（历史）— 2026-11-16

用户将ZIP附件误识别提升为当前优先级，CI优化已在工作树外保全暂停。
本候选不改变schema0061、生产配置、worker资源或卷布局；最后独立已验身份仍
2463f298/0061。71342129/43820675687普通完整六job、真实新55分钟等待和
[独立精确制品](../evidence/reliability-2026-11-16/ci-zip-markdown-independent-release.json)
已通过，7134镜像已加载且完整config/RootFS核验，但原加载后容量门禁拒绝。
具体两项清理获确认并完成，只留已完整验证的11月16日旧备份，dnf根目录保留。
18:56仅恢复三个原2463/0061容器并撤除精确任务屏障；19:02独立11容器/健康/
配置/匿名TLS/八文件复核通过，原640MiB memory/1280MiB swap和指针均不变。
新实际容量仍差31.4MiB；169.4MiB服务器传输包的额外删除尚未获准，
全部镜像、日志、数据及保护文件保留。没有新备份、clean附件审计、migration、
候选应用启动或备份恢复。[本轮证据](../evidence/reliability-2026-11-16/ci-zip-markdown-production-resumption.json)。
旧readiness/失败字节不改写；现役恢复后须新baseline/cycle及已加载镜像接续，
不重放原hold/load、不重复docker load或借不存在的load成功回执执行旧后续阶段。
后续先阻断新写入、自然排空，再fresh核验无active/真实idle后停worker，做新独立
五组件备份/完整零issue SHA审计/只读0061/匹配服务和原子指针复核。
不得复用已完成63/64/74/75的旧候选/0060前态；0061合法finished历史不要求为0。
配置保全包括现役2463 runtime-images override，全部属性和完整Mounts声明仅允许
顺序等价。原当前/恢复镜像、业务数据、日志、八文件保护、env和dirty checkout
保持，不取消新任务或自动downgrade。见[唯一台账](SMALL_HOST_IMPROVEMENT_STATUS.md)。
最终相关API615/6、ZIP98及真实PG36/0skip通过，测试库已停止；
[专项证据](../evidence/reliability-2026-11-16/ci-zip-markdown-verification.json)是完整CI
之前的检查点，不替代新备份和运行核验。fresh发布前态现为0061，不借用旧0060→0061
的执行/备份条件，不重复迁移或把已恢复使用的数据固定成旧停写计数。

## 前一发布：2463f298/schema0061曾上线 — 2026-11-16

最新55分钟自行查看/失败持续修复/成功部署指示覆盖下方历史暂停边界。
普通完整CI使用空quality source，不继承旧质量、资源或制品；不配置项目
job/step总限时，全部原生预算及GitHub六小时平台上限仍在。
全绿并独立核验新制品后，须fresh容量/停写备份/旧执行及PG租约释放，
精确候选镜像迁移0061再启动匹配API/worker，最后独立复核运行健康。
用户负责剩余产品验收；不混跑新旧worker、覆盖服务器配置、清理volume、
删除好备份或自动重放用户来源。11月16日63停写/获准8文件可逆保全/完整零issue
审计/新独立备份、64精确0061、74匹配服务及75指针均已完成。独立84在11:50
+08:00验证运行身份/RootFS、健康、匿名/TLS、配置/其他容器、两备份及8文件通过。
生产原640MiB memory/1280MiB swap不变，不把CI无额外swap声明成生产属性。
Compose command/entrypoint的null继承与[]清空保持区分；HostConfig仅允许
证明Mounts数组声明顺序等价，不忽略路径、嵌套选项或资源字段的真实差异。
保留原865b0a6备份及新停写3564cbf/0060独立五组件备份，没有旧worker直接回退。
用户新导入已开始，运行复查不能冻结全卷或业务计数；原imports全部字节仍在
新备份，随后live缺失文件不自动恢复。最终native Linux224/0skip是相互重叠
控制的最终范围，不与旧113/175/218相加。
[发布证据](../evidence/reliability-2026-11-16/ci-cold-merge-production-release.json) /
[唯一台账](SMALL_HOST_IMPROVEMENT_STATUS.md)维护当前状态。接续CI优化及新完整CI
实测，不重复本次发布；未来发布仍需fresh容量、停写备份/兼容与独立健康准入。

## 前一普通完整CI授权，运行环境不变 — 2026-11-14（历史）

最新指示允许提交普通完整CI，让同一次运行重新完成质量/资源/镜像/制品检查。
原release工作流、四质量job及所有资源/原生期限不改，quality source为空；
不继承43578495558质量、不扩展固定来源链或重跑用户资料。GET容错只在原
180秒总预算内作最多三次同GET，权限/缺失/未知错误仍拒绝，不是增加CI限时。
确认唯一派发后暂停，不回查/等待器/安排/取消/部署；实际候选/run另记在
`ci-full-quality-dispatch.json`，存在后禁止重复派发。
[当前发布合同](RELEASE_SAFETY_BASELINE.md#ordinary-full-ci-after-image-only-failure--2026-11-14) /
[唯一台账](SMALL_HOST_IMPROVEMENT_STATUS.md)。
未启动/重启本机PG或服务栈，生产仅沿用先前3564cbf/schema0060记录；
配置、资料、volume和唯一备份未复查或操作，后续仍需fresh发布准入。

## 前一selector来源链授权（历史，唯一镜像CI已失败）— 2026-11-14

用户另行批准精确夹具/固定4481→74f→直系候选证明、选择性提交/推送及一次
仅镜像CI。两处checkout仅从depth2改为3以读取两祖先，新增34控制；原37/
补丁、质量job body、所有资源/制品命令不改，唯一quality source仍43578495558。
本地/真实Git/静态控制通过不代表新Linux内存、镜像或生产验收；提交后须
官方来源与已提交Git的实际CLI预检、远端HEAD核对及单次派发去重。
确认派发后暂停，不轮询/等待器/安排/取消/部署；独立
`ci-image-only-selector-dispatch.json`出现后不得复用“准备”再次派发。
[当前发布合同](RELEASE_SAFETY_BASELINE.md#authorized-selector-fixture-repair--2026-11-14) /
[唯一台账](SMALL_HOST_IMPROVEMENT_STATUS.md)。
未启动/重启本机PG或服务栈，未复查/操作生产、配置、用户资料、volume或
唯一备份；仅沿用先前3564cbf/schema0060记录。

## 前一镜像补跑失败检查点（历史，当时未获新授权）

74f4636/CI43591310367在新增控制步骤失败；来源证明、Docker和内存/制品门禁
均未执行。测试夹具仅本地修正，原一次派发授权已使用，来源策略没有扩大；
新的仅镜像提交/派发待单独审核和批准，不能把单测通过当作新源码准入。
[同一台账](SMALL_HOST_IMPROVEMENT_STATUS.md)保存结果；未重启本机PG/服务栈，
未复查或操作生产、配置、资料及唯一备份。

## 前一受保护镜像补跑与暂停（历史）— 2026-11-14

用户明确批准4481fa3/43578495558的控制平面null状态修正后仅补跑镜像。
默认完整六job不变；补跑必须验证该次四项正式质量成功、全Git输入等价及
精确修复边界，原五例320/640MiB无swap、镜像和独立制品检查全部新跑。
质量来源SHA/run/attempt与新OCI候选/制品producer attempt分别记录，
不把旧false资源报告或旧质量结果冒充新完整CI。
详见[发布合同](RELEASE_SAFETY_BASELINE.md#authorized-image-only-control-plane-repair--2026-11-14)。
确认唯一派发后暂停，不轮询/安排/取消/部署；原平台/用例/worker/PG界限不改。
生产仍沿用先前3564cbf/schema0060记录，未复查或变更；后续发布仍需
完整证明、fresh容量/停写备份/旧租约/迁移及运行健康准入。

## 前一CI总限时与暂停边界（历史）— 2026-11-14

用户最新要求：修复、选择性提交/推送并派发一次完整CI，确认后立即暂停；
用户将反馈结果，本轮不等待/轮询、不建立安排、不部署。
`build-release-images.yml`与复用的`reading-performance.yml`不配置任何
job/step `timeout-minutes`，不使用360、0或null伪装无限；GitHub托管
runner仍有每job六小时的平台上限。原测试选择/并发、用例期限、
300秒无进展/30秒协作退出/45秒Compose宽限、PG/租约/维护和资源门禁不改。
此变更不是生产配置、migration或部署；后续发布仍需新完整CI和fresh准入。
较早的总限时与自动继续发布叙述只属于各自历史检查点。

## 待发布迁移与监督进程 — 2026-11-12

本地候选head **20261112_0061**，生产仍0060，不已部署。
11月13日最新指示授权本任务提交/推送、等待完整精确CI并在成功后部署，
剩余验收由用户执行；此授权不跳过以下迁移/备份/自动资源门禁。
发布必须先获授权，并核对最终源码CI/镜像；停止旧worker及写入，
确认旧执行和数据库租约释放，再用精确候选镜像迁移，最后启动新API/worker。
不得新旧worker混跑或把历史任务批量重置成成功。

一个worker服务内增加一个轻量监督进程和最多一个执行子进程；生产镜像需
允许正常子进程启动，DB连接不跨进程。Compose worker停止宽限45秒，
应用无进展300秒、协作退出30秒后有界终止并核对；父子总资源仍执行原
320/640MiB、无swap门禁，不提高限额。进程存在不等于业务推进。

0061新增执行控制及完成字节清理时间，API依赖新表；不可只换worker或
在其运行时降级表结构。隔离测试的down/up往返不授权生产降级。
保护唯一有效宿主备份；替代备份验证前不删旧副本。
本机Docker守护进程不可用，Linux总资源/信号等待本次精确CI，宿主备份恢复未验；
合成PostgreSQL和Windows进程测试不能替代自动发布门禁或用户恢复验收。

## 当前运行态 — 2026-11-11

现役 **3564cbf / 20261108_0060**，精确CI **42828329240**六项及制品已独立核验。
11月11日00:08:06 +08:00验收，仅替换API/worker/Web；没有migration、
配置替换、PG重启或用户资料重放。按用户另行批准完成A–D清理；
00:25:28最终**一份**备份 **chat-reader-20261110T155821Z**，五组件复验通过。
保留当前镜像及该唯一备份所匹配的恢复镜像，不表示可直接回退旧worker。
服务健康及配置/数据保全通过；一条无效静态请求的格式日志另列警告。
9,160,016KiB可用仅是清理后快照；未启用调度/自动清理、未做异地或恢复演练。
[精确回执及限制](../execution/RECOVERABLE_OPERATIONS_RELEASE_2026-11-11.md) /
[备份规则](../deployment.md)。
以下所有旧版本、数量及“当前/候选”标签均为历史，本节为唯一现役入口。

## 当前生产 — 阅读交互与缺附件 ZIP — 2026-11-09

现役 **865b0a6 / schema20261108_0060**，完整CI **42594459199**和五份制品
独立核验通过；最终维护18:48:16–18:55:46 +08:00，18:56:43运行态、
19:01:13备份/保全复核通过。仅替换三个应用，原env/Compose/Nginx/PG不变。
三份备份、三代12个role tag保留，7,819,320KiB可用/81%使用是末次快照。
无migration、清理或自动回退。首次维护检查器误报/恢复详情及未验收边界见
[回执](../execution/READING_INTERACTION_ZIP_RELEASE_2026-11-09.md)。
以下旧“当前/候选”是历史检查点；挂载保全需稳定排序和一致JSON表示。


## 当前生产 — 有界 ZIP 与阅读工具 — 2026-11-09

现役 **d61b9c6 / 20261108_0060**；精确CI **42522644855**、
五份制品及五例真实内存门禁独立通过。05:55:56–06:03:02 +08:00维护，
06:03:30运行态、06:06:22保全复核通过，三应用和PostgreSQL健康。
新停写五组件备份 **chat-reader-20261108T215622Z** 与旧11月7日备份
均重新验证；保留两代八个role tag及归档，但旧worker不能直接回退。
原env/Compose/Nginx、PostgreSQL和其余七个容器不变，未清理或生产构建。
10,756,356 KiB可用/74%使用仅为末次快照；未来需重新容量准入。
[完整回执](../execution/BOUNDED_ZIP_IMPORT_RELEASE_2026-11-09.md)。
以下“未发布候选/当前生产”是11月7–8日及更早历史检查点，
不能据此启动旧worker、重复migration或重放用户ZIP。


## 未发布导入候选 — 2026-11-08

新增 `IMPORT_BOUNDED_ZIP_ENABLED=true` 与候选migration0060，现役0059未动。
保留量取物理/cgroup有效容量1/8并夹在128–512 MiB，加64 MiB工作区；
真实空闲/RSS和ZIP安全限制仍检查，JSON不取消×32。
沿用单并发worker、next_run_at持久等待；原320 MiB及新容量门禁都须
精确CI通过，当前只做静态检查。见[合同](ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md)。

## 当前生产 — 图片自然排版 — 2026-11-07

生产 **`897ba78`**；11 月 8 日单独授权清理后不保留直接本地回退。
精确 CI **42371615326** 六项及五份制品独立核验通过，随后单独授权部署。
维护 **21:31:35–21:38:56 +08:00**，**21:39:40** 独立运行态复核通过。
API/Web/PostgreSQL healthy，worker `alive_idle`；现有 env/Compose/Nginx、
PostgreSQL 身份/启动时间及单一 head/current **20261105_0059** 不变。
仅用 CI 镜像替换三个应用，没有构建或 migration。

新停写备份 **chat-reader-20261107T133202Z** 五组件验证/独立复验通过，
只读附件审计 390/390 SHA、零问题。部署时三份备份和三代镜像的记录不变。
随后用户明确批准仅留最新，并清理审查表全部项；11 月 8 日 **01:42:13 +08:00**
复核仅保留最新重验备份、当前四个 role tag 及镜像包。两份旧备份、八个旧标签、
十二份旧传输归档、四个闲置 VS Code Server 版本及有界缓存已清理；
混合归档的 63 份凭证/脚本校验保留，日志、业务数据、卷和其他服务镜像未删除。
旧回退指针归档；11 个容器、挂载和运行配置不变，无服务重启。
**66% 使用、13,680,388 KiB 可用**，相较清理前增加约 **9.78 GiB**。
仅一份本机备份不是冗余/异地恢复；旧版本回退需重新取得并核验精确镜像。
下次必须新容量预检和独立授权，不能自动清理或降低预算。生产认证 UI、真实用户
资料操作及备份恢复不是健康/CI 检查的推论。
见[发布回执](../execution/IMAGE_NATURAL_FLOW_RELEASE_2026-11-07.md)及
[清理回执](../execution/KING_STORAGE_CLEANUP_2026-11-08.md)。

## 上一生产 — 图片展示与阅读稳定性 — 2026-11-06（历史）

生产 **`9cf235f`**／直接回退 **`67e6336`**，精确 CI `42217357688`
六项及五份制品独立核验通过。用户另行授权部署；22:07:48 +08:00 验收，
22:10:03 独立复核通过。API/Web/PostgreSQL healthy，worker `alive_idle`；
现有 env/Compose/Nginx 和 PostgreSQL 身份/启动时间不变。
单一 head/current `20261105_0059` 不变，仅只读验证，无 migration。

部署初始保留四份备份及十六个 role tag。随后用户单独授权清理，重新验证
五组件 SHA、tar 流和 PostgreSQL TOC 后，仅移除两份旧备份；
保留 `chat-reader-20261106T140111Z`、`chat-reader-20261105T160504Z`。
只移除 `be58b12`／`3b839dc` 的八个无容器引用标签（四个 image config），
当前／直接回退八个标签仍在。未重启服务、删除用户资料/卷/镜像归档/证据、
构建生产镜像或重传原始 ZIP。
22:53:09 +08:00 独立复核通过，**85% 使用、6,167,416 KiB 可用**。
下一次发布需新的容量检查和独立授权；不可降低预算或自动清理。
生产认证 UI、真实 ZIP/离线更新
与备份恢复仍未验收。见
[发布回执](../execution/IMAGE_READING_STABILITY_RELEASE_2026-11-06.md)。

## 上一生产 — 恢复一致性 — 2026-11-06（历史）

生产源码 `67e6336`，完整 CI `42043078359` 六项与制品门禁通过；
保留回退镜像 `be58b12`、较旧 `3b839dc`。新停写五组件备份
`chat-reader-20261105T160504Z` 验证后升级单一 head 至 `20261105_0059`，
52/52 回填已提交。于 00:12:00 +08:00 接受，后续独立复核通过。
API/Web/PostgreSQL healthy，worker `alive_idle`；精确镜像、HTTPS、
拒绝/隐私、日志/OOM 通过。原 env/Compose/Nginx 和 PostgreSQL 身份/启动时间
未变，未清理资料、备份或镜像。可用空间复核快照为 6,585,652 KiB。

旧 worker 不识别 `personal_search_backfill`，回退前须停写并重新检查兼容；
禁止自动 downgrade。认证生产 UI、真实用户 ZIP/离线更新与生产备份恢复
演练仍未验收。详见[发布回执](../execution/RECOVERY_CONSISTENCY_RELEASE_2026-11-06.md)。

## 上一生产 — 小内存 ZIP 导入恢复 — 2026-11-04（历史）

精确 `be58b12` 的完整 CI `41737744696` 六项成功，官方制品
`13282163237` 独立检查通过；当前／直接回退为 **`be58b12`／`3b839dc`**，
schema 单一 head `20261030_0058` 未变，无 upgrade/downgrade。API、Web、
PostgreSQL 均 healthy，worker 心跳 `alive_idle`。

当前发布使用独立核验的精确 CI 镜像；OCI index → linux/amd64 manifest →
image config 哈希链与源码 revision 一致。PostgreSQL 容器未重建，现有环境、
Compose 与 Nginx 未改，健康／HTTPS／匿名拒绝边界通过。

用户授权的安全清理仅移除四份旧备份和三个旧 revision 的 12 个无引用应用镜像
标签；保留最新两份备份、新当前版本和直接回退版本。备份解除链接
2,926,529,217 bytes；剩余可用空间 **9,385,372 KiB**。没有删除 volume、
用户资料或数据库。部署后恢复写入时观察到聚合数据计数变化；这些写入未回滚，
且原用户 ZIP 尚未重新导入验收。生产认证 UI、真实 47 对话离线更新、持续负载
和隔离恢复演练仍未验收。详见
[当前发布与清理记录](../execution/SMALL_ZIP_MEMORY_RELEASE_2026-11-04.md)。

## 前一生产检查点 — Reader、富 Markdown 与 Adaptive ZIP — 2026-11-04

`3b839dc` 的完整验收由[历史发布记录](../execution/READER_ZIP_RELEASE_2026-11-04.md)
保存；该记录的“当前生产”只代表该历史检查点。

## Previous accepted production — 2026-11-01

前一 `4b4f34f` 版本的完整验收、旧版 Context 审计误分类后的自动恢复和
2026-11-01 安全清理仍由[历史发布记录](../execution/DEPLOYMENT_PREPARATION_2026-11-01.md)
保存；其“当前生产”措辞仅代表该历史检查点。

## 历史生产与回退边界 — 2026-10-30

精确 `127eae589ae3f9703d9a3dbf9bbf04a4f2a178d5` 已通过完整 CI
`41041436271`、官方制品 `12974040048` 独立核验及生产验收；首次读取遵守
50 分钟门槛。**11:52:12Z** 接受、**11:53:11Z** 独立复核通过。
当前／直接回退为 `127eae5`／`0d1efac`，保留 `f8a6a06`、`b4effda`；
单一 head 为 **20261030_0058**。新停写备份
`chat-reader-20261030T114218Z` 的五组件已独立重新校验。
PostgreSQL／生产配置／canonical 停写行数未变；只删除两组无引用的旧应用
镜像及对应镜像归档，没有删除备份、卷或用户资料。

0058 的 live 默认只保证旧应用写入兼容；旧代码不理解 frozen。
旧镜像回退必须先停写并确认没有 frozen Share 行，否则保持停写并前向恢复，
不得把冻结内容变成实时内容。保留新增表，禁止自动 downgrade。
认证生产 UI、物理剪贴板、持续负载和独立恢复演练未声称通过。
详细容量、维护和回执见[部署入口](../deployment.md)。

## 历史生产检查点 — 2026-10-30

精确 `0d1efacaa8145dff0c8c70ceda82460af5883854` 已通过完整 CI
`40992509041` 五项门禁，并于 **2026-10-30 04:01:19Z** 完成生产验收；
独立复核于 **04:35:55Z** 通过。当前／直接回退／较旧保护镜像为
`0d1efac`／`f8a6a06`／`b4effda`，数据库 schema 为单一 head
`20261030_0056`。停写五组件备份为 `chat-reader-20261030T035153Z`，
未自动 downgrade。

API/Web/worker/PostgreSQL 健康，精确镜像、HTTPS／拒绝／隐私、页面非法方法
边界、零启动错误关键词和 OOM 检查通过；生产 env／Compose／Nginx、PostgreSQL
身份与 canonical 停写行数未变。没有生产构建、用户资料／卷／备份删除或
PostgreSQL 重启。剩余未验收边界是认证生产 UI、物理剪贴板、持续负载和独立
恢复演练。历史 0053／失败替换叙述保留在下方，仅作为当时检查点。

## 历史 19 项 Web 功能 — 2026-10-30

本批 19 项有界功能随 `0d1efac` 发布，五项合同缺口仍未实施；源码迁移链
`0054→0055→0056` 已在此前维护窗口完成，当前不应再次升级或 downgrade。
离线包短租约保护实际文件读取生命周期；未改变 Share、`.cr`、离线包
v1/v2/v3 或 Dexie v2 格式。每次未来发布仍需精确制品、容量、停写五组件
备份和独立验收，不能复用本轮回执。

<a id="待发布源码-migration--2026-10-29"></a>

## 历史待发布源码 migration — 2026-10-29

以下为迁移前检查点；当前已至 0058，不得按本段重复执行旧发布。

工作区有 0054 拆分幂等回执迁移，生产仍为 0053；未运行 CI、Alembic、
备份或部署。应用镜像回退可保留额外表；0054→0053 会丢弃防重复回执，
不是无损操作。完整兼容与授权边界见[部署记录](../deployment.md#下一批源码迁移--2026-10-29未部署)。

<a id="current-production--2026-10-29"></a>

## Historical production — 2026-10-29

The following runtime/rollback and capacity values describe that checkpoint,
not the current image/backup protection set or a fresh deployment authorization.

Runtime/direct rollback is **f8a6a06 / b4effda**, both at
**20261022_0053**. Exact source
`f8a6a060ddcaf6bd3a6ce14ece78403c70ffc713` passed all five jobs in full CI
`40738934749`, attempt 1, after the 50-minute read gate. Independent official
artifact `12842966625` acceptance verified archive/OCI/source/image identity;
the actual staged-artifact capacity, protected images and idle queues passed.

Only application writers were stopped. The resource-bounded read-only
attachment audit was complete/clean with 358 SHA-256 verifications.
Five-component backup **chat-reader-20261028T192159Z** passed checksums, TOC and
archive checks before image loading. Applications were replaced using
`--no-build --no-deps`; no schema upgrade/downgrade ran.
Acceptance completed at **2026-10-28 19:31:15 UTC /
2026-10-29 03:31:15 +08:00**; independent **19:32:31 UTC / 03:32:31 +08:00**
recheck passed, including five-component rehash and all 12 new/direct-rollback/
older `c7dc074` image tags. Maintenance was **19:21:43–19:31:15 UTC /
03:21:43–03:31:15 +08:00 (9m32s)**, not zero downtime.

API/Web/PostgreSQL are healthy, worker `alive_idle`; exact runtime images,
HTTPS/denial/privacy, zero startup error keywords/restarts and unchanged OOM
passed. PostgreSQL ID/start/restarts, env/Compose/Nginx and stopped-writer
canonical counts are unchanged. No operational-checkout/configuration writes,
PostgreSQL restart, production application build, user-data/volume deletion,
backup pruning or additional image cleanup occurred. The earlier separately
authorized three-version image cleanup remains in the release history.
Available disk at recheck was **3,233,960 KiB**; do not waive the next release's
fresh capacity check. Use exact-source lightweight support, never full serving
API diagnostics or check-only overlays with runtime `up`.

No local application tests/build/browser/services/database validated this
release. Authenticated production UI, physical clipboard, sustained load and
an isolated restore drill for this backup were not exercised. Server-local
hardlinked backup points are not independent physical/off-site copies.
See that [historical release record](../execution/SEARCH_RECOVERY_RELEASE_2026-10-28.md).

## Previous accepted production — 2026-10-27

Then-runtime/direct rollback was **b4effda / c7dc074**, schema 0053.
Exact-source CI `40463956431`, independent official-artifact verification and
stopped-writer backup `chat-reader-20261027T075731Z` passed before acceptance
at **2026-10-27 08:06:17 UTC / 16:06:17 +08:00**.
See the [historical release record](../execution/NOISE_REVIEW_RELEASE_2026-10-27.md).

## Previous accepted production — 2026-10-25

Then-runtime source was **c7dc074 / 20261022_0053**, accepted at
**2026-10-25 15:08:17 UTC / 23:08:17 +08:00**. Exact-source CI
**40199643009** passed all five jobs after the wait gate. Independent official
artifact/OCI/source verification passed, including the v7 reading and noise
match-mode markers. Then-current/direct rollback was **c7dc074/3fbf79d**, both at
0053; no schema upgrade or downgrade ran.

Stopped-writer five-component backup **chat-reader-20261025T145945Z** passed
checksums, database TOC and archive checks. The maintenance window was
**14:59:28–15:08:17 UTC**, not zero downtime. API/Web healthy, worker
`alive_idle`, exact runtime images, HTTPS/denial, startup logs and unchanged
OOM counters passed; a **15:11 UTC** recheck remained healthy with zero
restarts/OOM and about **3.88 GiB** free disk.
PostgreSQL identity/start time, production env/Compose, Nginx and stopped-writer
canonical counts are unchanged. No production image build, user-data/volume
deletion or backup/image pruning occurred.
Use this exact release's lightweight support scripts with the production
working directory/Compose environment, never full diagnostics in the serving
API. Authenticated production UI, physical clipboard and sustained load were
not exercised. See the
[release record](../execution/CHATGPT_NOISE_RELEASE_2026-10-25.md).

## Previous accepted production — 2026-10-24

Then-runtime source was **3fbf79d / 20261022_0053**, accepted at
**2026-10-24 14:02:16 UTC / 22:02:16 +08:00**. Corrected exact-source CI
**40095860923** passed all five jobs after the fresh 50-minute read gate;
independent official-artifact/OCI/source inspection passed. The initial
audit-blocked run deployed nothing. The existing Zod dependency is fixed at
4.6.6, with no new audit exception or weakened gate.

The stopped-writer five-component backup is
**chat-reader-20261024T135352Z**; then-current/direct rollback was
**3fbf79d/18d4971**, both at 0053, so no downgrade is needed. The maintenance
window was **13:53:38–14:02:16 UTC**, not zero downtime. API/Web are healthy,
worker heartbeat `alive_idle`, exact images/HTTPS/denial checks pass,
application restart/startup-error counts are zero, and the OOM counter is
unchanged. PostgreSQL identity/start time, production env/Compose, Nginx and
stopped-writer canonical counts are unchanged. No local/production application
image build, user-data/volume deletion or backup/image pruning occurred.
Use exact-source lightweight support scripts with the production Compose
working directory/environment; never run full diagnostics inside the serving
API. No authenticated production UI, physical clipboard or sustained-load
acceptance is claimed. See the
[release record](../execution/SYSTEM_OPTIMIZATION_RELEASE_2026-10-24.md).

## Previous accepted production — 2026-10-23

Runtime source is **18d4971 / 20261022_0053**, accepted at
**2026-10-23 14:06:42 UTC / 22:06:42 +08:00** after exact-source CI
**39958042690** passed all five jobs and independent artifact/source checks.
API/Web are healthy, worker heartbeat fresh; exact images, HTTPS/denial checks,
unchanged PostgreSQL/config/Nginx, zero application restarts/startup errors and
unchanged OOM counter passed. The stopped-writer five-component backup is
**chat-reader-20261023T135839Z**; current/direct rollback is **18d4971/0f116fe**,
both at 0053. No schema downgrade, production build, volume/data deletion or
configuration change occurred. Separately authorized retention removed only 18
older release-transfer archives and retained the latest three; it did not remove
backups, Docker images, volumes, imports or release verification records.

Use the exact release's low-memory support scripts, including the pinned
networkless `backup_volume_reader.sh`. That reader has now been exercised in
real stopped-writer backups; the earlier local-only status below is historical.
No authenticated production UI, installed external-client or sustained-load
acceptance is claimed. See the
[current release record](../execution/NOISE_SUMMARY_RELEASE_2026-10-23.md).

## Previous audited production — 2026-10-19 (historical)

The audited production was **50f6de4 / 20261017_0052**, independently audited at
**2026-10-19 12:27:23 UTC / 20:27:23 +08:00**. Exact-source CI **39231559224**
attempt 1 passes all five jobs; running API/Web digests match its manifest.
API/Web/PostgreSQL health, worker `alive_idle`, HTTPS and login-page smoke pass.
Applications have zero restarts/OOM at audit and the 12:50 UTC recheck.
Five Web log errors naming invalid Server Action ID `x` were reviewed and a
synthetic negative check returned 404; this is not a zero-error-keyword claim. See the
[release and cleanup record](../execution/OOM_RELEASE_2026-10-19.md).

The migration command completed with no pending schema upgrade and unchanged
administrator deployment configuration. PostgreSQL was not restarted;
production `.env`, Compose/Nginx, operational checkout and user imports were
not changed. Verified five-component backup **chat-reader-20261019T115316Z**
precedes replacement; it is not claimed as a stopped-writer atomic snapshot.
Retention removed three old verified backups and keeps the 2026-10-18 and
2026-10-19 recovery points. Shared hardlinks do not constitute independent
physical copies. Current/direct rollback is **50f6de4/f3b331a**, both at 0052;
exact old images remain. Any rollback across **0052→0051** still needs a fresh
backup and consent-revoking downgrade before old code starts.

Use the exact release's lightweight `support/deploy/verify_runtime_health.sh`
via `sh`; old operational-checkout scripts may drift. Never run full diagnostics
in the serving API or apply check-only overlays with `up`. Production's
preflight/backup helpers permitted an implicit Compose build when their default
image was absent, producing one unused `latest` image, subsequently removed.
The **2026-10-21 local-only** repair replaces these one-offs with
`backup_volume_reader.sh`: pin the existing (possibly stopped) API container's
locally verified immutable image and all four mounts, then use a 64 MiB,
no-pull/networkless/read-only Docker reader. Missing sources fail closed.
Ship the shared reader with both callers. The shell regression is locally
verified, not actual Docker/Linux/stopped-writer backup or production acceptance;
this remains **P1 for release verification**. `compose run --no-build` is not
used. See [repair and boundaries](../execution/OPS_BACKUP_READERS_2026-10-21.md).

Shared RAM remains about **1.83 GiB**, with roughly **340.5 MiB** available at
audit. This is not 60-minute/2 GiB business-load, Docker PID 1 or authenticated
browser acceptance. Fixed default Skill ZIPs remain unchanged. Source-specific
historical data checks are retained in the
[previous feature release](../execution/FEATURE_RELEASE_2026-10-19.md), not
claimed as rerun during this deployment.

## Previous OOM repair — 2026-10-17

The former **3e68d1f/0051** acceptance and its same-schema 3e68d1f/aea13fe
rollback were valid at that time. They do not override the new 0052 boundary.
Their diagnostics isolation, backup and verification history remains in the
[OOM release record](../execution/OOM_STABILITY_2026-10-17.md#accepted-release).

## Previous accepted UX release — 2026-10-16

The previous production was **`aea13fe`**, Alembic **`20261015_0051`**, accepted
2026-10-16 at 15:34:26 UTC. The
[release acceptance](../execution/UX_RELEASE_2026-10-16.md#accepted-low-memory-deployment)
own exact-source CI 38902167421 attempt 2, original artifact 12050797955,
independently verified images/support and the prior preflight/OOM incident.
Never build application images on the workstation or King.

After user authorization, only Web/API/worker were stopped. A verified
five-component original backup preceded non-deleting isolation of 12 orphan
files (974,628 bytes); original bytes, metadata, independent copies and private
restore manifests remain outside active assets. All database rows/other stores
were unchanged and the original asset tree is exactly reconstructible.
The additive 0050→0051 migration leaves existing reviewed ranges NULL: no source
rewrite, owner-auth reconciliation or backfill. All old columns in 84 tables,
four storage roots, 313 attachment hashes and 67 live stable counts pass.
API/Web are healthy, worker fresh, new services zero restarts/OOM/startup errors;
authenticated read-only HTTPS acceptance passes. No live full-hash sweep or
production interactive-browser acceptance is claimed.

PostgreSQL identity/start/restarts, production environment, Compose, Nginx and
operational checkout are unchanged. The preflight old-API OOM remains a real
incident; full internal diagnostics was not repeated. Low-memory verification
used bounded one-offs while writers stopped and lightweight Docker/SQL/HTTPS
readiness afterward. Compose 2.27 uses release-only `pull_policy: never`,
not unsupported `run --pull never`; resource overlays were not used for `up`.

That release's current/rollback pointers were **aea13fe/84988a2**, with exact old images loaded.
Rollback must stop writers and run the tested consent-revoking 0051→0050
downgrade before starting old API/worker; dropping the column or switching
images alone is unsafe. A warning is installed in release-state.
See [deployment boundary](../deployment.md#rollback-across-0051).
Verified backups are `chat-reader-20261012T143850Z` and
`chat-reader-20261016T152523Z`; the latter preserves every original file,
including all 12 isolated items. Only the older 20261008T134403Z point was pruned,
after acceptance. Independent orphan preservation remains outside retention.

Temporary exports use Root-controlled three-minute retention and protected downloads.
Backup tools are installed; successful release finalization retains two verified
snapshots and reuses identical components. There is no scheduled backup or off-site copy.
SMTP is unconfigured; support requests remain available in the application.
API/worker Compose declares IMPORT_GATEWAY_FILE_LIMIT_MB and MAX_ADAPTIVE_IMPORT_TOTAL_MB;
raising limits still requires aligning Nginx and application limits. This release
does not change environment, Compose, Nginx, PostgreSQL or business volumes.

## Historical deployment (2026-10-04)

Production source `5ef984af86d6b36b7cfac8f1a82d8118d6434d51` from CI
`37208932974` is deployed; Alembic remains `20261003_0046`. Verified backup:
`/opt/chat-reader/backups/chat-reader-20261004T151827Z`. API/Web/PostgreSQL are
healthy and worker is idle. Three-width read-only settings, Task Center and search
checks pass. PostgreSQL/environment and 301 attachment checksums are unchanged.

Context/Skill streaming upload locations clear the upstream Connection header
(`proxy_set_header Connection ""`) so early authorization responses stay 401;
Nginx validation/reload and repeated 1 KiB/12 MiB live probes pass.
User-requested cleanup removed 12 superseded Chat Reader tags, freeing about
803 MiB. Backups and the verified previous `0219fd5` image archive remain.
**Rollback requires docker load of the archived images before selecting the old
release state.** See `/etc/chat-reader/release-state/rollback-requires-load.txt`.
Detailed provenance, failed probes and cleanup boundaries: [deployment record](../execution/DEPLOYMENT_UX_2026-10-04.md).
Earlier checkpoints below are historical and do not override this live snapshot.

2026-10-02 已部署的版本与诊断扩展：生产镜像构建参数 `BUILD_REVISION` 为完整40位
小写 Git commit；省略则帮助页显示未知，非法非空值拒绝构建。GitHub workflow
将当前 `GITHUB_SHA` 注入 API/Web，production Compose 本机构建也传递该可选参数。
API 将其写入镜像内 `app/build_metadata.json`；Web 将其编译到客户端配置。
运行时不读取环境值来代替构建来源。独立镜像检查同时核对应用内版本与 OCI label。
本地生成的 API metadata 被 Git 忽略。新增 `/api/app-info` 与 Root 专用
`/api/admin/runtime-status` 不改变 health、loopback运维入口、数据库migration或
离线包；详见 [Observability Contract](OBSERVABILITY_CONTRACT.md)。不需要新增运行时
secret，发布和部署仍是独立步骤。

2026-10-02 已部署的归档扩展：系统导出 `.cr v5` 保留 v4 显式归属映射和旧 v5 无配置扩展兼容；新配置 schema 1 保存个人授权、系统发布、偏好及功能/访问策略。普通账户恢复后重设密码，目标 Root 凭据不变；启用邮箱验证的策略恢复前要求目标已配置 SMTP。个人恢复新增幂等 receipt migration，当前唯一 head 为 `20261002_0042`（包含归属选择表）。上传沿用 `BUNDLE_MAX_COMPRESSED_BYTES`（默认 512 MiB）；Nginx 为精确路径 `/api/me/archive/previews` 与 `/api/system/archive/previews` 添加 520 MiB multipart 上限并直连 loopback FastAPI，避免 Next rewrite 缓冲截断。导出现在同时验证上传/展开大小、文件/对象数量、单对象及 JSONL/manifest 限制；容量失败需一致核对 `BUNDLE_MAX_*`、`CANJSON_MAX_LINE_BYTES` 和网关上限后重试，不静默忽略附件。没有新增环境变量；此次发布已同步两条精确网关规则。系统预检、持久归属映射和恢复已接入 worker 与管理员页面，详情见 [Data Archive Contract](DATA_ARCHIVE_CONTRACT.md)。应用归档不能替代部署前服务器备份。

## Historical deployed snapshot (2026-10-02)

Production runs `ad223cd4bcbbad7a4ff0c5ea5f33ed2846f3a3ca` from successful
Actions `36955004824`, with Alembic `20261002_0042 (head/current)`. Verified
backup: `/opt/chat-reader/backups/chat-reader-20261002T031735Z`. Only prebuilt
API/worker/Web images were replaced; PostgreSQL identity/start time, the
administrator configuration and `.env.production` remain unchanged. Runtime
image IDs and authenticated/public checks are in the
[deployment record](../execution/DEPLOYMENT_SETTINGS_2026-10-02.md).

The current image pointer is authoritative in `/etc/chat-reader/release-state`;
previous `5877558` images and the backup are retained. The live Compose runtime
settings match the release template; only unused local-build revision args
differ, so the existing server checkout was preserved. Exact archive upload
routes are installed through the dedicated Nginx snippet. No data/image cleanup
was performed. Root free space is about 9.2 GiB.

Production SMTP is not configured. Email verification and email-change delivery
remain unavailable; existing account access is unchanged. Public login rendering
and authenticated HTTP smoke pass; full owner desktop/mobile browser acceptance
is recorded separately as NOT_VERIFIED.

## Previous deployed snapshot (2026-09-30)

Production runs source `5877558070311d1728974198f37a4500d25233b1` from Actions
run `36669226287`. API/worker image ID is
`sha256:6b93c70651a2f2cc59172b5d24bc8d928688efe5b115e8a3121398ed43e0a7ce`;
Web is `sha256:f7f57a76660e7e2d08e5e4c6e711eaa7618a8044057626bb742d6eff36accdc0`.
All CI quality, authentication/PWA and independent artifact gates passed.

Verified backup: `/opt/chat-reader/backups/chat-reader-20260930T053642Z`.
Application writes were briefly stopped to copy consistent storage; PostgreSQL
was not stopped, restarted or replaced. The existing Compose and helper
contents match the release source after newline normalization, so the dirty
server checkout and `.env.production` were preserved. Deployment support and
provenance are retained in `/opt/chat-reader/releases/5877558070311d1728974198f37a4500d25233b1`;
runtime image revision is authoritative, not the server checkout's old HEAD.

Runtime health, worker heartbeat, HTTPS, anonymous private-route 401, attachment
integrity and Alembic `20260927_0033` passed. The operator confirmed that login
now reaches the library after Ctrl+F5. Full agent-driven authenticated
desktop/mobile/logout acceptance remains `NOT_VERIFIED`; it is distinct from
the operator-confirmed resolution of the reported login failure.

Only the current four Chat Reader image tags remain. Exact old-image removal
reclaimed about 263 MiB; removal of the consumed transfer archive brings the
measured free-space increase to about 446 MiB. Root has about 12.3 GiB free with
all backups retained. `/etc/chat-reader/release-state/current-images.env` is
authoritative; the root `current-images.env` now links to it. No direct rollback
image set is retained (`rollback_revision=none`). Business volumes and other
applications were untouched.

## Previous deployed snapshot (2026-09-27)

That release was source `97146a69233b22da1caf250adac380e3802d764f`
from GitHub Actions run `36299691874`. API/worker digest is
`sha256:f53face550496986b2fdf6660298096c3bd3adda94f1775af20cd946bfa3a4d9`;
Web is `sha256:6f5afdd734ac3eb90c8ff32cd488024eff06c75b31b47db89fe5df0160580883`.
Runtime health, worker heartbeat, HTTPS entry and migration head
`20260927_0033` passed, and PostgreSQL retained its prior container identity
and start time. The verified five-component backup is
`/opt/chat-reader/backups/chat-reader-20260927T064519Z`.

The operator elected not to retain a previous application image generation.
Release state therefore has a required current pointer and no rollback file;
`verify_release_state.sh` reports `rollback_revision=none`. Exact obsolete Chat
Reader image tags, the stale unversioned API image and superseded release
transfer were removed after verification. Named volumes, database data, user
storage, backups and `.env.production` were preserved. Root usage is about 62%
with roughly 15 GiB available. Authenticated owner Web acceptance remains an
operator step.

The preceding deployed snapshot was source
`2e7e7577b9b6b44e392fed6c00800470ee0a90b4`, built by GitHub Actions run
`36242345790`. API/worker digest is
`sha256:a2dd5439a8ce10c08dc85b95be6da165924d3e5087eaf477c23d709bb715aa5a`;
Web is `sha256:f5ad3416b4fbb6d868e84d57f1a637824aa8e09c3eac890da5df4e7fb72c70d0`.
The verified backup is `/opt/chat-reader/backups/chat-reader-20260926T130202Z`;
release state records `2e7e7577` as current and `027a148b` as direct rollback.
Runtime health, worker heartbeat, HTTPS entry and migration head passed. The
transferred archive and failed-preflight `chat-reader-api:latest` image were
removed; no named volume, PostgreSQL data, user storage or production
environment file was changed.

The preceding deployed snapshot was `027a148b509a4503a45e3d21036ad2edf72c5389`
from GitHub Actions run `36226227092`.
API/worker image digest is
`sha256:56c7a2d6172ac5a21ca28a04e76cfecc04fd72b597535f0135ec20984326133c`;
Web is `sha256:de261f62dcfd64c5c4be7b92146f816cbb15dd0d9eb9c086f614ff0adb3afcf4`.
Runtime health, worker heartbeat, HTTPS reachability and migration head
`20260902_0032` passed after rollout. PostgreSQL was not restarted. The
verified five-component backup is
`/opt/chat-reader/backups/chat-reader-20260926T102225Z`.

Only the current `027a148b` Chat Reader image set remains after operator-requested
cleanup. The stale image rollback pointer was removed; recovery uses the three
independently verified backups `20260926T102225Z`, `20260926T055815Z` and
`20260902T014223Z`. Cleanup removed redundant backups, obsolete release
transfers, unused build images/cache, inactive VS Code Server versions and old
journal files. Named volumes, PostgreSQL data, user storage and
`.env.production` were not touched. Root free space is about 18 GiB.

The explicit attachment upload limit is 1 GiB with a 1040 MiB exact Nginx
allowance on `/api/attachment-upload-sessions/`. Import and Adaptive Import
remain 500 MiB with 520 MiB exact routes. Browser preview remains capped at
50 MiB; authenticated 1 GiB acceptance is left for operator verification.

The preceding `094abf4` and `b303930` snapshots below are retained as historical deployment
evidence and rollback context.

The active production source is `b3039300c3df1001b5afe92d0849fe9fc9addeae`
from GitHub Actions run `36087943707`. The release used prebuilt OCI images,
the exact migration image and explicit immutable `API_IMAGE`/`WEB_IMAGE`
bindings; only the API, import-worker and Web services were recreated.
PostgreSQL was not restarted or replaced. Alembic `20260902_0032` is current.
Runtime health, HTTPS reachability, worker heartbeat and anonymous private-route
boundaries were verified after rollout. Owner-authenticated production UI
acceptance remains `NOT_VERIFIED` for operator-run Web verification.

The three exact large-upload routes bypass Next.js and stream from Nginx to a
loopback-only FastAPI listener. A 65 MiB anonymous gateway probe reached the
API without Next.js body-limit or proxy-reset errors. Application limits are
500 MiB and exact Nginx limits are 520 MiB; authenticated upload acceptance is
still separate and `NOT_VERIFIED`.

The 2026-09-02 settings-visibility rollout used archive SHA-256
`691b71b7822025610d0d80cfc6ef19f33b316f30312042f70b2b31b627f843ef`.
API/worker digest is `sha256:be80e8c9cb5e08bb5a5bbb182e1752b88757e108ef42751cc4f51a4b3eb8f59c`;
Web digest is `sha256:b093609b0b1001bb9869f794a1b9d0479aa443ade1f8b81b21976a28ffe09c84`.
Backup `/opt/chat-reader/backups/chat-reader-20260902T014223Z` passed the
five-component verification. Only API, import-worker and Web were recreated;
PostgreSQL identity and `StartedAt` were unchanged. Public HTTPS/API health
returned 200 and anonymous admin access returned 401. Browser-authenticated
acceptance is intentionally left for the operator and remains `NOT_VERIFIED`.

The single immutable Root Admin is deployment-configured only by the server
`.env.production` pair `ADMIN_EMAIL` / `ADMIN_PASSWORD`. The migration consumes
the pair when it changes; unchanged values do not overwrite a password changed
in the Web UI. Share and Offline remain separate permission boundaries.

## Working-tree editor and attachment preview changes

The current working tree raises only the attachment upload limit to 1 GiB and
uses an approximately 1040 MiB exact Nginx allowance for that route. Import
and Adaptive Import remain 500 MiB with 520 MiB exact routes. Browser preview
is capped at 50 MiB for previewable attachment types; larger files remain
downloadable. These values are active in the deployed release above.

## Import Preview request boundary

The application and proxy limits in this section are 500/520 MiB respectively.

The application limit defaults to 500 MiB per user-uploaded file and Preview
accepts at most one JSON plus one Markdown file. Nginx keeps a 60 MiB global
boundary and larger allowances only for the documented upload locations.
Those locations stream directly to the API's loopback-only port with
`proxy_request_buffering off`; they do not traverse the Next.js rewrite, whose
proxy request clone is intentionally unsuitable for hundreds of MiB. The API
still enforces the per-file limit before parsing.

Adaptive batches use the separate exact `/api/adaptive-import/sessions`
location with `client_max_body_size 520m`; application limits remain 500 MiB
per file, 512 MiB total and 500 files. No other route inherits this allowance.

Ordinary attachment upload items use `MAX_ATTACHMENT_FILE_SIZE_MB` (1,024 MiB by
default), independently of the import parser limit. The exact
`/api/attachment-upload-sessions/` Nginx location allows 1,040 MiB for multipart
overhead. Large attachment staging is a bounded disk copy using its own
admission slot; parser-backed imports retain the memory reserve check and return
a retryable 429 when memory is low.

## Context and Skill upload boundary

Context returns at `/api/conversations/{uuid}/continuation/returns` stream directly
to loopback FastAPI with a 520 MiB gateway allowance and the existing 512 MiB
compressed-package application limit. Personal `/api/skills` creation/revisions
and `/api/admin/system-skills/bundle` creation/revisions use a separate 20 MiB
gateway allowance for the 16 MiB Skill limit. Anchored locations preserve ordinary
routes. Direct Current/Index updates remain below 10 MiB combined and use the
normal API path. No gateway rule bypasses application authentication/ownership.

The marked Context/Bundle block in `deploy/nginx-chat-reader.conf` must be installed
in the existing TLS server during release without replacing other configuration.
`python scripts/verify-context-upload-proxy.py` starts isolated Nginx/upstream
listeners and checks actual 12 MiB body hashes, forwarded auth headers, over-limit
rejection and unrelated paths. CI runs it with nginx-light; this is transport
evidence, separate from the authenticated application and production smoke gates.

## Worker memory boundary

Production Compose sets `import-worker.mem_limit` to `${IMPORT_WORKER_MEMORY_LIMIT:-640m}`. Override it only through the production environment; do not replace `.env.production` and do not remove named volumes. Conversation merge must remain below this limit through bounded canonical copy batches.

Before an incremental production update, create and validate both the PostgreSQL custom-format dump and read-only archives of `import-storage`, `export-storage`, `offline-storage`, and `asset-storage`. Source deployment archives must exclude `.env.production`, named-volume data, user import directories, caches, and browser traces.

## Owner-authenticated browser verification checklist

For external browser acceptance, set
`PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` to an absolute, operator-provided
Chromium executable and run `corepack pnpm run verify:chromium` before the
Playwright gate. The check records only the executable basename and version;
it does not persist the local path. CI continues to use its bundled browser.

Before replacing API/worker/Web, record the PostgreSQL container `StartedAt`
and optionally its ID. After the rollout, run
`deploy/verify_postgres_unchanged.sh <container> <started-at> [container-id]`.
This read-only check fails if PostgreSQL was restarted or replaced.

After a rollback, run
`deploy/verify_rollback_smoke.sh <base-url> <migration-container> <expected-revision>`.
It checks health, the anonymous private-route 401 boundary and the database
migration head through the existing migration container. It performs no
rollback or mutation.

Health checks, anonymous API checks, and production-equivalent Playwright runs
do not prove that the deployed owner workspace works end to end. Every release
that changes owner-facing Web behavior must record this independent status:

| Status | Meaning | Required evidence |
| --- | --- | --- |
| `PASS` | The exact deployed source was exercised with an approved owner session. | Login, one changed-area flow, logout, and the relevant desktop/mobile checks; record source SHA and browser environment, never credentials or page content. |
| `NOT_VERIFIED` | No approved owner session or browser-control surface was available. | Record the missing capability and keep production UI acceptance separate from health/CI results. |
| `BLOCKED` | An owner session was available but the required flow failed or a release safety gate prevented execution. | Record the failing gate and recovery action; do not report production acceptance as PASS. |

The release report must include the status even when no owner-facing code
changed. A production-equivalent authenticated run may be listed separately,
but it cannot upgrade `NOT_VERIFIED` to `PASS`. Do not create production data
solely for this check; use synthetic/disposable data and remove it through the
supported application path when the environment permits.

The 2026-08-09 Adaptive Viewer rollout used GitHub Actions run `31294947752` for commit `a89bc28`; the archive SHA-256 was verified as `4d48d4d55c461be318c5ccab2b06eaabeefb11e1c32dcb73b2201aa3d833e5be` on both ends. Backup `/opt/chat-reader/backups/adaptive-viewer-20260809T050228Z-a89bc28` contains a validated PostgreSQL custom dump and all four business-volume archives. King only pulled source, loaded images, ran migration and recreated services with `--no-build`; `.env.production`, named volumes and the disabled Scanner policy were unchanged.

最后核验：2026-09-02

本页维护运行边界和配置名称。可复制的本地/生产步骤分别见 [本地开发](../development.md) 与 [生产部署](../deployment.md)。

## 运行拓扑

| 环境 | Web/API | 数据库与文件 | 入口 |
| --- | --- | --- | --- |
| 本地 | Next dev + Uvicorn + worker | 本地 PostgreSQL + storage dirs | `localhost:3000` |
| 生产 | Compose Next standalone + Uvicorn + worker；scanner 为可选 profile | PostgreSQL/import/export/offline/asset named volumes | reverse proxy -> Web |

生产 Compose 的 `migrate` one-shot service 在 API/worker 前执行 Alembic。PostgreSQL 和 API 位于内部 network，宿主机只需暴露 Web；反向代理负责 TLS 和访问控制。

## 环境变量

| 变量 | 所有者 | 用途 |
| --- | --- | --- |
| `APP_NAME`, `APP_ENV` | API/worker | 服务名称和环境 |
| `DATABASE_URL`、`PGPASSWORD`、`READER_DATABASE_ROLE` | migrate/API/worker | 生产模板分服务注入，用户名固定，密码来自各自的 `READER_MIGRATOR_DB_PASSWORD`、`READER_API_DB_PASSWORD`、`READER_WORKER_DB_PASSWORD` |
| `POSTGRES_DB/USER/PASSWORD` | Compose | 专用数据库初始化与一次性准备，运行期应用不接收初始化密码 |
| `CORS_ORIGINS` | API | 直接跨域请求 origin |
| `PUBLIC_WEB_BASE_URL` | API | Share 等公开 URL base |
| `MAX_IMPORT_FILE_SIZE_MB` | API | 导入大小上限 |
| `UPLOAD_HEAVY_THRESHOLD_MB`, `UPLOAD_MAX_ACTIVE_ANALYSIS`, `UPLOAD_QUEUE_MAX_SIZE`, `UPLOAD_MEMORY_RESERVE_MB`, `UPLOAD_ANALYSIS_MEMORY_FACTOR`, `UPLOAD_QUEUE_WAIT_SECONDS` | API | 重型分析串行准入、输入工作集估算、内存保留与队列 |
| `IMPORT_SMALL_ZIP_ENABLED` | API/worker | 默认 `true`；仅对满足 [ZIP 有界合同](ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#bounded-small-zip-memory-policy) 的单正文归档使用 192 MiB 准入，128 MiB 保留、64 MiB 工作集上限；`false` 回到标准准入。不是全局降低保留量或增加容器内存。 |
| `MULTIPART_SPOOL_MAX_SIZE_KB` | API | multipart 单文件内存 spool 阈值；超过后使用任务临时目录，默认 64 KiB |
| `IMPORT/EXPORT/OFFLINE/ASSET_STORAGE_DIR` | API/worker | artifact and attachment roots |
| `ATTACHMENT_SCANNER`, `ALLOW_UNSCANNED_ATTACHMENTS` | API/worker | `disabled|clamav|remote` provider 与未扫描对象使用策略 |
| `CLAMAV_HOST/PORT/TIMEOUT`, `REMOTE_SCANNER_URL/TOKEN/TIMEOUT` | API/worker | 可选本地或远程扫描节点；disabled 时不使用 |
| `ASSET_STORAGE_BACKEND`, `ASSET_S3_*` | API/worker | `local` 或可选 S3-compatible 对象存储 |
| `COMPLEX_ATTACHMENT_PREVIEW_ENABLED`, `ATTACHMENT_PREVIEW_ORIGIN` | API/Next build | optional sandboxed Office/archive preview; disabled unless a separate origin is configured |
| `IMPORT_WORKER_POLL_SECONDS`, `IMPORT_STALE_AFTER_SECONDS` | worker/API | queue 轮询与 stale 判断 |
| `IMPORT_COMMIT_INLINE` | 测试/调试 | 绕过 worker 的显式开关 |
| `API_INTERNAL_URL` | Next server | FastAPI upstream |
| `WEB_BIND_ADDRESS`, `WEB_PORT`, `API_PORT`, `API_WORKERS` | Compose | Web 绑定、API loopback 上传端口与进程并发；`API_PORT` 不得绑定公网地址 |

真实值只存在 `.env`/`.env.production` 或 secret manager，不写入文档。

## 持久化与健康

- 服务在已知可用内存不足、诊断任务互斥等待/超时或 PostgreSQL 只读探针异常时，
  应健康拒绝诊断／标记 readiness 失败，不应把诊断峰值施加给 serving API。
  `deploy/verify_runtime_health.sh` 只做轻量容器状态和单行 worker heartbeat 查询；
  完整报告只可通过 `deploy/run_internal_diagnostics.sh` 的 one-off 限额路径执行。
  详见 [2026-10-17 OOM 诊断修复记录](../execution/OOM_STABILITY_2026-10-17.md)；
  该源码候选 CI／生产验收完成前，不代表当前生产已获得修复。
- named volumes：`postgres-data`、`import-storage`、`export-storage`、`offline-storage`、`asset-storage`；只有启用 `scanner` profile 时才使用 `clamav-data`。
- 附件对象不使用静态公开目录；发布前必须备份 `asset-storage`，迁移/回滚不得删除该 volume。替换镜像前在 API 容器运行只读 `python -m scripts.verify_attachment_storage`，将数据库对象、活动 Attachment 和 local asset files 对账；非零结果或不完整扫描必须停止发布。`--verify-sha256` 是显式的全内容校验，默认检查存在性和大小。该检查不自动修复或删除，无主对象仍交给独立的人工 cleanup 决策。附件 GC 默认 dry-run，只有人工确认后才使用 `apps/api/scripts/gc_assets.py --execute`。
- King 的约 2 GiB 单用户部署固定使用 `ATTACHMENT_SCANNER=disabled`、`ALLOW_UNSCANNED_ATTACHMENTS=true`，不启动 `scanner` profile 或 ClamAV。当前部署主动关闭附件恶意软件扫描和内容安全审查。附件以 `scanner_disabled`/`unscanned` 状态正常使用，中文 UI 显示“未扫描”。这是当前单用户部署的已接受策略，不代表文件已经通过安全检测。Scanner Provider 抽象保留，但本轮不部署本地或远程扫描节点。消息保存不重新读取或扫描已提升的附件对象。
- 复杂附件预览默认关闭。未配置独立 preview origin 时 Office/ZIP 只下载；HTML 可作为转义文本读取，SVG 只通过浏览器图片上下文展示，不作为可执行文档注入。
- healthcheck：PostgreSQL、API、Web；worker 通过进程、日志和 job heartbeat 观察。
- Docker json-file 日志已配置轮转；仓库没有集中式日志/APM。
- `deploy/backup.sh` 生成 PostgreSQL custom-format dump；Release M 的五部分
  备份校验、隔离恢复前置检查和完整性审计见
  `docs/system/DISASTER_RECOVERY_RUNBOOK.md`、
  `deploy/recovery_preflight.py` 与 `deploy/recovery_integrity.py`。
- `deploy/backup_retention_report.py` 只读盘点备份目录。默认保留最新 3 份
  结构完整备份和 30 天内备份，支持显式保护基线；更旧的完整备份只标记为
  `REVIEW_OLDER_COMPLETE`，不代表允许删除。不完整、时间未知、符号链接或
  扫描截断均 fail closed；默认只输出聚合计数和字节数。

## 运行约束

- 运行时必须是 PostgreSQL；没有 SQLite fallback。
- King 约 2 GiB 主机不得执行 Next production build。2026-08-06 即使先暂停约 418 MiB 的 worker，构建仍使 PostgreSQL checkpointer 被 OOM kill；数据库完成 WAL 恢复，随后 custom dump 已通过 `pg_restore -l`。后续必须在 CI/独立 Linux 构建机生成镜像，通过 registry 或 `docker save/load` 交付。
- `.github/workflows/build-release-images.yml` 提供手动 Linux runner 构建：同步 GitHub 后生成 API/worker/migrate/Web 镜像归档；King 只拉取对应提交、校验并 `docker load`，再运行 migration 并使用 `docker compose --no-build` 更新服务。2026-08-06 的源码附件发布运行 `31083578130` 已用提交 `af17c93` 完成该链路，发布前备份为 `/opt/chat-reader/backups/release-20260806T081207Z-af17c93`。该流程不得覆盖 `.env.production` 或删除 named volumes。
- 2026-08-08 的附件呈现与任务清单发布使用提交 `65585eb40ca1ad44eaeb2ebbe8b6d6be309ddcdc`、GitHub Actions run `31242030506` 和归档 SHA-256 `ef3480b2c0afa3b69ed342e53c602ca5028d523561f7859a196683c0af8ea18d`。有效发布前备份为 `/opt/chat-reader/backups/release-20260808T053116Z-4983a8d`；King 仅执行 `git pull --ff-only`、`docker load`、migration 和 `--no-build` 重建。部署后 API/Web/PostgreSQL healthy、worker running、Alembic 为 `20260806_0021 (head)`，ClamAV 继续停止。请求的 Chrome 扩展未连接，因此本批次生产视觉点击验收仍为 `NOT_PRODUCTION_VERIFIED`。
- 2026-08-09 Attachment Viewer 最终发布提交为 `5baea32cdada3ed22ae01268cac128f88fa9f527`。首次 run `31267864860` 暴露 Docker builder 640 MiB heap OOM；修正只作用于外部构建阶段，run `31268057540` 和最终 run `31269172465` 均成功。最终归档 SHA-256 为 `55a53e8606ae1e404255729dbb566172913997b3678648e3630b95be73400f6e`；发布前备份 `/opt/chat-reader/backups/release-20260808T170034Z-254b5bb` 包含已验证 PostgreSQL dump 和四个业务卷。King 仅执行 `git pull --ff-only`、`docker load`、migration 与 `--no-build` 服务更新；PostgreSQL 未重启，API/Web/PostgreSQL healthy、worker running、Alembic `20260806_0021`、ClamAV stopped。真实 Chrome 核心 Viewer 验收 PASS；条件 PWA/Offline 与可选复杂 Viewer 仍按各自状态记录。
- 2026-08-10 lifecycle stabilization release 使用 commit `200cf9e` 和 Actions run `31362680316`。`chat-reader-images.tar.gz` SHA-256 `f864e609c5a108e8fd98545d73d1ff037f4e39a7ff2257a7da6b7a61d7310154` 双端校验通过；备份 `/opt/chat-reader/backups/stabilization-20260810T064736Z-200cf9e` 包含验证过的 PostgreSQL dump 与四个业务卷归档。King 从已加载镜像执行 migration，再以 `up -d --no-build --no-deps` 重建 API/worker/Web。API/Web/PostgreSQL healthy、worker running、Alembic `20260806_0021`、Scanner disabled。此次 Chrome bridge 不可再用，部署后真实点击验收保持 `NOT_PRODUCTION_VERIFIED`，不得用 health 替代。
- Library 离线冷启动需要先在线准备壳并下载资料。
- 生产 OpenAPI 不通过 `/api/openapi.json` 暴露是当前代理边界，不表示业务 API 缺失。
- 仓库 `deploy/nginx-chat-reader.conf` 是示例；真实 TLS/证书配置位于仓库外。

<a id="最后生产证据"></a>

## 早期生产证据（历史）

2026-07-29 的执行档案记录 production migration `20260728_0016`、Web 离线 TOC 补丁和服务健康。该记录不能替代下一次部署前的只读检查。详见 [执行档案](../execution/README.md)。
Release A freezes three runtime invariants: production requires a non-default `ATTACHMENT_CURSOR_SECRET`; Alembic preserves percent-encoded database URLs; and deployable images can only be produced after the repository quality gate succeeds. Security-header and provenance details are in [Release Safety Baseline](RELEASE_SAFETY_BASELINE.md).

## Operator-owned release state and bounded transfer cleanup

The server's mutable release pointer is operator-owned state, not repository
content. Store it under `/etc/chat-reader/release-state/` with mode `0700`:
`current-images.env` identifies the active immutable source revision. An
optional `rollback-images.env` identifies a directly recoverable previous
revision when the operator chooses to retain one. Every present file must
contain a non-empty `RELEASE_SHA` value, and current/rollback values must be
different. When no previous image generation is retained, remove the rollback
file instead of leaving a stale pointer. Verify the state before a rollout with
the read-only helper:

```bash
sh deploy/verify_release_state.sh /etc/chat-reader/release-state
```

Do not put credentials, database URLs, or user data in these files. They are
deployment pointers only and should be backed up by the operator's host-state
procedure, separately from application volumes.

After health, migration, browser and recovery checks pass, keep the current
and verified rollback archives. Use a private, operator-owned Linux transfer
directory. An empty retirement list selects nothing. Retire only a completed
image transfer that is no longer referenced by any release, active job or
recovery point. Obtain `OLD_SHA256` from the verified original release record.
The default is a report-only dry run.

```bash
python3 deploy/cleanup_release_transfer.py \
  --transfer-dir /opt/chat-reader/releases \
  --keep chat-reader-images-current.tar.gz \
  --keep chat-reader-images-rollback.tar.gz \
  --retire chat-reader-images-old.tar.gz "$OLD_SHA256"
python3 deploy/cleanup_release_transfer.py \
  --transfer-dir /opt/chat-reader/releases \
  --keep chat-reader-images-current.tar.gz \
  --keep chat-reader-images-rollback.tar.gz \
  --retire chat-reader-images-old.tar.gz "$OLD_SHA256" \
  --execute
```

Repeat `--keep` for any further protected files. The helper checks direct
regular files, links, retirement digests, file identities and exclusive Linux
file leases. An open transfer or unsupported lease blocks removal. A report
on other platforms cannot verify live readers. `candidate_bytes` and
`removed_bytes` are logical file lengths. Measure actual free space separately.
This helper never enumerates other files for deletion or removes directories,
image layers, named volumes or backup chains.

The explicit `--execute` step is an operator action after the recovery chain
has been verified. Never replace it with `docker image prune`, a wildcard
delete, or cleanup of named volumes/backups.
# Settings migration chain (deployed 2026-10-02)

The chain starts at `20260930_0034` after `20260927_0033` and was deployed
through `20261002_0042` with the ordinary backup and migration gates. It adds approval/verification state, email grants and personal noise
preferences; no existing user import files or browser data are transformed.
Existing ACTIVE accounts do not acquire a new verification requirement.
Legacy disabled accounts with an approval-review record stay conservatively
rejected because the old schema cannot distinguish rejection from later disable.

Email verification uses the existing `SMTP_HOST`, `SMTP_PORT`,
`SMTP_FROM_ADDRESS`, `SMTP_STARTTLS`, `SMTP_USERNAME`, `SMTP_PASSWORD` and
`PUBLIC_WEB_BASE_URL`. Do not enable it before mail configuration is usable.
The admin UI reports configuration presence, not tested delivery health.
The 2026-10-02 deployment preserved credentials and the production environment.
SMTP remains unconfigured. Downgrade removes pending verification grants
and per-user rule preferences; prefer the established pre-release backup for
rollback rather than treating schema downgrade as data restoration.

Stage-six regular-account email changes reuse this SMTP configuration and the
existing EMAIL_CHANGE grant purpose. They require matching Web/API code, but
no additional migration or environment keys of their own. The later archive
migrations advance the current single head to `20261002_0042`. Root administrator email remains deployment-managed. SMTP
presence enables the form, while delivery failure remains a retryable error
and never changes the old address. The deployed form reports unavailable mail
until SMTP is configured.

`20260930_0035` follows `0034` on the same migration chain. It backfills existing
format revisions as personal grants before replacing the source-owner cascade
with SET NULL; it does not publish any existing format. Equivalent complete
revision sets receive aliases while old IDs remain intact. Apply with matching
API/worker code. Downgrade restores the source owner's personal label/status
but cannot represent shared grants; once a source account has been deleted,
it explicitly refuses downgrade. Restore the verified pre-release backup for
a full rollback rather than deleting retained formats to force downgrade.

`20260930_0036` follows `0035`: explicit cleanup decision timestamps and apply
leases. Existing automatically selected DELETE candidates reset to KEEP for
re-review; no message content is rewritten. Deploy matching Web/API/worker so
protected-range checks, saved decisions and preview tokens agree. The single
working-tree head is now `20261002_0042`; production remains unchanged.

`20260930_0037` follows `0036`, adding per-account revision/context-bound cleanup
exceptions with owner/scope uniqueness. It changes no existing message content.
Downgrade removes only these new exception records. Apply the migration before
the matching API and worker, because scans consult the exception table. The
trial/confirmation flow reuses the existing session signing secret and does not
introduce new deployment settings.

The isolated browser fixture must supply the same `API_INTERNAL_URL` during
both Web build (compiled rewrites) and Web startup (the import commit proxy).
Runtime configuration alone does not replace a compiled rewrite destination.

`20261001_0038` follows `0037`: backfill literal-rule grants and personal labels,
status and selected version before changing source-owner deletion to SET NULL.
It adds publications, aliases and revision configuration digests; nothing is
published automatically. Deploy the matching API/worker after migration because
rule listing and scans consult these relationships. Downgrade cannot represent
shared grants and refuses retained rules whose source account no longer exists;
use the verified pre-release backup for a full rollback. Full-family format
health checks reuse existing session JSON fields and add no migration or env var.

`20261001_0039` follows `0038`: add default focus/annotation position and a JSON
field-revision map to user preferences, plus account-scoped idempotent receipts.
Existing values stay intact and start at revision one; no browser storage or
package migration is required. Deploy matching API after the schema update,
then Web. Legacy PATCH still works and advances only changed field versions.
Downgrade removes the new default fields and receipts, so use the pre-release
backup if these values must survive rollback. Actual PostgreSQL tests exercise
upgrade/downgrade/upgrade, receipt cascade and concurrent requests.

`20261001_0040` follows `0039`: existing reading positions gain revision one,
and a subject/operation receipt table references conversations with deletion
cascade. Existing position values and anchors are unchanged. Deploy matching
API/worker after the migration and then Web; legacy position PUT remains valid.
Downgrade removes revision/receipt metadata while preserving positions. It does
not migrate Dexie or offline-package versions. PostgreSQL tests verify actual
upgrade/downgrade/upgrade, FK deletion, concurrent replay and competing updates.
