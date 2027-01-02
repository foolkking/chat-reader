# Project State

插件 `reader-v0.3.32` 已[正式发布并复核下载包](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#closing-jan)。[桌面文件已替换](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#retry-jan)，待浏览器重新加载。当前工作区有未发布的安装页缓存版本提示，以及[任务中心离线失败结果分页](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#task-pages-jan)；生产页面仍需等后续 Reader 发布。插件默认使用浏览器私有文件系统，也可选本机目录暂存密文。未封包可换位置重试，已封包从原位置续传。

生产 Reader 已于 2027-01-02 切换至 `v0.1.88`（`d278130b768976b9febd8fd4894496246fc8b314`），数据库仍为 `0074`，`.86` 保留为程序回退版本；[双域与服务状态证据](docs/evidence/production-deploy-2027-01-02/reader-v0.1.88.json)。这是签名宿主部署，不等同于已验证网页更新按钮或真实登录后的 Reader/写入流程；生产回滚和下一个恢复点仍待独立验收。`v0.1.87` 未发布。

下文按提交或专项记载的开发版结果保留其当时状态；“未发布/未上线”均指相应段落记录的候选，不覆盖上面标明的当前生产版本。

Reader [六份大包读回](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#extra-jan)通过，包括超额恢复。三档[混合负载](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#burst-jan)中轻量 256 MiB 五人完成，百人等待复核及千人首查仍有超时。已修正[窄屏定位和取消](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#jump-jan)。

开发版 `f7189663` 的[完整 CI](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#build-jan) 19 项通过。[插件大包、续签和桌面替换](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#plugin-jan)已核对。[256 MiB 五人持续操作](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#fair-jan)在轻量布局完成，[百人并发备份](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#backup-overlap-jan)有成功和超时记录，[千人同步首查](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#first-feedback-jan)仍待优化。未发布、未部署。

开发版 `efcd83a5` 的[完整 CI 与插件](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#ci-jan)、[接口与额度](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#data-jan)和[登录至离线再开](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#journey-jan)已核验。[扩展大包](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#scale-jan)与[千人轮换](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#cohorts-jan)单列。千人同步混合写入、生产切换仍待验，未发布。

开发版[阅读定位与 API 入口](docs/system/FRONTEND_ARCHITECTURE.md#reader-navigation)、[合并和复制](docs/system/BACKEND_AND_API.md#merge-and-copy)、[队列和回执](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#worker-queue)已分离。隔离环境完成[插件选段到入库](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#subset-wire)与[三档 4.3 GB 同包](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#matrix-4g)。1 GiB 同机全程缩短 37%，定位和保存位置变慢。持续并发与生产仍待验。

开发版[普通提交重试](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#ordinary-retry)区分无可用余量与暂时竞争，修复历史 Markdown 块快照。[四个 PG 分片和后台排空](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#queue-drain)在 `8d0b6a92` 上分片合计 8,681 过、3 个既定跳过。`7f3a9d97` 轻量 256 MiB 五人五轮完成并排空，512 MiB 百人有通过和超时，150 与 1,100 人均首轮失败。[程序升级、退回和双域演练](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#program-origins)通过，未上线。

开发版[空闲监督器](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#idle-probe)减少无任务时的数据库事务。[24 小时观测和托管短测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#idle-observation)分列。独立[混合负载候选](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#mixed-burst)曾在 512 MiB 下完成百人五轮，停表时另有 25 项后台任务未领取。合并版本与扩展容量仍待验，未上线。

开发版[插件大包暂存](docs/system/BROWSER_EXTENSION.md#opfs-staging)按段释放自有文件。[普通 Chrome 封包、独立解压与隔离 Reader 导入](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#extension-staging)通过 15,000 轮、15,000 个附件和单文件超过 4 GiB 的组合。[无痕窗口](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#private-window)另验 24.25 MiB 附件、空间不足重试和窗口隔离。未发布，未取得用户现场首错。

开发版[并发容量测试](docs/system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)在 GitHub 托管环境[独立回归 7 项通过](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#hosted-baseline)。同一服务输入下，256 MiB 的[轻量布局完成五人同步五轮](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#hosted-compact-five)，标准常驻布局登录余量不足。512 MiB 百人任务和 1 GiB 千人首次进度查询分别超时。持续容量目标未通过。

开发版[插件进度](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#plugin-progress)在同一 PostgreSQL 快照中核对绑定和当前分析。分析阶段少一次查询，提交读回略慢。[隔离百人复测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#plugin-progress)首错停止时，20 个分析任务未领，最老已等 65.586 秒。未上线。

开发版[多人压测](docs/system/PERFORMANCE_CAPACITY_CONTRACT.md#round-evidence)结束后按账号、角色和轮次核对完成情况。已[回放 17 轮事件](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#round-evidence)。百人两次首轮均只有 4 人完成，插件等待缺少实际排队时长。尚未通过容量验收。

开发版[后台清扫](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#maintenance-imports)分离了 HTTP 下载响应和事务清理，保留活动下载租约及提交后删除。新进程[隔离对照](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#maintenance-imports)中清扫阶段 CPU 降低，五人混合操作全程及尾延迟未改善。未上线。

开发版[会话与设备查询](docs/system/AUTHENTICATION_CONTRACT.md#session-projection)逐次查库，减少无关认证字段和续期后的重复读取。[专项与整栈复测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#session-projection)中五人五轮通过，百人仍有插件超时，未见整组提速。未上线。

开发版[阅读和编辑回执](docs/system/BACKEND_AND_API.md#write-receipts)在事务内固定版本、位置和附件，拒绝把其他账号的项目写入最近记录。[执行器准备超时](docs/system/OBSERVABILITY_CONTRACT.md#worker-pressure)与系统 I/O 故障分开记录。[隔离实测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#write-receipts)中查询减少，编辑的申请锁至提交时间仍有增加。未上线。

开发版[普通预览提交的资源等待](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#ordinary-retry)保留原任务及草稿，自动重领与手动恢复均复核到期和权限。[隔离 PostgreSQL 反例和验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#ordinary-retry)覆盖四种来源、执行中停止和旧回执。百人吞吐仍待验，未上线。

开发版[连续小预览](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#preview-reclaim)在余量充足时减少重复全堆回收，后台短事务合并设置超时。[五人五轮与百人诊断](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#preview-reclaim)显示预览 CPU 减少，百人仍未通过。未上线。

开发版[清扫与编辑后局部重建](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#derived-models)按任务加载所需模型。[隔离进程对照](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#derived-models)中两类任务执行阶段 CPU 合计减少 15%。512 MiB 五人五轮通过但用时更长，百人首轮仍有插件超时。未上线。

开发版[手工新建](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#first-turn)减少新消息历史查询，提交前批量读取完整首轮。已核对[项目资格、容量回滚和离线附件](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#first-turn-cost)。512 MiB 五人五轮通过，百人准备加快，轮内插件仍超时。未上线。

开发版[程序更新空间检查](docs/system/ONLINE_UPDATES.md#program-space)把 Docker 余量检查提前到下载前，核对同名标签和缓存层。已做[隔离合成镜像冷暖装载](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#program-space)。正式发行包和实际停服时长仍待验，未上线。

开发版[程序更新的中断恢复](docs/system/ONLINE_UPDATES.md#program-interruption)按任务身份补齐回执并核对两份版本指针。只恢复需要重建的角色。[隔离验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#program-interruption)覆盖真实 Linux 文件写入、PG17 与附件回读。容器角色切换仍使用替身，未上线。

开发版[离线与普通任务交替](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#mixed-template)减少了通用父进程重复启动，每次仍派生独立执行进程。[交接实测与未通过项](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#mixed-template)包含百人超时和 Linux 空闲预热。未上线。

开发版[预览与已领取任务的交接](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#parser-turns)在已有等待预算内保留数据库排位。[本地验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#parser-turns)覆盖取消、超时和事务保护。512 MiB 五人五轮通过，百人仍有插件分析超时。未上线。

开发版[网页更新与程序退回](docs/system/ONLINE_UPDATES.md#program-receipts)校验版本对、角色布局和预检后的有效期。下载校验失败和镜像装载失败后会尝试回收本次独占创建的传输包。[更新器局部验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#program-receipts)已完成。实际双域切换、重启恢复、峰值空间及生产授权另验。

开发版[普通预览排队](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#preview-turns)按批交接一个请求名额。[设备授权](docs/system/AUTHENTICATION_CONTRACT.md#device-polls)和[个人额度](docs/system/ADMINISTRATIVE_QUOTAS.md#policy-snapshot)每次从数据库核实，纯进度读取减少解析配置查询。[512 MiB 五人五轮](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#simultaneous-requests)完成全部核验。100 人、150 人和 256 MiB 五人混合操作仍未通过。未上线。

开发版[追加与清扫交接](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#compact-handoff)减少了冷启动依赖。清扫完成后先归还共用工作区，再重新选举和领取。[512 MiB 五人轮换对照](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#compact-handoff)整组峰值下降，耗时略增。256 MiB 追加与导出完成，插件和普通导入仍未通过。尚未上线。

开发版[后台任务冷启动](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#cold-executor)减少了 HTTP 依赖和独立 worker 的无效队列查询。[512 MiB 操作测试](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#operations-check)完成 72 个阶段。[256 MiB 混合导入](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#executor-research)仍受资源压力影响，未降低准入或放宽超时。尚未上线。

开发版[登录取消](docs/system/AUTHENTICATION_CONTRACT.md#leave-admission)可主动释放未使用的匿名排位。隔离环境 [512 MiB 轻量布局的 100、150 账号读写](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#hundred-users)已完成，排队仍慢。[256 MiB 五人轮换](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#mixed-pressure)复现了导入资源不足。持续混合操作尚待验收，未上线。

开发版[登录与会话](docs/system/AUTHENTICATION_CONTRACT.md#session-pressure)在低内存时先尝试释放闲置页再核验实际余量。并发续期和注销会核对旧会话状态。已完成[登录与清理回归](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#login-pressure)及 [256 MiB 五人短测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#stack-inputs)。持续高负载、远端和生产另验。

开发版[离线包清扫](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#server-expiry)覆盖下载结束后被替换的包和终态任务暂存。[跨 4 GiB 追加](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-browser-cost)保留两次[原件核验](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#asset-verification)，追加从 53.35 秒降到 35.56–37.43 秒，附件零传输、零重写。首次安装样本更慢，临时盘峰值仍接近 8 GiB。尚未上线。

开发版[离线下载换号保护](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#account-switch)已修复链接残留、跨对话覆盖和错账号提交。[v1/v2/v3 升级与断网重开](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-history)已用合成资料验证，未上线。

开发版[本机空间恢复](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#storage-recovery)可从离线下载失败处查看短缺量、清理所选附件和继续原任务。[切换、故障与浏览器验收](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-space)已在隔离环境通过，未上线。

开发版[离线更新](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#record-updates)可按记录更新并复用实际核验过的本机附件。完整下载仍为 v3，旧包与 Dexie v2 保持兼容。[小样本、历史版本和故障测试](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-changes)与[原替换基线](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-baseline)分列。整栈、大包和生产尚待核验。

开发版支持[带附件的 CanJSON 回导](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#attachment-bundle)，七种制品在发布前[复核附件授权](docs/system/DATA_ARCHIVE_CONTRACT.md#archive-access)。[同账户跨入口、重试与实际解压](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-roundtrip)已本地验收。生产未变更。

开发版[附件巡检和修复](docs/system/DATA_AND_STORAGE.md#attachment-audit)已核对当前版本归属和已拦截附件。隔离 PostgreSQL 的 [65,537 版本与 15,000 消息验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-audit)通过。长事务仍需持锁。未上线。

开发版[上传暂存和续传](docs/system/ADMINISTRATIVE_QUOTAS.md#staging-space)修复了小尾片误拒、短写确认和附件重试中断。[故障、浏览器和跨平台验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-disk)已完成，保留 256 MiB 混合运行时登录被拒的样本。未上线。

开发版[额度变更后继续原操作](docs/system/ADMINISTRATIVE_QUOTAS.md#recheck-limits)保留导入文件和导出选区，核对不重复提交。[离线修改](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#sync-rejection)按失败项隔离，保留真实冲突。见[07.07 隔离验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-recheck)。尚未上线。

开发版[功能与默认值](docs/system/ADMINISTRATIVE_QUOTAS.md#capacity-controls)在首屏设置容量和全站后台并发。旧对话上限须主动调整，切换和冲突保留账户特例及未提交的输入。[三种屏宽与真实保存验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-admin)已在隔离环境通过，未上线。

开发版[导出和下载](docs/system/ADMINISTRATIVE_QUOTAS.md#export-integrity)核对消息版本归属、每对话额度和领取文件时的访问权限。覆盖直接下载、后台批量、Context、个人和系统归档、单对话离线包。见[解压与回导实测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-export)。尚未上线。

开发版[合并、正文和批注同步](docs/system/ADMINISTRATIVE_QUOTAS.md#mutation-budget)对手动合并和整理执行实际账户限额，保护实时分享节选。批注同步按批读取旧回执，超额回滚，历史评论仍可读。新装默认值和旧策略区别见[边界实测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-edit)。尚未上线。

开发版[节选分享与目录排序](docs/system/ADMINISTRATIVE_QUOTAS.md#selection-budget)已修复选区之外的首问出现在摘要、超长选区报错和正文请求执行值不一致。[本地验收](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-share)含旧快照与 Nginx 模板。生产站点尚未切换。

开发版[清理范围和插件传输](docs/system/ADMINISTRATIVE_QUOTAS.md#scan-scope)支持跨页选择，按实际活动对话核对额度。配套插件已修复 ZIP32 写入溢出，[单附件跨 4 GiB 的 15,000 轮实包](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-transfer)通过独立解压和隔离库读回。尚未上线，整栈资源测试单列。

开发版[执行调度与进展恢复](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#worker-turns)已通过[隔离并发和故障验证](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#queue-stress)。重建可以在完整批次之间让出，追加仅扫描一次选区，仍需持锁到整笔事务结束。任务中心区分排队继续、资源不足和无进展停止。部分压力样本较慢，尚未上线。

开发版[局部编辑和统计发布](docs/system/BACKEND_AND_API.md#history-copy)在写回前核对并发修订。已通过[事务中断、重试与 15,000 轮补验](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#history-races)。追加复测曾出现一次未确定具体原因的资源错误，保留在配额专项。生产未变更。

开发版[合并与拆分](docs/system/BACKEND_AND_API.md#history-copy)保留所选消息的完整版本、批注与定位，大拆分可在后台执行。原生追加复用目标账户已有对象。[15,000 轮配对实测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#history-local)显示拆分和追加的 SQL 大幅减少，小对话合并有慢样本，长追加仍持锁。尚未上线。

开发版[消息版本和渲染块](docs/system/DATA_AND_STORAGE.md#version-projection)减少重复正文，重建保留已有块标识。[账户容量](docs/system/ADMINISTRATIVE_QUOTAS.md#effective-capacity)对历史附件重新关联也执行结算。已在隔离库验证旧程序读回，见[空间、写入和耗时对照](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#storage-write)。未调整生产库。

开发版[目录更新与搜索分页](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#rank-and-toc)已通过本地集成测试。中部编辑的目录内存和检索耗时中位数下降，部分全局和代码搜索仍有慢样本。见[配对实测](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#storage-local)。

本轮按[深度优化清单](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md)逐项验收。开发版[数据库身份分离](docs/deployment.md#database-roles)已通过[本地切换和退回演练](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#roles-local)，尚未切换生产。

开发版[搜索与目录对账](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#projection-review)支持按页预演和限定修复。已验证改名、合并重复标题、追加和目录刷新隔离。历史搜索行数差异仍待同截点调查，见[本地证据与代价](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#projection-local)。

开发版[备份重试与状态核对](docs/system/CORE_BACKUP.md#backup-retry)通过[隔离恢复与管理端测试](docs/execution/DEEP_OPTIMIZATION_2026-12-30.md#backup-local)。宿主程序、R2 和生产控制表未变更。

**2026-12-30 生产运行 Reader `v0.1.86/0074`，提交 `b10588dd7e1bdc52cc6655f1863b073ac553f7ba`。** 插件仍为 `reader-v0.3.30`。主域、别名和宿主更新器登记一致，检查更新成功。人工程序回退指向 `.85`，没有网页快切或回滚授权。见[双域与部署核验](docs/deployment.md#production-86)及[登记流程](docs/system/ONLINE_UPDATES.md#manual-registration)。

[导入最低新增容量检查](docs/system/ADMINISTRATIVE_QUOTAS.md#import-minimum)已上线。与 `.84` 同机对照，8.60 GB ZIP64 超额反馈在 512 MiB、1 GiB 档分别缩短 65.4%、47.5%。[三档测量和多人读写](docs/testing.md#core-4076ed7e)仍显示单核千人集中登录排队较久。

**生产差分备份已启用。** 宿主服务每日北京时间 03:00 执行，管理员可在「运行状态」手动触发。0074 基线及随后两次 `pgoutput` 增量均已独立恢复验证。2026-12-30 14:28 清理后，R2 只保留 14:15:55 的恢复点，占用 4.91 GB。后续旧清单须在最新恢复点通过演练后回收。见[恢复核对与容量边界](docs/system/CORE_BACKUP.md#r2-admission)和[逻辑复制切换](docs/deployment.md#production-86-wal)。

`.86` 已上线[离线副本选择与重试](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#copy-management)、按需加载路由、空闲进程释放和搜索去重写入。见[内存、窄屏和 Reader 复测](docs/testing.md#release-86)及[早期冷启动对照](docs/testing.md#idle-20261229)。

## 版本发布前的检查记录

下列记录描述各次检查当时的版本、结果及未完成项。当前线上状态以上方版本和部署核验为准。

**2026-12-29 开发分支。** [运行状态里的更新确认](docs/system/ONLINE_UPDATES.md#confirm-program-job)只接受可验证的程序计划，丢失回执后可重新核对。见[上次提交的整栈和多人实测](docs/testing.md#runtime-690edc91)。宿主登记与线上程序仍有差异，尚未切换生产。

**2026-12-29 开发分支。** 管理员[按账户调整限制与授权](docs/system/ADMINISTRATIVE_QUOTAS.md#account-picker)按页查找身份。受监督的个人和系统归档恢复合并进度写入，保留逐项取消检查。见[同机恢复、千人目录及上一版三档实测](docs/testing.md#archive-queue-20261229)。千人集中登录仍需排队。生产未变。

**2026-12-29 开发分支。** 独立 [TXT 和静态 HTML](docs/system/ADAPTIVE_IMPORT_CONTRACT.md#standalone-transcript) 支持预览、配对与修复。网页分片写入仅在文件收齐后读回校验，见[同机大文件对照和代理验证](docs/testing.md#standalone-transcript-20261229)。生产未变。

**2026-12-29 开发分支。** [附件校验和失败恢复](docs/system/ADAPTIVE_IMPORT_CONTRACT.md#attachment-recovery)区分包损坏、安全拦截与扫描服务故障，提交后丢失回执会核对原任务。[上一版的三档大包和多账号测量](docs/testing.md#capacity-dbdbd73e)显示千人集中登录仍有明显等待。尚未发布。

**2026-12-29 开发分支。** 对话和项目[批量导出的 ZIP 可整包导入](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#canjson-batch)，按导出编号预览，确认后写入所选项目。见[384 个对话的读回和耗时对照](docs/testing.md#batch-reimport-20261229)。生产未变。

**2026-12-29 开发分支。** 个人和系统 `.cr` 恢复时重新关联[当前版与历史版的阅读位置和批注](docs/system/READING_TOOLS_CONTRACT.md#restored-reader-locations)。[接续索引](docs/system/CONTEXT_PACKAGE_CONTRACT.md#restored-index-links)保留原文件，在线和离线均跳到副本。[上一次提交的完整 CI 与三档容量](docs/testing.md#capacity-76b8160f)和本轮回归分开记录。生产未变。

**2026-12-29 开发分支。** [Context 回传](docs/system/CONTEXT_PACKAGE_CONTRACT.md#return-target)核对包与目标对话，放弃草稿时同步保护切页和关闭。[Reader](docs/system/READING_TOOLS_CONTRACT.md#owner-turn-history)减少单版本消息和滚动时的请求。见[本地验证与同机对照方法](docs/testing.md#reader-return-20261229)。生产未变。

**2026-12-29 开发分支。** 离线资料库按[实际缓存页面和附件预览依赖](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#offline-shell-dependencies)准备启动资源。[换账号后的断网读回](docs/testing.md#shell-return-20261229)已在隔离浏览器验证。生产未变。

**2026-12-29 开发分支。** 个人与系统 [`.cr` 的对象限额](docs/system/ADMINISTRATIVE_QUOTAS.md#archive-object-limits)在导出和预检时采用相同范围。待处理导入的末页清空后自动回到有效页。[三档整栈与目录恢复](docs/testing.md#catalog-recovery-20261229)记录了本批修复之前的精确版本和单独的本地回归结果。生产未变。

**2026-12-28 开发分支。** 阅读器[按消息导出](docs/system/USER_FLOWS.md#exact-export-selection)使用请求正文传递选区，拒绝空范围。[批量上传](docs/system/ADAPTIVE_IMPORT_CONTRACT.md#web-import-parts)按偏移定位文件，接收完毕后统一核对原顺序。

**2026-12-28 开发分支。** [单对话离线包](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#package-scope)只估算目标范围，Context 和离线包会过滤归属不匹配的项目。[大包与集中访问实测](docs/testing.md#offline-scope-20261228)记录千人登录等待和 Windows 21 份下载的失败与复测。生产未变。

**2026-12-28 开发分支。** Next.js 同源 API 流式转发补丁已纳入锁文件，打印稿支持全文和消息范围。见[全新安装、长对话和多账号验证](docs/testing.md#transfer-print-20261228)。生产仍为 `.83`。

**2026-12-28 开发分支。** 空库首次配置管理员时默认[按账户容量管理、全站后台单槽](docs/system/ADMINISTRATIVE_QUOTAS.md#account-storage)，保留已配置实例的策略。容量模式的离线下载按实际包大小校验。`8bcb5feb` 的[三档大包、五人混合操作与前版千人轮换](docs/testing.md#compact-archive-20261228)均已完成。尚未部署本轮变更。

**2026-12-28 开发分支。** 系统归档映射到已有账户时，[阅读偏好与各类 Skill 分开确认](docs/system/USER_FLOWS.md)。[小内存整栈实测](docs/testing.md#compact-archive-20261228)中，256 MiB 追加复测完成 4 GiB、15,000 轮和 15,000 附件的全流程。512 MiB、1 GiB 和 256 MiB 的成功数据来自不同运行。三档 70 阶段和五人交错操作已通过，千人集中登录等待仍长。生产未变。

**2026-12-28 开发分支。** 项目导出与全站并发已对齐[账户有效额度](docs/system/ADMINISTRATIVE_QUOTAS.md)。低内存登录页支持[提交前等候与取消](docs/system/AUTHENTICATION_CONTRACT.md#waiting-before-password-submission)。[多人复测](docs/testing.md#login-admission-20261228)分别记录直接提交和先等候的负载，生产部署未变。

**2026-12-27 开发分支。** [小内存实测](docs/testing.md#compact-web-20261227)中，`eea17879` 单核 256 MiB 容器完成五人读写、取包、集中登录和页面回访，512 MiB 容器完成 70 个操作阶段及页面回访。两档均需显式启用。256 MiB 插件预览和百人集中登录仍有阻断。后续[任务轮转实验](docs/testing.md#worker-rotation-20261227)中旧扫描首次处理提前 9.75 秒。生产启动方式未改。

**2026-12-27 生产运行 Reader `v0.1.83/0074`。** 发布提交 `1eed814f767a0ae2d2511f7256eb8d6715bd9f92`。主域 `chat.king.2bd.net` 和别名 `foolkkk.cv` 的 Web、API 版本一致。仅替换三个应用容器，程序回退指向 `.82`。宿主更新器仍登记 `.51/0071`，暂勿使用网页更新或回滚。见[上线回执](docs/evidence/production-deploy-2026-12-27/reader-v0.1.83.json)和[数据恢复边界](docs/deployment.md)。

**附件批量下载**按首次勾选顺序生成 ZIP，同键重试复用原顺序。[15,000 件逐项读回与发布记录](docs/testing.md#batch-1eed814f)和[上一版的单核实验](docs/testing.md#core-e8dc4879)分开记录。`.82` 的 1 GiB 整栈跑通，512 MiB 提交等待超时，256 MiB 启动 OOM。`.83` 未重跑整栈矩阵。

**插件 `reader-v0.3.29` 已发布。** 恢复无本地收据时的单次查找。已核对桌面绑定包 70 个文件，未操作用户的浏览器配置。Chrome、Edge 分别使用隔离配置和本地测试域名验证。见[实装与数据复核](docs/evidence/production-deploy-2026-12-27/core-verification.json)。

**2026-12-27 后续候选。** [单核容量与核心操作](docs/testing.md#core-operations-20261227)分别验证 4 GiB 大包、70 阶段小样本、多人负载和 15,000 附件系统归档。`9d672221` 常规七作业通过。512 MiB 和 1 GiB 的候选完成了单用户流程及百人、千人混合操作。256 MiB 首登 503，集中登录和离线排队仍未达标。后续修正[直接导入的项目归属和追加刷新恢复](docs/system/ADAPTIVE_IMPORT_CONTRACT.md#native-conversation-append)，尚未上线。

**2026-12-27 核心流程复测。** 任务中心在清理原件后仍可打开对话，已消费的分析不再提示继续导入。监督器在导入和后台队列之间按账户轮转。[真实浏览器流程与 PostgreSQL 实测](docs/testing.md#task-recovery-20261227)记录调度顺序和计量边界。`.81` 已签名发布，生产指针另见部署回执。

**2026-12-26 核心数据复核。** `8d426310` 的常规资格 19/19 通过。后续追加改为分批写入和末尾增量索引，直接上传可在支持匿名文件发布的导入卷省去一次复制。[本机追加实测与远端容量边界](docs/testing.md#append-review-20261226)分别记录。整栈 256 MiB 启动仍有 OOM，不能据 worker 单独通过推断整栈可用。

**历史部署。** [`.82` 上线回执](docs/evidence/production-deploy-2026-12-27/reader-v0.1.82.json)和[`.80` 首次切换失败、实际回退到 `.79` 和再次上线的结果](docs/evidence/production-deploy-2026-12-26/reader-v0.1.80.json)均保留。

**历史运维边界。** 当时宿主网页更新器仍登记 `.51`，R2 仅有 `.79` 升级前的 0072 恢复点。2026-12-30 的[登记核准](docs/system/ONLINE_UPDATES.md#manual-registration)与[备份切换](docs/system/CORE_BACKUP.md#r2-admission)已更新这两项状态。

**代码与部署分开核对。** 当前代码的单一迁移头为 `20261219_0074`。从 0072 升级需要[单独维护](docs/deployment.md#storage-0074)。[个人与系统 `.cr`](docs/system/DATA_ARCHIVE_CONTRACT.md#current-cr) 用于迁移，[核心数据差分备份](docs/system/CORE_BACKUP.md) 由宿主独立调度，默认关闭。网页仅切换已证明兼容的程序版本，回滚保留最新数据。

[单核资源实测与验收范围](docs/testing.md#capacity-0180)区分已部署程序和后续工作区改动。从 `.73/0072` 升到 `.79/0074` 的数据切换、旧恢复点及登记问题分别见 [`.73` 历史回执](docs/evidence/production-deploy-2026-12-17/reader-v0.1.73.json)和 [`.79` 迁移回执](docs/evidence/production-deploy-2026-12-26/reader-v0.1.79.json)。

## 历史检查点

**2026-12-19 `v0.1.78` 已发布**，精确提交 `b76716753d1e95ec7d445bc63418f98207bb46d6`，schema `20261219_0074`。资格 run `50495170308/1` 为 19/19 成功，签名发布 run `50495144643/1` 为 12/12 成功；发布资产已逐项下载、校验签名和镜像清单。该版本的程序转换证明标记为 `unproven_changes`，因此不能走网页仅换程序快路径，必须按 0072→0074 独立维护流程部署。

以下按各自记录日期保留，包括已被后续版本取代的更新器条件及当时待验收的项目。当前部署以页首的生产回执为准。

此前 `.69`–`.72` 失败记录仍保留。`.72` 的 `rehearse` job `153994375156` 因负向夹具漏传必需 `preparation` 而正确返回 HTTP 409。`.73` 修复后精确资格、隔离演练、程序验收、8 个配置验收和签名发布通过。发布 run `49967407435`、资格子 run `49967427771`。当时发布的插件为 `reader-v0.3.26`。

不可变标签 `.69`、`.70`、`.71`、`.72` 均未产生 Release。`.69`–`.71` 的精确资格子 run `49928538626`、`49938742972`、`49945169480` 分别通过，但对应发布门禁未通过；`.71` 的 `program-acceptance` 证实恢复数据可在 prepare 后被替换而 apply 仍切换的真实安全缺陷。后续 `.73` 已在 program apply 预检和停服切换前重新验证 root-only seal、备份身份及计划绑定的 `recovery_at`，sidebar 拖拽也加入有界重试；完整 `.73` 结果见上。

**2026-12-16 导入/导出容量候选本地复核，精确 CI 待推送：** 合成 ZIP64 导入覆盖 4 GiB+17-byte 附件、15,000 个附件/轮和 30,000 条消息（1/1，418.57 秒）；独立 Context 导出 4,308,134,792 bytes，15,000 个唯一附件哈希/30,000 条消息及磁盘目录恢复检查通过（192.82 秒）。API 收集为 8,005 项：原 7,940 个 node ID 和顺序保留，新增 65 项，原 3 个允许跳过未变；Python/Node 排程测试 30/30、65/65。API 专项 210 passed、5 条件跳过；Web lint/typecheck/build、导入 Playwright 2/2、Go updater 和 Python updater 专项通过；migration 单一 head 为 `20261215_0072`。全量 API 本地未认证：旧运行 59% 有未归因 F/E 并中断；新 `-x -vv` 到 8% 无失败后因本机耗时中断。所有本机容量结果均为合成测试，不代表 CI 或生产验收；详细边界见[测试记录](docs/testing.md#import-export-capacity-2026-12-16)。

**2026-12-15 账户存储候选，尚未发布。** 数据库新增 `20261215_0072`，升级需[单独维护](docs/deployment.md#storage-0072)。升级后沿用原额度，管理员在「功能与默认值」确认切换才启用[账户存储](docs/system/ADMINISTRATIVE_QUOTAS.md#account-storage)。普通上传、插件、追加与导出共用策略。插件可生成单卷 ZIP64，归档目录按页读取，旧 JSON 目录仍可编辑和恢复。

**2026-12-18 导入资源与追加候选（本地未发布）：** 普通 Web 导入经 Adaptive Import 会话将上传分块暂存到磁盘；单文件 JSON/Exporter、Context CanJSON v2 以磁盘索引及消息级 spool 处理，独立 Markdown 和同类多文件批次按有界单元顺序分析。附件正文顺序校验/复制，不整批驻留内存；旧单对话 `.cr` 导入已按新归档合同移除，个人/系统 `.cr` 使用专用预检与恢复路径，`.crpkg`/Dexie 兼容不变。关闭 `IMPORT_BOUNDED_ZIP_ENABLED` 时，同步来源替换现也按 64 KiB 分块写入受控磁盘，再保持原同步分析/提交语义，不先构建整文件 `bytes`。最近专项发现并修正过期 v2 草稿清理不完整：除索引、spool 和长正文 sidecar 外，也清除崩溃遗留的 CanJSON/heading SQLite、校验与进度收据、草稿/目录原子写临时文件等；原件继续按失败重试或 24 小时规则保留。已有对话追加改为服务端原生分页读取消息和附件索引，不生成完整 Context 导出、不复制附件正文；提交前复核源/目标状态，并复用安全的同账户资产。管理员默认配额、扫描和恢复语义不变。配对 JSON+Markdown 与旧同步预览的 Exporter 组合使用磁盘路径和消息对齐；有序时间戳身份路径（含重复时间戳）已验证15,000轮/30,000条消息，不再为重复时间戳构建每消息候选矩阵，也不受歧义回退的候选数阈值影响。任意自定义格式或旧版 draft 不因此宣称全部流式化。普通 Web 新建/固定目标追加超过 4 MiB 自动分片，同一请求可从确认位置重试；4 MiB 不是业务上限。上传、ZIP 内单项、附件和展开量分开提示，归档与长对话四个可选额度支持 0；不改已有正值。资源暂缺时任务释放worker槽并按15/30/60秒（之后60秒）持久重试，不因等待累计时长自动失败；来源与已完成处理保留。详见[管理员额度](docs/system/ADMINISTRATIVE_QUOTAS.md#import-limits)。浏览器 Offline Library 存 Dexie/Cache Storage；API 的 `offline_storage_dir` 则保留可再生成的 `.crpkg` 下载制品，成功发布 180 秒后停止新下载，活跃传输受保护，worker 分批回收（含旧包），详见[保留合同](docs/system/RETENTION_CONTRACT.md)。原生追加沿用现有入口。详见[导入资源合同](docs/system/ADAPTIVE_IMPORT_CONTRACT.md#native-conversation-append)和[ZIP/Context 边界](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md)。

**2026-12-14 本地候选：插件同仓库发布、下载前检查。** Reader 继续使用 `v*`，插件使用 `reader-v*`。安装区只读本机可用版本，点击后校验并原子替换中性包，失败回退。无新端点或迁移。见[分发合同](docs/system/EXTENSION_DISTRIBUTION.md)。

**2026-12-13 插件附件配额修复**　设备上传的 `reader-chat-v1` 包中，已验证的附件按当前账户「单个附件」额度处理。正文、索引、清单和普通 ZIP 保留归档单对象限制。详见[管理员额度合同](docs/system/ADMINISTRATIVE_QUOTAS.md#plugin-assets)。沿用原设置和接口，无数据库迁移。

**2026-12-13 运行状态更新修复（源码候选）**。设置面板原位显示进度、重连和失败原因，移除独立 HTML，保留受票据保护的只读 JSON。宿主探针使用明确的应用标识，区分入口检查和磁盘预算失败。工具包须随应用升级，详见[网页升级与恢复](docs/system/ONLINE_UPDATES.md)和[部署顺序](docs/deployment.md)。此条描述源码，不证明发布或部署。

**2026-12-12 本地候选（未发布）**　[插件节选导入](docs/system/BROWSER_EXTENSION.md#excerpt-destination)在原 Reader 目标页增加「新建对话」。选择项目即可用勾选的消息新建，默认仍追加到已有对话。沿用原来的上传、复核、确认和后台任务，无新增端点或数据库迁移。

**2026-12-12 本地候选（未发布）：** 在 `v0.1.48` 基线上重整了[离线副本、选择下载及空间管理](docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#copy-management)。沿用原队列、Dexie v2 和离线包 v1/v2/v3，不更改服务端合同。下面的发布状态是对应日期的记录，不代表本候选已上线。

**2026-12-11：两项阅读故障已修复；最终精确分支CI和发布待启动。** Mermaid失败态旧间距覆盖使舒适密度增高4.5px；移除后，三宽度×三密度9组均为0px位移。另一真实竞态是深链接轮次先于详情返回，分页监听因阅读面板尚未挂载而遗漏；补齐挂载依赖，延迟详情的桌面/手机旧版均失败、修复后均通过。隔离Postgres + 原图像/Reader门禁以原断言完整重跑 **63/63、0跳过**；Web build、typecheck、lint均通过。新增双模式独立轨迹并纳入CI汇总。Linux原生容量诊断 `48703391990` 对 `f38728f1e7bb82d7abebb540ace27276536ad85c` 候选9/9通过，但未复现或解释旧192ms超限，不能替代发布门禁。详见[修复与验证边界](docs/testing.md#reader-stability-repairs-2026-12-11)。手机查找曾有一次返回失败、CI专用图像环境早期误配、首次完整竞态测试的证据重名均保留；不因最终完整回归通过而删除。

**标签规则复核（2026-12-11）：** `release-tag-create` 明确配置 DeployKey 与仓库角色2/4/5的创建授权；`release-tag-immutable` 单独禁止更新、删除、强推且无例外。因此此前服务器报告的创建规则 bypass 不等于所有新标签创建均被禁止。新版本只能由获配置授权的身份创建新标签，不改变规则，也不重打失败标签。原始规则与发布失败回执均保留，见同一修复记录。

**18:36（北京时间）生产只读复核：** `king` 仍为 `v0.1.36 / 375b6e5528679a30778321e3b3d8fad28690f653`、schema0071；Candidate仍为v0.1.41，无Prepared/维护/网关pending，state摘要未变。协调器与进度服务active；由宿主正常HTTPS逐项读取，两域健康均200、无凭证进度均404。本次四项通过，不改写此前网关审计的失败，也不代表已完成正式接纳。备份盘可用14,525,488 KiB，尚非精确制品空间准入。未改生产、DNS或回滚集，见同一脱敏证据。

**2026-12-11 08:39（北京时间）：`v0.1.44` 精确发布资格三次均失败，未签名发布、未部署。** 远端不可变注释标签指向 `a4b532357c26848427e7eabd494dfba20b0557ee`；资格工作流 `48661561842` 第三次尝试中的精确构建 run `48677086467` 最终失败（16 成功、1 失败、2 跳过）。API、Web、Settings 其余门禁已通过；唯一失败为 Reader 容量性能候选 8/9：`math-1000` 冷启动 run 0 的最长任务192ms（上限150ms）、长任务合计371ms（上限250ms）。诊断重放也为8/9（`plain-1000` 合计296ms），不能代替主门禁；未发现足以归因的根因，不应称作单纯 flaky。程序/配置验收、演练、签名发布均跳过，GitHub Release 不存在。分支 run `48652554031/1` 的 `36fa1ca9` 19/19成功属于较早 SHA，不认证 v0.1.44。此前 SSH 推送此标签时服务器明确报告绕过 `v*` 标签创建限制；标签已存在，严禁再覆盖/重打或继续绕过规则。最近已有的生产只读快照为06:39:29 +08，仍报 v0.1.36；本轮未 SSH、未写生产、未查/改 DNS、未触碰唯一 E 盘恢复集。详见[三轮精确门禁及保留失败证据](docs/evidence/domain-plugin-2026-12-09/ci-release-2026-12-11.json)和[性能门禁说明](docs/testing.md#v0144-reader-capacity-release-2026-12-11)。

**2026-12-11 05:38（北京时间）：`v0.1.43` 精确发布门禁失败，未发布、未部署。** 标签 `v0.1.43` 指向 `2deed79723845da499aafd2b8a88a2075fbb1c1a`；资格 run `48644559454/1` 最终 15 成功、1 失败、3 跳过。唯一失败为 Web shard 3 的 Reader 批注 Escape 焦点恢复测试：点击正文锚点后，测试未等待异步的批注行焦点交接便按下 Escape，60 秒后 source block 仍未获焦点；同一 job 后续缺失 `extension-consent.json` 的证据保存步骤也失败，分别保留，不把后者归因为已证实的单一原因。发布 run `48644516576/1` 最终失败，配置/程序验收及签名发布均跳过；远端没有 `v0.1.43` Release。本次没有触达生产。

已在精确分支提交并 SSH 推送 `36fa1ca90ea7a17258d23374361671391dbdd2d5`：测试现在先断言 annotation row 实际获得焦点，再发送 Escape，未移除原有“Escape 恢复 source block 焦点”断言。ESLint 与单测 discovery 均 exit 0；在该检查点，完整精确资格 run `48652554031/1` 仍在运行；此后该 run 于 `2026-12-10T22:18:41Z` 以19/19通过，但只认证 `36fa1ca9` 分支 SHA，不认证后续 `v0.1.44` 标签。除 CI 外，生产最近一次网关审计仍拒绝组合健康探针（具体子探针未记录）；需按门禁复核后再考虑部署。详见[精确失败、trace与后续运行证据](docs/evidence/domain-plugin-2026-12-09/ci-release-2026-12-11.json)及[测试记录](docs/testing.md#reader-escape-focus-handoff-and-v0143-release-2026-12-11)。

**2026-12-11 04:45（北京时间）：认证演练断言修正的精确分支 CI 已通过。** 提交 `e8762ace69c57678e5649b348e31be497140a5f4`（父提交 `ab6d4e6c0719a0cf7ead3ee6ac6bd6df857795d7`）在 `48634873132/1` 对应精确 SHA，19/19 job 成功、0失败。修正是让 15 分钟仍有效的根管理员会话成功取更新票据，同时保留普通用户拒绝。此前 `v0.1.42` 的发布演练失败记录仍保留；该标签不重跑/覆盖，未产生签名 Release，生产无本轮写入。新的 release tag、标签资格、签名发布及生产门禁仍待执行。[失败及后续 CI 回执](docs/evidence/domain-plugin-2026-12-09/ci-release-2026-12-11.json)。

**2026-12-11 03:53（北京时间）本地复验补充：** 更正后的隔离负向夹具及 updater 相关单测工作树 AST/Ruff 通过；`test_update*.py` 最终 **39/39** 通过，未跳过或放宽断言。首轮 Windows 本地命令因 Git `gzip.exe` 不在 `PATH` 而失败（38通过、1环境错误）；一次临时 shim 试跑因把 `subprocess.Popen` 替成普通函数而引发 4 个导入错误，两次原日志均保留。最终用任务临时 harness 仅将该子进程的 `gzip` 命令映射到已安装绝对路径，未改进程/全局 `PATH`、项目代码或断言。补丁 SHA-256 `a94eabd7dc5f4e651a15a687a204f2d30afacece4af242f67888a6fa023fd3f8`，基于提交 `ab6d4e6c0719a0cf7ead3ee6ac6bd6df857795d7` 的未提交工作树；尚不是精确远端 CI。

**2026-12-11 03:44（北京时间）：`v0.1.42` 发布门禁失败，未签名发布、未部署。** 标签指向 `ab6d4e6c0719a0cf7ead3ee6ac6bd6df857795d7`；资格工作流 `48618452618/1` 为 19/19 成功。发布工作流 `48618402749/1` 的隔离演练 `149442219917` 在负向认证检查失败：测试先把隔离库中的有效根管理员会话时间改为 15 分钟前，再错误地期待 `/ticket` 返回 403；实际返回 200，符合已批准的“有效根管理员会话不因超过 10 分钟而被拒”规则。程序验收与 7 个配置场景通过，`publish` 跳过；`v0.1.42` 标签保留，不重跑或覆盖。已在当前工作树把此检查改为要求 200 且响应 `ready:true`，普通用户 404 断言保持；修正提交及精确 CI 尚未完成。完整失败原因及哈希回执见[发布门禁记录](docs/evidence/domain-plugin-2026-12-09/ci-release-2026-12-11.json)。本次没有对生产执行写操作；生产仍以最近一次只读复核为准。

**2026-12-11 01:25（北京时间）：在线更新认证与候选恢复改动的精确 CI 已通过；没有签名发布或生产部署。** 代码提交 `a98f3dbd2caabeb23f81d66d9177b4e5956fa213`，随后按仓库既有 source-bound coverage extension 登记更新器 API 回归测试（18项、原 shard 3、原3项 skip不变），CI 覆盖元数据提交 `e5ed8301bd5093d53183a7fe8e218306c90ee57a`。精确 run `48595952278/1` 对应后者 SHA，四个 API shard 与三个 Web shard 全部成功；API 合计7882通过、3项原有跳过、0失败，`test_admin_updates.py` 的18项全部通过。首轮 `48585953780/1` 的 source-hash 拒绝和一项未归因 Reader 焦点失败均保留；后续 run 的 Reader/Web 全部成功，没有把首轮失败改写成成功。门禁修复未移动分片、未改冻结7010项基线、未增加跳过或降低断言。详见[精确CI与失败保留回执](docs/evidence/domain-plugin-2026-12-09/ci-admin-update-2026-12-11.json)及[测试记录](docs/testing.md#admin-update-exact-ci-2026-12-11)。生产仍为 `v0.1.36`；签名发布、生产状态变更、DNS与E盘唯一回滚集均未触碰。

**2026-12-10 本地 updater 候选：新增仅供真实签名新版 Candidate 的 root-only 迁移归档命令；本地回归已通过，未发布或部署。** 独立 `archive-approved-candidate` 绑定原始 state 摘要、现役/候选签名清单、可选签名 transition sidecar、候选 Asset ID 和短期 root 批准；只精确替换 Candidate 字段，并在双锁下保存 before/intent/done。旧 `archive-current-candidate` 仍只接受与现役完全相同的检查缓存。Go 1.26.3 `gofmt`、`go test ./...`、`go vet ./...`、Linux/amd64 updater 构建通过；更新器发布 Python 门禁39项通过。首次新增测试有失败，修正错误的测试夹具/预期后重跑通过，失败记录保留。验收合同和差异边界见[在线更新流程](docs/system/ONLINE_UPDATES.md#registered-ingress)与[本地候选回执](docs/evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#candidate-migration-local-2026-12-10)。生产仍为 `v0.1.36`；新 updater 未签名发布/部署，生产state、域名解析及 E 盘唯一回滚集均未触碰。此前生产 `gateway-audit` 的组合健康探针拒绝仍独立未解决。

**2026-12-10 23:36（北京时间）同一源码本地复验：** 基线 `9182f32ce036ce16a4d4849101d6638e7b0b448d` 未变；更新 API 三模块46项、Web lint/typecheck、更新器Python39项、Go updater tests/vet及Linux/amd64静态构建、合成浏览器5场景均通过，`git diff --check` exit 0。七个代码文件补丁 SHA-256 `cdd2f94607e6b817822310813bda5bb426df7a7a2901c11994d271f6703b6a25`。旧全量API失败标记仍未分类；完整API、精确远端CI、Linux实际测试、签名发布和生产更新均未完成。原始日志和脱敏复验证据见[认证复验回执](docs/evidence/domain-plugin-2026-12-09/update-auth-no-reauth-2026-12-10.json)。

**2026-12-10 21:10（北京时间）：移除在线更新的10分钟重新认证门槛；仅本地候选，尚未发布或部署。** 发布工作树基线仍是已签名的 `v0.1.41 / 9182f32ce036ce16a4d4849101d6638e7b0b448d`；API 现在只要求有效根管理员与同源请求，不再检查 `session.created_at` 是否在600秒内。保留审计、短期更新票据、用户确认、签名、updater状态守卫和回滚保护。更新面板把取票与操作放在同一恢复处理内；若旧服务器仍返回 `FRESH_LOGIN_REQUIRED`，明确告知此请求未启动更新、要部署修复版本且不用重复登录。

验证：最终 `test_admin_updates.py` **18 passed**（20:42:39–20:43:23 +08:00）；三组更新 API、apply 确认及同源/别名测试合计 **46 passed**（20:41:02–20:42:01 +08:00）。11分钟前创建的根管理员会话成功取票并调用 prepare/apply/rollback；普通用户和无效来源仍被拒。Web `typecheck` 与 `lint` 均exit 0；限定忽略基线测试夹具的 Ruff F811 后，其余检查exit 0。实装版本更新 React 面板的合成 Chrome/Playwright 回归5项通过：375px 上完整 prepare、显式确认、apply 和进度跳转；375/1440px 上ticket与prepare拒绝路径均停止后续动作并给出正确旧API提示，无控制台错误/横向溢出。该测试mock API，不是生产E2E。**当时**未发现 Go 工具，updater Go 测试未运行；没有真实下载/镜像预装/生产切换验收。整套API未完成：pnpm转发参数的首条命令未收集测试；第一次同源测试的4项仅因错误期待路由层错误文案而失败，修正后专项全过；此前完整套件在约1%处观察到一个无详细报告的失败标记，随后中断，仍未分类。21:04:27–21:10:50 +08:00以 `-x -vv` 对7,880项再跑一次，完成整个 `test_admin_updates.py` 且未观察到失败，进到约2%后为限制本机运行时而主动中断；这不是全量通过，也没有解释此前失败。**22:49北京时间补充：** 从GoLand的本机SDK配置找到此前漏查的 Go 1.26.3；updater `go test -count=1 ./...`、`go vet ./...`、Linux/amd64交叉编译与39项更新器Python门禁通过，首轮测试/工具缺失失败均保留。Linux运行时、精确远端CI和生产发布仍未验收。详见[修复与候选证据](docs/evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#candidate-migration-local-2026-12-10)。

19:28:31北京时间只读updater状态exit 0：生产仍为 `v0.1.36 / 375b6e5528679a30778321e3b3d8fad28690f653`，协调器与进度服务active、无维护/Prepared、网关未接纳/未pending；state摘要与16:31字段核对相同。该检查没有读应用HTTP健康、没有查询DNS，也没有写生产。20:35北京时间只读内置浏览器实见的“运行状态→版本更新”仍显示网页/API revision `375b6e552867`、API `0.12.0`、当前 `v0.1.36`、可用 `v0.1.41`，并显示旧文案“请重新登录根管理员账户，再确认此操作”；可见“检查更新/查看最近更新进度”按钮。只观察未点击，未发起更新请求；此观察不单独确认该错误具体出现在取票还是prepare阶段。新代码仍是未提交本地改动，不含在已签名v0.1.41中；尚无此源码对应CI或新签名Release。现役API因此仍保留旧认证门槛，不能宣称生产已修好；不通过伪造登录、直接改容器或绕过updater签名来启动。双域配置迁移的Candidate/网关审计条件仍是独立未解决项。E盘唯一已验证回滚集未动。

**2026-12-10 16:31（北京时间）补充：state差异已定位到新版检查缓存。** 只读对照已封存原态及其完成回执，除Candidate外全部顶层字段相同；当前Candidate为精确 `v0.1.41 / 9182f32ce036ce16a4d4849101d6638e7b0b448d`，不是现役缓存。读取期间state摘要稳定为 `909e56942f70b78df7b8a87ddc28263e9d3f9538f3019b3e0af1b90c06220a6f`。尚未确定写入者/请求；不再把差异笼统描述为未知漂移。配置网关接纳要求无Candidate，现有归档命令又只接受与现役完全相同的缓存，因此不能套用旧归档或普通网页prepare推进双域迁移。生产及原作业未变，认证恢复与迁移接续仍待修复；详见[16:31补充证据](docs/evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#update-candidate-recheck-2026-12-10)。

**2026-12-10 15:55（北京时间）：生产仍为 v0.1.36；网页更新被近期认证门禁拒绝，未开始本次准备。** 对照现役精确源码，`/ticket` 和 `/prepare` 均要求根管理员会话创建时间距今不超过600秒；截图无法区分哪一请求拒绝，但两处均在宿主操作之前检查。15:55:51北京时间（07:55:51 UTC）只读状态 exit 0：协调器/进度均 active、无维护、无 Prepared，末次作业仍为旧部署，双域仍未接纳。state SHA 已从15:02的 `73168e…11f1c1` 变为15:19及15:55的 `909e56…220a6f`，原因尚未核对；不得直接改写旧操作脚本守卫或重放归档。v0.1.41与现役更新面板字节相同，认证恢复交互尚未修复。本轮未执行准备/切换、未查询或修改DNS、未动唯一回滚集。详见[诊断与续接边界](docs/evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#update-auth-recovery-2026-12-10)。

**2026-12-10 13:41（北京时间）：v0.1.41 仍未部署；正常网关审计再次拒绝。** 按原签名更新器流程运行 `audit-configuration`，exit 1，安全拒绝位置 `host.py:897`；未查询或改动 DNS，也未绕过检查。暂停步骤 exit 0 后，恢复协调器 exit 0；05:41:16 UTC（13:41:16北京时间）独立只读状态确认协调器/进度均 active、无维护、state SHA-256 仍为 `73168e0572fd620c139c0199ef48a401e82281d0faee688283fc7c696e11f1c1`，生产仍为 `v0.1.36 / 375b6e5528679a30778321e3b3d8fad28690f653`。双域未接纳、未授权、未准备、未切换；E盘唯一已验证回滚集保留。详见[本次审计、恢复和状态回执](docs/evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#gateway-recheck-2026-12-10)（旧回执 `gateway-continuation-2026-12-10.json` 未随当前仓库保留）。

**2026-12-10 13:22（北京时间）：发布与离机恢复保全检查点；v0.1.41 已签名发布，生产仍是 v0.1.36 / 0071。**
精确提交 `9182f32ce036ce16a4d4849101d6638e7b0b448d` 的分支、标签资格各19/19，发布11/11；不是本次实时查询。
唯一 v0.1.35 恢复集已重新加密保全至 E 盘长期目录，实际恢复97表、160外键、8,451文件后，
才移除服务器重复副本，释放5.48 GiB；配套镜像仍保留。签名包空间预估余量约4.87 GiB，
用户已确认域名对为`chat.king.2bd.net`和`foolkkk.cv`。父区/权威及外部递归`1.1.1.1`、`8.8.8.8`均确认别名指向源站；
服务器NetworkManager DNS `100.100.2.136/.138`对别名仍返回互相矛盾的旧NS/A，HTTPS在源站200与旧Cloudflare地址403/1010间切换；API/Web/worker容器同样转发到这两个上游。
这不是已证实的Cloudflare控制台防护问题。签名工具安装、精确缓存归档完成；截至13:13协调器/进度在线、无维护，**双域未接纳、未准备、未切换**。
13:22检查点当时提出先处理生产机递归DNS；本次按用户要求未做额外DNS查询，也未固定hosts或更改解析器。13：41正常正式审计仍拒绝，最新状态以本条首段和续接回执为准。只改更新器进程会绕过应用容器同一解析路径，不能作为门禁绕行。
[DNS差异、原审计失败与续接守卫](docs/evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#dns-resolution-blocker)
[发布、异机恢复和独立保全回执](docs/evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md)
· [恢复位置与依赖](docs/deployment.md#king-one-rollback)。此前失败与历史检查点仍保留。

**2026-12-09（北京时间）：生产仍是 Reader v0.1.36 / 0071。** 标签 `v0.1.40` 的 19 项资格全部通过，但发布演练有两项独立问题，签名发布被跳过；没有升级、归档现役检查缓存或清理备份。见[失败、隔离复现与候选修正](docs/evidence/domain-plugin-2026-12-09/README.md#v040-gates)和[双域运维边界](docs/system/ONLINE_UPDATES.md#registered-ingress)。[桌面扩展 0.3.24](docs/evidence/domain-plugin-2026-12-09/README.md#desktop-delivery) 已原位更新，70 个文件及实例 ZIP 已读回，0.3.23 回滚保留；浏览器重载及账号操作未代验。

**2026-12-09 自部署分发候选，尚未部署：** 保留主地址并显式登记登录别名；插件从本站制作本站安装包，GitHub 不参与授权或业务请求。见[设计、配置与验收边界](docs/system/EXTENSION_DISTRIBUTION.md)及[本地回归、真实公开插件发布与失败保留](docs/evidence/domain-plugin-2026-12-09/README.md)。解压版仍需手动重新加载。 已补上[已登记双域的 root 迁移与失败恢复](docs/system/ONLINE_UPDATES.md#registered-ingress)；精确新提交的 CI、签名工具包演练和生产准入须另验，原生产不因候选代码改变。

**2026-12-09 发布候选：批注统一工作区、插件独立附件行动。** 已完成改前审查、六组真实浏览器合成回归及107项批注测试；不新增框架、迁移或权限。分支 CI `48214362200/1` 成功；`v0.1.38` qualification 成功，但签名发布演练因基准重复登录触发真实限流而失败，未发布、未部署。已定位并修复候选：只对明确登录429按服务端冷却时间重试一次，业务更新不重放；须为新 SHA 重新完成分支 CI、标签资格、发布演练及容量准入。
[改动、失败保留、截图及边界](docs/evidence/annotation-reading-2026-12-09/README.md)。

**2026-12-08 已交付：Reader v0.1.36 / `375b6e552867` / 0071；桌面插件 0.3.21 / `630d6d195f17`。**
Reader 分支/标签资格各19/19、签名发布4/4成功；生产Web/API/worker及数据库精确版本、
公网健康和原业务卷/配置/无关服务已独立核对。插件CI `48076574632/1`成功，实例ZIP与
其独立参考摘要一致；原桌面目录和ZIP的69文件读回相同，保留0.3.20回滚副本。
切换保留框架/未变化资料行，首次进入导入不再先闪现旧来源步骤；仍在后台核对最新资料。
升级前v0.1.35已在E盘加密保存，并用原PostgreSQL实际恢复97张表、
160个外键和四卷8,451个文件后，服务器只留这一套配套回滚集。
**Chrome重新加载及真实ChatGPT账号操作仍由用户验收。** 下面“候选/未部署”均为早先检查点。
[双端交付、精确CI、安装包SHA-256与恢复回执](docs/evidence/plugin-popup-projects-2026-12-08/production.json)。

**2026-12-08 双端发布候选。** 插件0.3.20统一资料库浮窗、紧凑保存位置及原位项目管理；Reader新增可撤销设备级项目权限（0071，旧设备默认拒绝），并包含上一候选空表、归档恢复、显式离线下载。尚未据此宣称生产已更新。[审查及验证](docs/evidence/plugin-popup-projects-2026-12-08/README.md)。

**2026-12-08 本地候选，未部署。** 在独立工作树恢复表格工具的空表插入；单对话 `.cr`
增加流式摘要及成员清单校验，修复阅读位置的用户隔离和恢复锚点。离线内容更新改为明确
发起、默认不下载附件原件，批量下载先核对数量和范围。隔离 PostgreSQL 已实际导出恢复，
不涉及用户原件。完整 PWA 集成验收仍有缺口，不能据本机专项结果发布。
[根因、恢复回执、浏览器截图及未验证项](docs/evidence/table-archive-offline-2026-12-08/README.md)。

**当前生产：Reader v0.1.35 / `c13e48be9f5c` / `20261207_0070`，桌面插件 0.3.19。**
2026-12-07 11:36（北京时间）独立核对 `king` Web、API、worker、数据库与受控上传网关；
精确分支 CI `47711051941/1`、标签资格 `47715738249/1` 各 19/19，签名发布
`47715717795/1` 4/4。管理员及账户共用 59 项扩展额度，另有普通单文件与合并额度；
单条编辑使用局部索引，安全的 Context 导出与索引可双槽，可选完整性分包。
[额度](docs/system/ADMINISTRATIVE_QUOTAS.md) · [索引与分包](docs/system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)。

现役以外只留 **v0.1.33 一套升级前数据及配套镜像**：E 盘加密隔离实际恢复 97 张表、
160 个外键、7,780 个文件后才退役 v0.1.32。未取消或重放用户任务。桌面原目录及 ZIP
0.3.19 / `47f1ae05bdd3` 的 68 文件读回一致，插件 CI `47640858372/1` 成功。
**浏览器重新加载、真实 ChatGPT、多 GiB 上传及生产双任务效果仍由用户验收。**
13 条网关鉴权探测仅声明 2 GiB 长度并发送零正文，不是实际 2 GiB 上传。
[交付与恢复回执](docs/evidence/admin-quotas-2026-12-06/production.json) ·
[保留的失败及验收边界](docs/evidence/admin-quotas-2026-12-06/README.md#生产与桌面交付2026-12-07)。

**历史交付：Reader v0.1.33、桌面插件 0.3.17（2026-12-06）。** 北京时间 12:30
独立核对 `king` Web/API/worker 均为 `ee3bbf6da806`，schema `20261130_0067`，
对外健康、worker 心跳及只读增量能力合同通过。完整 CI `47596879583/1` 19/19、
标签资格 `47600675204/1` 19/19、签名发布 `47600661078/1` 4/4。
来源增量保留 Reader 本地编辑、删除和附件；平板多页登录不再等待另一页离线队列，
名称输入及触摸链接不被行拖拽接管。未修改设备额度、账号隔离和真正来源冲突的校验。
[合同](docs/system/BROWSER_EXTENSION.md#preserve-local-append) ·
[根因、回归及实机边界](docs/evidence/tablet-input-2026-12-06/README.md)。

升级前数据库与四卷在 E 盘加密隔离环境实际恢复，97 张表、160 个有效外键及
7,168 个文件读回后，服务器只留 **v0.1.32 一套配套镜像和数据**。插件
`099491e7737b` / CI `47597233165/1` 已按原桌面目录替换，68 文件与 ZIP 及回滚
副本一致。实例包在本机生成，并与精确 CI 的中性包逐字节规范化对照；扩展 ID、权限
及浏览器存储不变。**仍需用户重新加载 Chrome 扩展并刷新 ChatGPT；真实平板及账号
验收未代做。** [签名、生产、恢复及桌面回执](docs/evidence/tablet-input-2026-12-06/production.json)。

**2026-12-05 历史交付：Reader v0.1.32、桌面插件 0.3.16。** 北京时间 20:11 独立复核
`king` Web/API/worker 均为 `58eeec8a8df9`，数据库仍为 `20261130_0067`，对外健康和
worker 心跳通过。标签资格 `47510666453/1` 19/19、签名发布 `47510646221/1` 4/4。
升级前 PostgreSQL 和四卷在 E 盘加密隔离恢复，97 张表、160 个有效外键、6,789 个文件
读回；服务器只留 v0.1.31 一套配套镜像和数据。插件 `c01b80c1fef7` 的精确 CI
`47501541027/1` 通过，原桌面目录及 ZIP 已更新，68 个文件与回滚副本均核对。
浏览器存储未动；仍须用户重新加载扩展并刷新 ChatGPT，真实账号追加未代验。
[签名、生产、恢复与桌面回执](docs/evidence/source-update-2026-12-05/production.json) ·
[根因与验收](docs/evidence/source-update-2026-12-05/README.md)。

**12 月 4 日交付记录：Reader v0.1.31、桌面插件 0.3.11。** 2026-12-04 09:14（北京时间）复核 `king` 的 Web、API、worker 均为 `33ea2d2e0fb9`，worker 心跳正常，数据库为 `20261130_0067`。服务器只保留配套的 v0.1.30 回滚镜像和数据。插件 `8628b0e2634f` 于 09:15 原位替换，62 个文件全部读回。真实 ChatGPT 账号验收由用户重新加载 Chrome 扩展后进行。[签名、精确 CI、恢复及桌面回执](docs/evidence/markdown-light-2026-12-03/production.json)。

在当前对话打开「追加内容」即可选择已有对话或文件，将选中的消息及附件追加到当前对话末尾。独立导入支持按导出范围恢复 `.context.zip`。本版同时包含 Markdown 大表解析、源码工具栏、TSV/CSV、长表表头、文内标签返回以及 PDF 和演示文稿预览优化。公式密集表格连续滚动仍有绘制成本，Mermaid 调度实验未采用。[恢复范围、追加及失败回放](docs/evidence/markdown-light-2026-12-03/context-append.md) · [性能与样例](docs/evidence/markdown-light-2026-12-03/README.md) · [界面复审](docs/evidence/markdown-light-2026-12-03/ux-final-review.md)。

**上次部署为 Reader v0.1.30，2026-12-03 01:25（北京时间）复核。** 当时 `king` 为 `b0d8c7baa0ea`，配套桌面插件为 `0.3.10 / 6a6929eca8d1`。批量复用原包，只有缺件或有歧义的行需要处理。清除原件后可在服务端核实并安全重建。当时保留的回滚版本为 v0.1.29。[浏览器对照](docs/evidence/batch-reconcile-2026-12-03/README.md) · [当次发布回执](docs/evidence/batch-reconcile-2026-12-03/production.json)。

**历史部署：Reader v0.1.29，2026-12-02 18:24（北京时间）最终复核。** `king` Web/API/worker 均为 `fe8528300c7a`，数据库 `20261130_0067`。只留前版 v0.1.25 的一套已独立恢复的镜像和数据；桌面插件已原位更新为 0.3.9，浏览器重新加载由用户完成。[精确 CI、签名、桌面与生产回执](docs/evidence/reader-import-reading-2026-12-02/production.json) · [图表、附件及导入规则实测](docs/evidence/reader-import-reading-2026-12-02/README.md)。


**历史部署：v0.1.25（2026-11-30 19:59，北京时间）。** API/Web/worker 为 `fed75bfa2020`，库版本 0067，前版 v0.1.20 的完整恢复已验证；服务器只留这一套回滚数据及配套镜像。[精确 CI、安装包与生产回执](docs/evidence/reader-policy-markdown-2026-11-30/production.json)。Reader `0067` 与插件 0.3.8 配套处理接收中取消和手动暂停。功能与默认值新增按账户的资源额度及设备授权时效；Markdown 内链沿用虚拟块，图表改为近视口调度和独立画布。见[根因、测试、原始压力文档浏览器对照及未验证项](docs/evidence/reader-policy-markdown-2026-11-30/README.md)。

**上一次部署：2026-11-30 05:45（北京时间，历史记录）。** `king` 当时运行 Reader `v0.1.20`，提交 `958105512f26601b4096a4633dbf150c2e1b9ae4`，数据库 `20261130_0066`。固定目标流式追加、三点菜单整理对话、新 Markdown 正文样式和 854 条长合并修复已包括在部署内。服务器只留一套前版 `v0.1.14` 镜像与数据；已从 E 盘实际恢复，未用用户原对话重放。见[生产回执](docs/evidence/reader-remediation-2026-11-30/production.json)及[修复、负例和验收边界](docs/evidence/reader-remediation-2026-11-30/README.md)。下列更早的候选状态均按发生日期理解。

**2026-11-29，854 条跨对话合并候选，未上线。** 已在生产只读确认 v0.1.14 的合并在搜索阶段 88% 被判停滞，未发布目标。候选改为分批写入并报告已索引条数；未修改超时、数据库版本或用户数据。见[故障时序、隔离回归与发布边界](docs/evidence/merge-search-progress-2026-11-29/README.md)。

**2026-11-29，源码候选，未部署。** 插件 0.3.7 按真实请求逐条跟踪批量选择，不把旧计划当作已发送任务；Reader 在可证明独立且资源足够时允许两个小插件包同时执行。Markdown 保留作者写的编号、日期、金额及格式，新增带返回引用的行内脚注。未改数据库版本、虚拟轮次窗口及位置恢复合同。[逐文件审查、实际 PostgreSQL 写入和浏览器对照](docs/evidence/batch-markdown-2026-11-29/README.md)。

**发布复审（2026-11-26，未上线）。** 复现 v0.1.10 读取新版未完成范围追加时缺少 `indexes`；候选已分开保存两种决策，旧 worker 不会执行范围，新版可恢复原选择。`king` 20:22（北京时间）只读测得仅新备份下界就超过剩余容量；两套恢复点均保留。[容量与部署边界](docs/deployment.md) · [新旧版本合同](docs/system/BROWSER_EXTENSION.md#core-remediation-candidate)

**2026-11-26 项目映射补充候选（未部署）。** 批量导入确认页可逐行选用已有 Reader 项目，或由配对账号在 Reader 确认新建同名项目。只有编号时手填，旧服务可手动新建后刷新。创建不触发导入，不移动已有对话；设备权限和 schema 不变。[补充安装包、回归与边界](docs/evidence/extension-core-2026-11-26/project-mapping.md)

**2026-11-26 插件核心整改候选已交本机验收。** 两仓 `codex/reader-extension` 的工作树实现新版来源识别、分阶段实测进度、多层目录、反向容器定位、默认全选的大范围追加及统一工作区。最终私有包 58 个文件，两次构建一致。隔离 Reader 已逐条核对安装包生成的缺件来源及 251 条追加，重复提交跳过 251 条，另验 1,001 条范围。插件全量 386 通过、63 个既有样本跳过、0 失败，Reader Web 构建通过。真实短对话的定向观察来自此前测试，最终包的个人账号、真实长对话及附件体验由用户验收。现网仍按下一段的历史部署记录；本候选未发布。[安装包摘要、三轮复审与人工验收](docs/evidence/extension-core-2026-11-26/README.md) · [改前审查](docs/execution/ux-audit-extension-core-2026-11-26.md) · [候选合同](docs/system/BROWSER_EXTENSION.md#core-remediation-candidate)

**当前生产：`king` 已升级至 `v0.1.10` / `7c4574b005d663a79e99698a2fa7d9eabf3e4cc4`。** 2026-11-26 **03:14:40（北京时间）**观测宿主更新器成功，03:20:43再次独立复核；schema `20261125_0065`，登录/API、实际镜像、worker、配置与四卷身份均通过。分支CI `45665830564/1`、标签资格 `45671364525/1` 均19/19，签名发布 `45671333305/1` 4/4；失败标签保留。用户指定的桌面 `chat-reader-0.2.0` 已原位换成同ID插件 **0.3.0**（54文件一致），AppData重复交付副本已删除，浏览器存储未动；**仍需用户重新加载扩展并刷新ChatGPT**。完整维护未走15秒快路径。清理6个非保留旧镜像；新备份完整读回但尚无独立恢复证明，暂留旧已验证恢复集＋本次新备份，不能删唯一验证点。[发布、部署与恢复边界](docs/deployment.md#v0110-production) · [脱敏回执](docs/evidence/merge-html-2026-11-25/v0.1.10-production.json)。

**合并与导航修复已随 v0.1.10 上线。** 合并支持 HTML `href/src` 与目标独立的缺件恢复，不改原对话；原失败任务未代用户重试。归档修复异步项目位移、偏好更换链接及失联排序锁；API代理新连接不重放操作。本机归档12/12、阅读60/60及逐帧证据、恢复124/124、Node2642/2642通过，最终标签完整CI再次通过，未放宽原门槛。[根因和失败保留](docs/evidence/merge-html-2026-11-25/README.md) · [归档导航审查](docs/evidence/merge-html-2026-11-25/archive-navigation-audit.md)。

**2026-11-25 插件统一设计复审记录（现已随 v0.1.10 / 插件0.3.0交付）。** 实现名称搜索、共用浮层与项目入口、短码、AI包/Skill、真实命中导航及四步批量中心；补齐固定分页、跨项目核对、冲突跳过和恢复竞态。插件0.3.0保持同ID；本次已先升级API/worker/Web至0065，再替换插件，没有使用无迁移快路径。Node全仓207通过/63原有私有夹具跳过，真实Edge＋隔离API/PG/worker16项及canonical读回11项通过；真实ChatGPT与Chrome解压安装未认证。API完整CI覆盖清单增加151项至7267（原3跳过不变），不以本机中断的全量尝试宣称成功。[修复、20状态对照、失败和验证边界](docs/evidence/extension-design-2026-11-25/README.md) · [当前插件合同](docs/system/BROWSER_EXTENSION.md#unified-candidate)。

**2026-11-25 插件长对话采集与读取进度记录（现已交付）。** 两仓仍在 `codex/reader-extension`，取消插件原 8/32 MiB JSON、16 MiB 附件、100 MiB 包、2 MiB 正文及 50,000 条消息采集门槛，改为分块处理、OPFS 暂存和可续传收据；展示实测阶段与计数。Reader 对索引消息使用原子导入和长正文旁文件，保留实际内存、空间及管理员容量政策，不承诺无限资源。API/worker 必须同版后再更新插件。局部测试不代表之前完整浮层／配对／批量导入计划已交付，也不替代 CI 或真实账号验收。[合同与兼容边界](docs/system/BROWSER_EXTENSION.md#capture-streaming-candidate) · [测试、失败与截图](docs/evidence/extension-capture-2026-11-25/README.md)。

**历史生产：`king` 曾从 `v0.1.5` 升到 `v0.1.7` / `6da435a70f0485a116c84525da899bfd8f234434`。** 2026-11-25 10:37:13（北京时间），同源入口验证新版登录页及 API；数据库 `20261123_0064`，640 MiB worker 心跳正常，浏览器插件 0.2.0 的设备登记已配置。两仓 CI、标签资格及签名发布通过。只留一套升级前的已核验数据、配置和旧程序；跨 schema 不提供网页一键回滚。[本次上线与恢复边界](docs/deployment.md#v017-production) · [安装和授权](docs/system/BROWSER_EXTENSION.md#安装连接撤销)。

**浏览器插件与末尾追加（已上线）：** [桌面浏览器插件](docs/system/BROWSER_EXTENSION.md)使用设备授权、已有来源保护和共享 Context 快捷出口。资料列表以对话为单位，缺附件的保存保持“部分完成”，项目和动作取自实际提交。ChatGPT 可先勾消息，Reader 正文也可固定目标从文件追加；只追加到末尾。已受理后刷新保留勾选与目标；末尾变化须重新确认，未归属的回答独立成轮。追加收据始于 `20261123_0064`，当前单 head 为 `20261125_0065`。[基线审查](docs/planning/ux-audit-reader-extension-2026-11-23.md) · [侧栏实测](docs/evidence/browser-extension-polish-2026-11-23/README.md) · [真实收件、末尾争用、Context 下载与门槛](docs/evidence/reader-extension-append-2026-11-24/README.md)。线上启用情况见上方部署记录；隔离浏览器结果不代替个人账号验收。

**补充授权恢复复核（2026-11-24）：** 服务端设备上限仍为 32；Chrome/Edge 内测此前复现达到上限后页面误报“插件未登记”。现以 409 专属中英恢复提示指向账号安全中的设备撤销入口，不改变限额；真实隔离 API/浏览器测得 409 → 清理专用 32 条合成记录 → 正常授权 200，375px 无水平溢出、恢复链接 44px。新增 Web 回归 3/3 通过；见[改前审查、前后截图与失败保留](docs/evidence/reader-extension-append-2026-11-24/README.md#authorization-limit)及当前[浏览器扩展合同](docs/system/BROWSER_EXTENSION.md)。不代表完整扩展验收、CI 或发布。

**项目导出（已上线）：** 区分「导出所选 N 条」与「导出整个项目的活动对话」。范围变化先复核；两者生成对话数据 ZIP，不是项目备份或 ChatGPT 项目采集。[合同](docs/system/DATA_ARCHIVE_CONTRACT.md) · [实际选择、任务、下载逐一对照](docs/evidence/project-batch-export-2026-11-23/README.md#implemented)。

**历史生产：2026-11-22 01:48:57（北京时间），`king` 已上线 `v0.1.5` / `b824ee949f03ec403e7e60beb677731c2fcff9c4`。** PR #7 经限定授权合并，不改保护规则。标签完整 CI `44925538355/1` 19/19，签名发布 `44925521786/1` 4/4。镜像包、GHCR、生产同源构建标识、权限、worker 心跳、数据汇总及配置独立复核通过。数据库仍为 `20261117_0062`。下载 6.725 秒，本次涉及写入、走完整维护，确认到新版开放 452.871 秒；不把隔离快路径的 9.560 秒当成这次生产时间。[上线、边界与备份记录](docs/deployment.md#v015-production)。

**固定内存导入已交付：** 服务器 worker 仍为 640 MiB；实际 API 与 worker 各核对七个改动文件。独立环境中同样 800 条消息，640 MiB 限额 JSON／Markdown 为 29.7／28.5 秒、worker 峰值约 139／140 MiB；1280 MiB 对照为 5.0／9.3 秒。正文及来源都保留，任务仍原子提交。任意原始 JSON／混合分析仍有原门槛。[合同](docs/system/ADAPTIVE_IMPORT_CONTRACT.md#message-sized-work-under-fixed-memory--candidate-2026-11-21) · [复核与失败记录](docs/evidence/import-units-2026-11-21/README.md#最终复核与交接)。

**2026-11-22 01:57（北京时间）备份保留：** 只留升级到 `v0.1.5` 前的 `chat-reader-20261121T174318Z` 及配套 `v0.1.4` 程序。PG 已独立恢复；四卷使用完整摘要、已恢复内容及变更条目读回核验。删除旧数据备份释放 3.77 GiB，没有删除用户数据或镜像；另一 SSH 连接已复核。下一次完整升级不能沿用本次容量结论。[恢复方法、实际余量与回执](docs/deployment.md#v015-production)。

**程序升级模式：** `v0.1.5` 提供签名版本对的「仅换程序」与「完整维护」。`king` 已安装签名宿主工具，不代表已启用只读程序 profile；额外硬化及物理恢复凭证是独立维护步骤。见[管理员及运维接入边界](docs/system/ONLINE_UPDATES.md#首次启用仅换程序独立维护窗口)。`king` 不作为性能演练环境。

**2026-11-21 16:28（北京时间）候选资格：** `508dae710086e607613cb63f1fbef19c786fc7a4` / `44883010518/1` 完整 CI **19/19**；命令等待 1500.011 秒后读取精确运行，下载制品与实际镜像身份再次独立核验。两轮各 30 次隔离浏览器升级最慢分别为 11.46 / 11.392 秒，不代表生产或 GitHub CDN 耗时。**未发布、未部署：** 默认 640 MiB worker 的导入提交验收仍因内存预留拒绝；768 MiB 独立对照通过，不替代默认门禁。首次接入仍需完整维护，而生产备份盘尚不足。见[精确 CI 与制品回执](docs/evidence/program-cutover-2026-11-21/ci-44883010518-qualified.json)及[验收边界](docs/evidence/program-cutover-2026-11-21/README.md#最终资格与交付边界)；本条之后的证据文档提交不冒充该 SHA 的代码资格。

**历史生产部署：`king` 于 2026-11-21 02:23:18（北京时间）升级到 `v0.1.4` / `8d093ef59a488b3c4820b6a26575f79120c1b8de`。** 搜索与阅读修复已上线。精确资格 `44772266798/1` 19/19、签名发布 `44765766532/2` 3/3、阅读稳定性 60/60。02:26:53 独立核验 HTTPS、实际镜像、worker 心跳、业务卷和配置通过；未迁移数据库（`20261117_0062`）。
生产下载 **6.497 秒**；确认升级至登录页重新开放 **549.739 秒**，未达到 15 秒目标。最新停写备份已校验；旧备份曾在隔离环境成功恢复，仍保留。02:28:29 的只读预算显示下次升级／回滚空间不足，不可仅凭面板显示上一版就开始操作。见[部署、备份与实测](docs/deployment.md#v014-production)和[完整脱敏回执（含失败尝试）](docs/evidence/search-reading-2026-11-20/v0.1.4-production.json)。

**历史资格，2026-11-20：** `v0.1.3` 精确标签 `ed9b1ad` 的资格 `44757335968/1` 为 15 成功、1 失败、3 跳过，父发布没有执行演练或公布 Release。
独立的已保存搜索读取在收起状态结束时移除 32px 提示行，把已选命中拉离指针；不是先前 74px 的连续阅读入口问题。
本机真实组件复现 32px；修复后中英文、375/1440px、两种续页共 8 组均 0px，原断言未放宽。见[原失败、前后测量与验证边界](docs/evidence/search-reading-2026-11-20/ci-44757335968-saved-search-placement.json)。此检查点不宣称新候选已发布部署。

**2026-11-20 22:41（北京时间）发布／部署检查点：** `v0.1.2` / `c3dbd75728928b859c5fbe4a14fb930eb07cd8ff`
已发布，精确资格 `44745323215/1` 19/19、签名发布 `44745297688/1` 3/3 均通过；签名包、GHCR 和 60 项阅读证据独立核验通过。
`king` 仍为下述 `v0.1.1`：在线准备下载 6.346 秒、总计 255.561 秒，但两次重启准入均在停服前拒绝。
Docker 非原生 overlay diff 的完整性扫描冷态实测超过 15 秒；当前修复只给这一个固定只读操作 120 秒有界等待，其余查询仍 15 秒，核心路径检查及失败关闭不变。
修复尚待精确发布 CI 与签名工具包接入，不手改生产执行器或状态。仅清理已授权 DNF 缓存约 217 MiB，未删备份、镜像或用户数据。
见[正式发布、原失败与宿主机准入证据](docs/evidence/search-reading-2026-11-20/v0.1.2-publication-and-host-admission.json)。

**上一生产版本：`v0.1.1` / `1d1a3c759e11c82f02865bd0c3359c9fbeaa2eba` / schema `20261117_0062`。**
2026-11-20 02:34:30（北京时间）`king` 已切换，02:36:50 完成备份后的独立运行态、HTTPS 和 worker 心跳复核。
PR #2 合并后的精确标签通过完整 CI `44576778073/1`（19/19）；发布 `44568680941/2` 的资格、隔离演练与签名发布均通过。
第一次发布尝试在 `docker push` 失败，证据保留；正式包及 GHCR 的两份镜像已独立核验。数据库未迁移。
侧栏、设置和正文阅读修复已部署。`king` 随后单独接入宿主机网页更新器；03:17:15 复核两个服务均运行且开机启用，真实 API 桥检查签名稳定源返回当前 `v0.1.1`、无新版。没有发起生产版本切换。
03:48:16 复核：部署前的最新备份已在本机隔离恢复，`king` 只留这一份和配套回滚镜像。删除旧备份后可用 **7.16 GiB**，`--retained-images` 预检通过；比本版完整包参考预算仅多 **57.7 MiB**，下次仍须按实际制品重算。见[恢复与清理回执](docs/evidence/online-update-2026-11-18/king-backup-retention-2026-11-20.json)和[运维边界](docs/system/ONLINE_UPDATES.md#king-enrollment)。
[部署与保留边界](docs/deployment.md#v011-production) · [签名、失败尝试、实测与生产回执](docs/evidence/reader-media-motion-2026-11-19/v0.1.1-production.json)。

**发布前候选记录，2026-11-20：** [搜索与阅读合同](docs/system/SEARCH_READING_CONTRACT.md)覆盖手机边读边找、独立授权分享查找、离线中文句中命中与续页、全局结果返回现场，以及旧刷新和缓存书签抢滚动的修复。隔离生产构建的 **60 项阅读／媒体／搜索浏览器测试**和独立证据检查通过；另通过 7 项离线与 1 项保存搜索恢复测试。未在生产演练，不代表 iOS／Android 真机验收。见[修改前问题表](docs/evidence/search-reading-2026-11-20/ux-audit.md)及[本轮验证、失败记录和截图](docs/evidence/search-reading-2026-11-20/verification.json)。之前的 [52 项本机检查点](docs/evidence/reader-find-motion-2026-11-20/verification.json)作为历史保留，不代替本轮精确 CI。

**历史：第二次 CI 失败及当时的候选验证：** `9ae0a64` / `44728601066/1` 为 14 成功、2 失败、3 下游跳过。
附件浏览器夹具遗漏真实 Escape 回调的依赖，启动报错被掩盖成 30 秒超时；已补齐实际回调并让页面异常直接报错。
阅读门禁 59/60 通过，手机迟到书签例记录 72px；旧基线没有确认最后一段原生输入已完成。
新观测仅在响应仍扣留时等待最终输入和连续静止帧，不吞掉释放响应后的位移，峰值 ≤2px／最终 ≤1px。
本机真实组件 24 例及 72px 故障注入验证通过，但未重现该 Linux CI 位移，原因仍不能定论；
不将组件结果当作整站或新 SHA 资格。见[完整失败表、修复及未验证边界](docs/evidence/search-reading-2026-11-20/ci-44728601066-repair.json)。

**历史：第一次 CI 修复：** `60c431a` 的 `44676319339/1` 为 14 成功、2 失败、3 下游跳过，不能发布。
分页出现连续阅读栏使已有命中移动 74px；将入口放到结果后，同源浏览器红绿对照为 0px。
手机专注查找改为行内条后，旧弹窗门禁未适配；同时补齐正文获焦后 Escape 的恢复路径，
保留定位、焦点和滚动断言。原整站 60 项通过属于上一候选；本次本地整站启动被执行策略拒绝，
仅宣称实际通过的组件浏览器与源码门禁。见[失败全表、红绿证据和验证边界](docs/evidence/search-reading-2026-11-20/ci-44676319339-repair.json)。

**历史：2026-11-19 候选全绿、当时合并受阻。** `a3512d7103fd8d5f2b9fc3941ba206cf50313f1c`
完整 CI `44551142239/1` 19/19 成功，真实命令等待1500.085秒后读取，精确镜像包独立核验通过。
PR #2 为 `codex/fix-release-project-sort`；`br` 对全分支禁止更新且无例外，Git SSH推送和PR合并被阻。
尚未更改保护规则、重写`v0.1.0`、创建新标签、正式Release或部署。恢复/发布证据文档为之后的工作树更新，
不能把候选CI用于认证这些文档的新提交。见[精确检查点](docs/evidence/reader-media-motion-2026-11-19/ci-and-publication-checkpoint.json)。

**2026-11-19 保留状态更新，未部署新版。** 本机加密隔离恢复11月18日备份通过：93表、91业务表指纹、
四类4,155文件及配套镜像验证一致。11月16日备份完整收存后，其服务器副本已按授权删除；
`king`只留11月18日一份，现役仍26b35501/0062，23:15 +08:00独立健康复核通过。
精确容量和恢复边界见[部署状态](docs/deployment.md#最新保留状态本机隔离恢复与单份服务器备份--2026-11-19)。

**2026-11-19，首次签名发布资格未通过。** `v0.1.0` 固定在 `71f5b7e`：
资格运行 `44531226887/1` 在短正文滚轮门禁失败；父运行 `44531165012/1` 正常阻止发布。
修复只保留已加载且有明确大小上限的简单短对话前缀，不改门槛或大型对话的回收。
见[失败制品与本机红绿对照](docs/evidence/reader-media-motion-2026-11-19/release-qualification.md)；
不表示新版本已发布或已部署。

后续完整 CI `44542132920/1` 的阅读分片通过，Web 分片 2 在 375px 空项目页首次排序点击超时。
项目自身的排序元数据现从稳定的项目列表键读取，不因目录展示顺序晚到而在按下和松开之间禁用按钮。
本机保留原失败并用真实指针事件作红绿对照；权限、版本写入和原端到端断言不变。

**发布前工作树验证（以下功能随后进入 `v0.1.1`）**：侧栏搜索固定为全部对话；项目与未归类收起仅保留标题。
“最近”不再作为侧栏标签；手机首页和两端快捷操作保留入口。左下设置的排序按栏宽排列。
根管理员在 **设置 → 管理 → 运行状态 → 版本更新** 可选接入宿主机分两步升级：后台下载、验签并预装，明确确认后才停写、备份、切换和核验。普通设置和系统备份不显示版本提示。
Reader 另修复公式虚拟行外边距逃逸、图片行首次宽度估算及跨轮加载后的延迟锚点回拉；桌面/触屏真实浏览器矩阵和既有阅读稳定性套件均通过。
另外确认纯文本停滚回收也可能跳跃：仅在同步裁剪造成浏览器钳位时恢复原 DOM 锚点；同一挂载夹具的漂移从 495.375px 降到 0.375px。这不是对 CI 长任务成因的推断。
对于向下翻页，只有可证明原有全部轮次、消息和上边界未变且原滚动容器已经溢出时，追加后才不再同步读取布局。向上加载、内容变化、数据过大而无法比对等情况仍走原锚点校正。运行状态的执行恢复与版本面板使用独立身份，收起恢复面板即卸载其内容。
见[Reader 媒体几何合同](docs/system/IMAGE_READING_STABILITY_CONTRACT.md)、[复审与脱敏验证](docs/evidence/reader-media-motion-2026-11-19/ux-audit.md)、[在线更新接入与隔离验证](docs/system/ONLINE_UPDATES.md)。
上述为发布前的验证边界；实际生产版本以本页最上方的精确发布回执为准。

## Historical production: 26b35501 / schema 0062 — 2026-11-18

Exact **26b35501bf7011910a83bb23e8982139f8129b7b** was deployed at
**16:13:43 +08:00**; independent backup verification completed at16:17:38,
followed by a fresh runtime/TLS check at**16:18:42**. API/Web are healthy;
worker heartbeat, exact image configs/RootFS, configuration and protection checks pass.
PostgreSQL and seven unrelated containers were not restarted.

CI **44235842239 / attempt1** success is user-confirmed. The locally available
exact-run release evidence independently passes17 prerequisite-job identities,
five real memory cases and archive/image identity checks. SSH confirmed Git
refs, **not live Actions status**; no browser CI inspection or token fallback.
Fresh stopped71342129/0061 backup preceded the exact0062 migration; legacy-column
digests across91 tables, expected preference backfill and four business volumes
were checked. Read-only attachment audit verifies3,088 objects with zero issues.
Only the two approved old transfer archives were removed (338MiB allocated).
The new and prior verified backups remain; no additional image/backup pruning,
automatic downgrade or production restore exercise. Product acceptance is user-owned.
[Authoritative release evidence](docs/evidence/navigation-search-import-2026-11-17/production-release-26b35501.json) /
[behavior and remaining acceptance](docs/system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md).
Older production pointers and pause instructions below are historical checkpoints.

## Historical repair checkpoint: navigation, search and import UX — 2026-11-18

The candidate adds source-bound import previews, scoped sorting (schema 0062)
and paginated search. At this earlier checkpoint it was not deployed or
product-accepted; production was71342129/schema0061.

Full CI **44135067562** on `991eabc` failed the PostgreSQL ordering race, Web
recovery/sort cases and the dependency audit. The local repair keeps the
winning write's response inside its transaction and separates project metadata
needed for sorting from list data needed for reading. See the
[navigation contract and verification boundary](docs/system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md).
The [Next pin](docs/system/NEXT_LTS_MIGRATION_CONTRACT.md) is now 16.4.5;
the [separate picomatch exception](docs/system/RELEASE_SAFETY_BASELINE.md#dependency-policy)
requires review by 2026-11-25. This checkpoint authorized one full Linux CI with
empty `quality_source_run_id`, followed by a pause. The later explicit deployment
authorization and completed release above supersede that pause.
The [earlier failure on 7f9ef44](docs/evidence/navigation-search-import-2026-11-17/ci-failure-44063757196-repair.json)
and the successful runs below are historical, not acceptance of this candidate.

## Historical: two optimized full CI runs independently verified — 2026-11-17

Exact source **3d465553bf1cf1ae4cd380bc35dfbaa090b341ec** passes two new,
ordinary full runs, **43942265966 / 43952795958**, both attempt1 with all19 jobs
and independent native/API/resource/OCI verification successful.
Elapsed time is **20m39s / 22m24s**, versus57m47s baseline:37m08s /35m23s saved
(64.3% /61.2%). Observed runner minutes rise149.1→173.3 /172.8, about16%;
peak concurrency is14. These are observed timings, not a guaranteed duration
or billed usage. Each new55-minute local wait is excluded from CI elapsed time.

All original gates remain:7010 API cases/7007pass/3 original skips, Web14,
Settings470+restore1, Reader9/27cold, mounted45 and five real memory cases.
Native execution/collection, genuine blob merges, candidate-to-release byte
identity,35 OCI blobs/23 layer diff IDs and393 embedded API files are verified.
[Two-run evidence](docs/evidence/reliability-2026-11-16/ci-scheduling-v2-two-green-results.json) /
[timing and remaining-verification ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md).
Both full runs restored dependency caches. Task-owned Windows cold installs
and fresh-checkout offline reuse passed, but **complete cold-cache Linux CI
remains unverified**. No additional CI or deployment is part of this closeout.
Production remains71342129/schema0061; product acceptance remains user-owned.
Documentation-only closeout commits are not new CI-tested application revisions.

### Historical implementation and repair checkpoints

The repeated43907985394 failure was five stale mounted-workflow assertions,
not a new runtime regression; the separate repair is commit8adaf9f.
The second-round candidate now has19 jobs: API4, Settings4, Web3 weighted
whole-unit shards; independent restore1; and early non-deployable image preparation.
All original quality/resource gates precede publication of the exact tested
candidate. Engine/OCI IDs are distinguished from actual image config IDs.

Local UX2556, CI Node156/Python138, detector13, lint/typecheck, Actionlint and
single head0061 pass. Two independent7010-case API collections match, with only
the explicit stable gzip ID; Settings470 collection/source-timeout binding and
genuine four-way native blob controls pass. These are not full Linux/browser
or five-memory-case execution acceptance. [Implementation proof](docs/evidence/reliability-2026-11-16/ci-scheduling-v2-local-verification.json).
At this implementation checkpoint, two new complete green CI runs, observed cache
modes, timing and runner-minute comparison remained required;20–25minutes was
only a target. The two-run results above now supersede that pending status.
Production71342129/schema0061 is unchanged; no CI-only redeployment.
Both commits are pushed. Candidate **f209b0c / CI43928590278 attempt1** failed
after the fresh55-minute wait. Four integration omissions were identified:
the pinned-base helper admitted only the old image job; a migration assertion
still searched the parent workflow; native Python controls assumed TEMP;
and Playwright security assertions still assumed ten jobs. No release artifact.
Settings470+restore1 and Reader passed; actual API executed7006pass/1fail/3skip,
with identical7010 collections across all four runners.
[Failure](docs/evidence/reliability-2026-11-16/ci-scheduling-v2-failure-43928590278.json).
The local repair retains all original assertions and adds early actual
Playwright source controls:88pass, UX2556, CI Node159/Python139, migration source1,
lint/typecheck/Actionlint and RUNNER_TEMP-only fixtures pass.
LPT assignments/weights and all original resource/native bounds are unchanged;
only the migration test's source binding changes.
[Repair](docs/evidence/reliability-2026-11-16/ci-scheduling-v2-contract-repair.json).
Owned Windows cold/offline dependency checks pass, not cold full Linux acceptance.
[Dispatch](docs/evidence/reliability-2026-11-16/ci-scheduling-v2-dispatch-f209b0c.json).
At this repair checkpoint, two complete green runs and measured savings were still
required; they are now recorded above. The
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) owns current status.
Repair committed/pushed as **3d46555**; ordinary full **CI43942265966 attempt1**
was dispatched at03:43 +08:00. Its fresh55-minute UTC/monotonic wait completed;
independent success is recorded above, not inherited from the failed run.
[Dispatch](docs/evidence/reliability-2026-11-16/ci-scheduling-v2-dispatch-3d46555.json).

## Previous checkpoint: ZIP fix deployed; first scheduling repair — 2026-11-17

The ZIP importer now defaults to the outermost Markdown layer after safe wrapper
normalization; deeper Markdown files are resources unless referenced or explicitly
enabled as a body. The source contract and compatibility boundaries are in the
[archive import contract](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#markdown-resource-selection--source-candidate-2026-11-16).

Commit **71342129** passed ordinary full CI **43820675687/attempt1** (all six jobs,
57m47s) after a fresh real 55-minute UTC/monotonic wait. Independent release
artifact verification is preserved in
[CI evidence](docs/evidence/reliability-2026-11-16/ci-zip-markdown-independent-release.json).
Production switched atomically to **71342129 / schema 20261112_0061** at
**2026-11-16 21:46 +08:00**; independent image/runtime, health, TLS, backup and
protection verification passed at **21:49 +08:00**. No migration ran. The worker
remains at 640 MiB memory / 1280 MiB swap / 45-second stop timeout. The exact
release record is [here](docs/evidence/reliability-2026-11-16/ci-zip-markdown-production-release.json).

The approved single image-transfer file was deleted only after its full identity
and authorization were rechecked; its complete local verified copy remains.
Post-deletion capacity and a fresh continuation admission passed the original
margins. A new stopped 2463/0061 five-component backup and a read-only, complete,
zero-issue attachment audit (3,027 SHA-verified objects) passed. The prior
11/16 backup and all eight protected files remain verified. An earlier failed
image-load receipt remains a failure; images were not reloaded to fabricate
success. The backup phase's local wrapper returned no projection, but the remote
completion receipt was independently verified and was not retried.

The first optimized ordinary full CI, **43888192134/attempt1** at exact commit
**c4e825f**, failed after **43m29s**: both Web shards failed, so Web aggregation
and image/release jobs were skipped and no deployable artifacts were produced.
API, Reader and both Settings shards passed; the original Settings470 aggregation
and restore1 also passed. The failures were traced to image-only historical
policy suites redundantly running in a shallow ordinary-Web checkout, and an
English-only locator against an existing Chinese accessible label. A minimal
repair removes only that misplaced invocation, accepts either exact existing
button label, and adds a scheduling regression guard; no product/runtime code,
assertion, timeout or gate was relaxed. The exact official failure and local
repair evidence are [here](docs/evidence/reliability-2026-11-16/ci-scheduling-failure-43888192134.json)
and [here](docs/evidence/reliability-2026-11-16/ci-scheduling-repair-verification.json).

The repair passes Node152, scheduling Python16, the separate image-only policy
suite102, lint/typecheck and Actionlint1.7.12 locally. The unchanged browser
gate still requires a new exact-source ordinary full CI with empty quality
source, followed by a fresh real55-minute UTC/monotonic wait and independent
result/artifact review. The failed 43m29s run is not successful speedup evidence;
measure savings only against a complete green run. User owns product acceptance;
CI-only repairs do not require redeploying the already verified production app.
The [single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) tracks the work.

## Historical checkpoint before 71342129 production deployment — 2026-11-16

The user paused CI optimization to prioritize Markdown attachments in ZIPs,
including arbitrarily named auxiliary directories. New generic inspection
selects only the outermost Markdown layer after safe wrapper normalization;
deeper Markdown is excluded unless referenced as a file or explicitly enabled
as a body. Existing review, dedicated exports and older catalog choices remain.
[Current source contract](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#markdown-resource-selection--source-candidate-2026-11-16).

Committed/pushed **71342129 / CI43820675687 attempt1**, ordinary full mode with
empty quality source, passes all six jobs in **57m47s** after the new real
55-minute UTC/monotonic wait. API7007/3 original skips executes all213 portable
controls, including ZIP98; Web14, mounted45, Settings470+restore1, Reader9/27 cold
and all five original memory gates pass. Official artifacts, OCI graph/layers,
393 API files and Web revision are independently verified.
[Byte-preserved release proof](docs/evidence/reliability-2026-11-16/ci-zip-markdown-independent-release.json).

Production remains **2463f298 / 20261112_0061**, not this candidate. The user
confirmed the two exact cleanup targets: November10 backup removal and dnf cache
contents only. Cleanup and independent191-record journal/full retained-backup
verification pass; November16 backup, all service/recovery images and eight
protected files remain. New staging/hold pass and7134 images are fully loaded,
but the unchanged post-load capacity gate fails. The three ORIGINAL current
containers resume once; the task-only ingress fence and empty guard are removed.
Independent **19:02 +08:00** verifies11 containers, real health/heartbeat,
anonymous/TLS boundaries, configuration and all eight protected files.
Available6,808,376KiB versus required6,840,568KiB still lacks **31.4MiB**.
Only the verified169.4MiB server transmission file is proposed for NEW approval;
it has not been deleted. No candidate application or migration ran; a new
stopped0061 backup and candidate clean-attachment audit are still required.
[Cleanup, retained failure and current resumption](docs/evidence/reliability-2026-11-16/ci-zip-markdown-production-resumption.json).

The pre-cleanup candidate passes74 native Linux controls/0skip;20 overlapping
pure controls run on the actual Python3.6.8 host. It uses immutable stdlib models,
strict UTC parsing and `listdir(fd)`, not unavailable dataclasses/fromisoformat/
scandir(fd), backports or a pathname fallback. Original fixture/loader failures
remain. A new17:26 +08:00 metadata-only preview verifies11 unchanged containers,
idle/zero-active0061 and the two exact trees. Available3,569,446,912 bytes versus
required7,360,783,109 still fails; predicted post-cleanup margin93,138,171 bytes
is not actual reclamation or admission. That preview's confirmation remains
false; the later approved cleanup has its own completed receipt above.
[Controls and fresh read-only preview](docs/evidence/reliability-2026-11-16/ci-zip-markdown-cleanup-controls.json).

CI optimization is isolated at7134:15 source files and their logs are reverified,
but Settings shard collection is not browser acceptance and savings are unmeasured.
[Local-only proof](docs/evidence/reliability-2026-11-16/ci-scheduling-isolated-verification.json).
Resume it only after this ZIP fix's fresh deployment. Do not replay completed2463
operations, interrupt new imports or lower capacity/resource gates; product
acceptance remains user-owned. The
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) owns remaining work.

## Earlier: 2463f298 / schema0061 deployed; CI scheduling optimization — 2026-11-16

Committed/pushed **2463f298 / CI43737444629 attempt1** passes all six jobs in
**58m03s**, with empty quality source and a completed real55-minute dual-clock
wait. API6909 passes/3 original skips, all115 new cases actually PASSED; Web14,
mounted45, Settings470+independent restore1, Reader9/27 cold physical-frame
checks and all five original memory gates pass. OCI provenance,35 blobs,
23 application-layer diff IDs,393 exact API files and embedded Web revision
are independently verified. [Exact release proof](docs/evidence/reliability-2026-11-16/ci-cold-merge-independent-release.json).
The cold merge policy repair and its earlier failures remain documented in the
[contract](docs/system/BACKEND_AND_API.md#cold-merge-policy-resolution--source-2026-11-16) /
[scoped verification](docs/evidence/reliability-2026-11-16/ci-cold-merge-verification.json).

Production is now **2463f298 / 20261112_0061**. Authorized preparation63,
migration64, forward rollout74 and atomic pointer75 completed; independent
live verification84 passed at **2026-11-16 11:50 +08:00**. Exact images/RootFS,
API/Web/PG health, worker heartbeat, anonymous/TLS boundaries, configuration,
other containers, both backups and the eight protected files were verified.
Production retains **640 MiB memory /1280 MiB swap** for the worker; this is
not CI's no-extra-swap setting. [Scoped release evidence](docs/evidence/reliability-2026-11-16/ci-cold-merge-production-release.json).

The separately approved eight-file reversible move preserves all3,359,426 bytes,
inodes and metadata outside automatic cleanup. Original backup
`chat-reader-20261110T155821Z` (source865b0a6) and new independent five-component
`chat-reader-20261116T024231Z` (stopped source3564cbf/schema0060) remain.
No direct old-worker rollback or automatic downgrade. Original46/65/70 failures
and the [held preparation](docs/evidence/reliability-2026-11-16/ci-cold-merge-production-held.json)
remain historical, not the current release status.

User writes have resumed and canonical counts advanced. A later frozen-volume
equality diagnostic failed; independent83 verified all original871 import files/
1,141,001,405 bytes in the retained backup. The19 subsequently missing live files
have no inspected noncancelled SourceArtifact or draft references; the cause for
15 without inspected references is not proven. Do not restore files, interrupt
new imports or require post-release data to equal the stopped snapshot.

Remaining work is CI scheduling optimization and a fresh complete exact-source
CI with a real55-minute UTC/monotonic wait, not another deployment of2463f298.
Keep every quality/resource/native gate and isolation boundary; product
acceptance remains user-owned, and the older151ms cause is not proven.
Final native operator controls224 Linux passes/0skip overlap earlier113/175/218,
not additive coverage. Current progress belongs to the
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md).

## Earlier: bounded worker startup and retained resource failure — 2026-11-15

Exact4ca1ed5/43688838312 completed/failure: API6794/3 skips/5 warnings,
Web14, Settings470+independent restore1 and candidate Reader9 pass. The builder
failed the unchanged180-second v1 ZIP analysis wait at320 MiB/no-extra-swap;
final task/OOM observations were absent, so formal OOM is not proven.
There are no deployable artifacts.
[Official failure](docs/evidence/reliability-2026-11-15/ci-worker-budget-failure.json).

The standard worker source candidate prepares one independent, single-use
interpreter under the healthy lease boundary before genuine initial idle.
It holds no idle DB connection/execution lease or user source. Selected complete
model closures and lazy format/operation imports retain every existing class,
schema and compatibility export. Retirement precedes another physical child;
uncertain delivery never starts a substitute. Failure evidence is read-only
and privacy-projected; original native/resource/success assertions remain.
[Runtime contract](docs/system/BACKEND_AND_API.md#worker-registration-and-single-use-preparation--source-2026-11-15).

Final local diagnostic image passes all five original real-memory cases.
Idle includes the standby interpreter: about116 MiB, higher than the old single
parent; absolute peaks about131–134 MiB and increments about15–18 MiB are both
reported. Real Linux/PG lifecycle controls142 pass without skips; original ORM
helper7 plus3 diagnostic controls, failure projection5, CI Node89/Python100,
lint/typecheck and single head0061 pass. The latest complete related Windows
matrix remains1 failed/1079 passed/14 skipped; the failed child's exact memory
admission is unavailable. Retained Linux collection/interrupted-matrix failures
are not full passes. A new-test-only, strictly scoped libmagic discovery guard
repair passes real Linux75 and the original Nginx1; Windows guard18 passes.
Actual API collection is6904/new107, not full-suite execution.
[Scoped verification](docs/evidence/reliability-2026-11-15/ci-worker-budget-verification.json) /
[1422 inputs](docs/evidence/reliability-2026-11-15/ci-worker-budget-inputs.json)
preserve every prior failure and69 historical receipts. No new exact CI/deployment
acceptance follows from these local results. The
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) owns remaining work.

Continue verification/selective commit/normal push and ordinary full CI with
empty quality source, then a new real55-minute wait and self-check; repair
failures, independently prove artifacts before deployment, then optimize CI.
User owns product acceptance. Production3564cbf/schema0060 is only the last
verified pointer, not rechecked; the older151ms product cause remains unproven.

## Earlier: Reader native-motion fence and continuous release loop — 2026-11-15

Exact2e0a1fe/43681565051 completed/failure: API6794/3 skips/5 warnings,
Web14 gates and Settings470+independent restore1 pass. The unchanged60-second
21-copy preparation now passes in that complete matrix. Candidate Reader8/1
fails plain10000 cold1: one real120px backward frame, unchanged2319px extent
and16 messages/24 blocks, no long tasks. The separate9/27-profile diagnostic
passes but cannot replace the primary failure; both release jobs skipped.
[Official failure](docs/evidence/reliability-2026-11-15/ci-reader-scroll-failure.json).

The edge-only candidate captures the physical scroll offset before awaiting
its real anchor pin. Restoration checks that fence before ownership and after
geometry reads; only its own actual, possibly clamped write advances it.
External motion retires stale compensation without inventing user intent or
changing the fixed DOM anchor. Online/offline previous/next edges opt in;
Share and other explicit restoration defaults remain unchanged.
Original25 navigation and43 mounted case bodies remain; final navigation37,
UX Node2556, mounted45, CI Node89/Python100 and lint/typecheck pass locally.
Two genuine native-wheel controls advance120px with zero physical reversal;
the same controlled pre-repair Reader writes back120px. A fresh same-dependency
550-input Windows production build passes, not Linux/PWA acceptance.
[Verification](docs/evidence/reliability-2026-11-15/ci-reader-scroll-verification.json) /
[1413 inputs](docs/evidence/reliability-2026-11-15/ci-reader-scroll-inputs.json)
retain1409 unchanged inputs,700 API/schema files,64 receipts and13 unrelated files.

Continue selective commit/normal push, ordinary full CI with empty quality
source, then a fresh real55-minute wait and self-check; repair failures,
independently prove new artifacts before deployment, then optimize CI duration.
No original test/resource/native bounds change. The older151ms product cause
remains unproven. Production3564cbf/schema0060 is only the last verified pointer,
not rechecked; user owns product acceptance. The
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) owns current progress.

## Earlier: offline batch observation latency and release loop (history) — 2026-11-15

Exact d983521/43629368808 is completed/failure: API6751, Web14 gates and
candidate Reader9 pass; Settings469/470 pass. Its unchanged60-second real
21-copy preparation admitted20/downloaded19 before pagination assertions.
The first19 completed jobs accumulated11.043476 seconds of completion-to-read
lag. [Official diagnosis](docs/evidence/reliability-2026-11-15/ci-offline-latency-failure.json).
Both release jobs skipped; there are no new deployable images.

The source candidate bounds browser observation and avoids unchanged Dexie
writes. Supervised PostgreSQL offline progress snapshots are sampled at1 second,
without suppressing phase accounting, business checkpoints or commit fencing.
Supervision wakes on process exit within the existing250ms wait; only a fresh
claim proving no legacy recovery inputs avoids a no-op recovery child.
A healthy, explicitly empty lane gets a250ms handoff wait for at most5 seconds
after a real child exit; empty reads do not renew it. Unknown/blocked claims,
outages and ordinary idle retain configured backoff. Maintenance, single-child
admission, real publication, native deadlines and resource limits remain.
All Windows21-copy probes, including this handoff candidate, still fail60 seconds;
the candidate is not an accepted throughput fix. Final related real-PG371
(five original environment skips), offline Node214, lint/typecheck and single
head0061 pass;550 prior production-build inputs are unchanged, not a new build.
[Verification](docs/evidence/reliability-2026-11-15/ci-offline-handoff-verification.json) /
[1413 inputs](docs/evidence/reliability-2026-11-15/ci-offline-handoff-inputs.json)
preserve1405 inherited inputs,62 receipts and13 unrelated files.
Fresh exact Linux CI remains required, not replaced by local controls.

Latest authorization supersedes the historical “dispatch then pause”: repair,
verify, selectively commit/push ordinary full CI with empty quality source,
wait a new real55 minutes and self-check; continue on failure, prove artifacts
before deployment, then optimize CI duration. User owns product acceptance.
Production3564cbf/schema0060 is only the last verified pointer, not rechecked.
Current progress lives in the [single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md).

## Earlier: Reader failure diagnostics, not a proven performance fix — 2026-11-15

Exact2495fb1/43613433508 completed/failure solely in candidate math10000,
cold2: native tasks80/151ms, exceeding the unchanged150ms maximum; total231ms
passes250ms. API6751/3 skips/5 warnings, Web14 gates and Settings470+restore1
pass. Candidate8/1, historical baseline0/9; both release jobs skipped, no images.
[Official failure](docs/evidence/reliability-2026-11-15/ci-reading-capacity-failure.json)
reverifies four logs/three ZIPs. Task start times/profiles were absent; the151ms
product root cause remains unresolved, not attributed to runner/GC/KaTeX.

Only four existing harness/workflow files and one new CI control change.
Ordinary native task spans and optional privacy-projected animation attribution
are retained. The ordinary original two-phase primary loop stays unprofiled.
After an ordinary candidate failure, one independent exact-source nine-case/
27-cold CPU phase collects evidence; even a passing replay leaves primary FAIL.
Original v4 inputs, assertions and resource/native bounds remain.
[Verification](docs/evidence/reliability-2026-11-15/ci-reading-diagnostics-verification.json):
mounted43, Reader Node379 (including23 capacity controls), CI Node89
(including12 executed-shell controls), Python100, source-only36, lint/typecheck,
Actionlint1.7.12/Bash78 pass locally. No fresh production Next build, serving
stack, PG or Linux capacity acceptance. Other1405 of1410 inputs,62 historical receipts and13
unrelated files remain byte-identical; user tsbuildinfo is preserved.
[Inputs](docs/evidence/reliability-2026-11-15/ci-reading-diagnostics-inputs.json).

Selectively commit/normal push and dispatch ordinary full CI once with empty
quality source; confirm identity, then pause. `ci-reading-diagnostics-dispatch.json`
owns that new run once present; do not resubmit, poll results, wait, cancel,
schedule or deploy. Production3564cbf/schema0060 is only the earlier verified
pointer, not rechecked or modified; remaining acceptance belongs to the user.

## Earlier full-CI contract repair and retained incident — 2026-11-14

Exact3d8f77f/43604634535 is completed/failure: API6751/3 skips/5 warnings,
Settings470+independent restore1 and candidate reading comparison9 pass.
Web alone failed its old literal release-workflow assertion (44/1); ten later
Web gates and both image-release jobs did not run.
[Final failure](docs/evidence/reliability-2026-11-14/ci-full-quality-final-failure.json)
verifies four official logs/three diagnostic ZIPs, not deployable artifacts.

Only the existing security spec changes: current exact full/reuse selectors,
mandatory source proof before builds, and independent consumer proof remain
strict;33 additive rejection controls supplement the original case.
Local source-only36, Python100, Node77 and lint/typecheck pass. All other1408
inputs,58 historical receipts and13 unrelated files remain byte-identical.
[Verification](docs/evidence/reliability-2026-11-14/ci-release-contract-verification.json) /
[inputs](docs/evidence/reliability-2026-11-14/ci-release-contract-inputs.json).
No application/workflow/resource change, local serving stack or new build.

Selectively commit/push and dispatch ordinary full CI once with empty quality
source; confirm identity, then pause. The independent
`ci-release-contract-dispatch.json` owns that new run once present; do not repeat
submission, poll results, wait, cancel, schedule or deploy. No project job/step
total timeout; native bounds and GitHub's six-hour job cap remain.

The separately requested current-import stop is complete: the legacy worker
rolled back to failed, with all four source files hash-verified and retained.
The independent23:12 +08:00 snapshot has zero active/queued tasks or lock waits,
an idle worker, and unchanged11 containers/configuration/volumes.
[New incident receipt](docs/evidence/reliability-2026-11-14/production-stall-recovery-followup.json).
Production is still3564cbf/schema0060; this is not deployment or a permanent fix.

The [earlier Web snapshot](docs/evidence/reliability-2026-11-14/ci-full-web-failure.json)
still records its original in-progress observation; its bytes are not changed
into the later final result. Production is not rechecked or modified this turn.

## Earlier reliability candidate — 2026-11-14 (its ordinary full CI failed)

After the latest image-only failure, the user authorized a normal full CI.
Selectively commit/push and dispatch the existing release workflow once with
empty `quality_source_run_id`; confirm its identity, then pause. No result
polling, waiter, automation, cancellation or deployment. The subsequent
`ci-full-quality-dispatch.json` owns that actual candidate/run; do not repeat
submission once its receipt exists.

Exact b84ac1d / CI43599055418 failed in the source-proof step while downloading
the original API job log. Policy37/selector34/Node77 passed; images, memory and
the independent consumer never ran, and artifacts are zero. The HTTP error was
not retained, so neither permission failure nor a transient network cause is
proven. A fresh local download matches the previous log bytes, not the CI token.
[Independent failure](docs/evidence/reliability-2026-11-14/ci-image-only-selector-failure.json).

The local evidence GET adapter adds at most three identical read-only attempts
for classified transient errors within the original shared180-second deadline.
Authentication/missing/unknown errors and invalid evidence still fail closed;
only safe error classes/counts are reported. Local Python100/Node77 pass,
including29 new fault/full-mode controls. The workflow and all application,
dependency, existing-test, resource and migration inputs are unchanged.
[Local verification](docs/evidence/reliability-2026-11-14/ci-evidence-transport-verification.json) /
[current policy](docs/system/RELEASE_SAFETY_BASELINE.md#ordinary-full-ci-after-image-only-failure--2026-11-14) /
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md).

Full mode requires fresh quality jobs from the new exact candidate/run; it
does not read or inherit43578495558 logs/artifacts, broaden image-only lineage,
or accept old image/resource results. All six jobs and original native/resource
gates remain, without custom job/step total timeouts. Production remains the
previously verified3564cbf/schema0060 pointer, not rechecked or changed.

## Earlier selector-lineage authorization (history; sole dispatch failed)

The user separately approved the exact selector fixture patch, source-lineage
proof, selective commit/push and **one image-only dispatch**. Confirm the sole
dispatch, then immediately pause: no result polling, waiter, automation,
cancellation or deployment. The new independent
`ci-image-only-selector-dispatch.json` will own the actual candidate/run;
once present, do not repeat the pending submission.

Admission now proves **4481fa3 → fixed74f4636 → one direct non-merge candidate**.
The entire prior mode/blob tree and original strict repair proof are verified;
only the SHA-bound selector test and necessary policy/checkout controls may
change. The original37 controls/patch/helper/ORM7 and all application, dependency,
API/Web/Reader/Settings, fixture and resource inputs remain unchanged.
Producer and consumer fetch exactly three ancestry levels; the new pinned patch
adds only those two depth changes and34 additive controls. Default empty input
still runs all six jobs; only43578495558 is a quality source. All five memory
cases, image builds and independent artifact gates must run anew.

Local original37/new34, package7 and clean/dirty Node77 pass. Real depth3 Git
qualification succeeds; depth2 and ten actual Git/checkout negative controls
fail closed. Actionlint1.7.12 and78 Bash parses pass without shell execution.
This is not new Linux/image/memory/full-quality or production acceptance.
[Current release policy](docs/system/RELEASE_SAFETY_BASELINE.md#authorized-selector-fixture-repair--2026-11-14) /
[independent verification](docs/evidence/reliability-2026-11-14/ci-image-only-selector-lineage-verification.json) /
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md).

### Earlier image-only failure and local fixture diagnosis (history)

The sole image-only dispatch **74f4636 / CI43591310367** completed/failure.
Its nine-second builder stopped at the added negative-control step: policy37
passed, Node71/1 failed. Provenance, Docker construction, all memory/ORM gates
and the consumer did not execute; there are zero artifacts. The four quality
jobs were deliberately skipped, not new quality successes.
[Independent failure](docs/evidence/reliability-2026-11-14/ci-image-only-failure.json).

The unchanged local selector test assumed uncommitted docs/tooling existed.
A clean exact checkout reproduces that failure; synthetic ambient changes
make it pass. The local repair changes only that test to isolated Git fixtures,
retains its two original scenarios/assertions and adds five controls. Selector,
application, dependencies, workflows and resource inputs remain unchanged.
Clean and dirty isolated Node suites both pass77; unchanged policy unittests
pass37. This is local control verification, not Linux/images/release acceptance.
[Verification](docs/evidence/reliability-2026-11-14/ci-image-only-selector-verification.json).

The original direct4481/unchanged-existing-test policy is **not extended**:
actual qualification rejects a new repair child of74f4636. Another image-only
commit/dispatch needs separate review/approval of the exact fixture patch and
source-lineage proof, not a relaxed parent/allowlist. No new workspace commit,
push, CI dispatch, waiter, automation, cancellation or production operation.
Progress and the pending authorization stay in the
[single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md).

### Earlier authorized image-only checkpoint (history; original proof preserved)

The user reported **4481fa3 / CI43578495558** failed only at build-images.
Official attempt1 confirms API/Web/Settings/reading comparison succeeded;
Settings completed **470+independent restore1**. The image job failed because
its control-plane status helper called `.get()` on the valid `failure:null`.
The 320MiB report is incomplete/false; no memory pass or deployable image exists.
[Independent failure](docs/evidence/reliability-2026-11-14/ci-build-images-failure.json).

The latest explicit approval permits this one-line helper repair and **one
protected image-only dispatch**, not another hour-long full quality matrix.
The existing workflow retains all six jobs and defaults to the full gate.
Only `quality_source_run_id=43578495558` opts in; a direct repair child of4481fa3
must keep every application/dependency/existing-test/resource input unchanged.
A pinned byte-exact workflow patch adds qualification/proof checks; arbitrary
source or workflow changes fail rather than fall back or skip acceptance.
Producer and independent consumer both check official source jobs/evidence and
Git inputs. New images retain the candidate's exact OCI revision and manifest;
quality provenance separately names4481fa3/attempt1. All five real memory cases,
no-swap320/640MiB, image inspection and immutable artifact checks still run anew.
See [release policy](docs/system/RELEASE_SAFETY_BASELINE.md#authorized-image-only-control-plane-repair--2026-11-14)
and [local verification](docs/evidence/reliability-2026-11-14/ci-image-only-verification.json).

Final local controls pass: policy37, real ORM7, original API80/2 explicit
Windows symlink skips, CI scripts72, lint/typecheck and single head0061.
Actionlint1.7.12 and78 Bash syntax checks pass without executing CI shells.
The frozen1404 inputs include the prior1399, the previously uninventoried
existing status helper and four additive controls; full Git-tree equivalence
separately protects every other tracked input. This is not fresh Linux memory,
full Web/PWA, real-PG or production acceptance.

Selectively commit/push, confirm the sole dispatch, then pause immediately.
No agent status polling, waiter, automation, cancellation or deployment.
No custom CI job/step timeout; GitHub's six-hour cap and native bounds remain.
Production only retains the previously verified3564cbf/schema0060 pointer.
The original offline dispatch receipt stays byte-identical historical evidence;
the new `ci-image-only-dispatch.json` will record the actual candidate/run.

### Earlier offline child import repair (history)

The latest November14 instruction authorizes this repair, selective commit/push
and one full exact-source CI with no custom job/step total timeout. Confirm the
dispatch, then immediately pause: no status polling, waiter, automation or
deployment; the user will report the result. This supersedes the earlier
automatic waiting/deployment sequence for this turn. Native test/worker/PG,
memory/frame and release-safety gates remain. Hosted jobs still have GitHub's
six-hour platform cap, not unlimited execution.

The user reported **4a943ea / CI43566365014** failed. Settings finished its
470-case matrix in a **63m32s job:469 passed/1 failed**, not a job timeout.
The failure was the unchanged60-second preparation of21 offline copies, before
pagination assertions. Trace records20 admissions/19 successful downloads;
the retained worker log eventually records20 commits, not a stuck execution
or independent proof of19 Dexie rows. Restore was not run; release jobs were
skipped. [Official failure](docs/evidence/reliability-2026-11-14/ci-offline-optional-failure.json)
preserves four logs/three verified diagnostic ZIPs, not deployable images.

Five application import boundaries now avoid unselected FastAPI/HTTPX loading:
Request remains FastAPI's exact Starlette object; account/export HTTP errors
retain the real FastAPI exception, and only configured remote scans load HTTPX.
Business AST, lifetime/lease/scan policy, worker and native test bounds remain.
Final43-module API regression **486 passed/72 explicit PG/POSIX skips** includes
35 new controls; CI scripts72, offline Node205, lint/typecheck and single head0061
pass. All1399 inputs, thirteen protected files and2103 prior task files remain
stable;548 prior Web build inputs are unchanged, not a new build/PWA claim.
Windows matched text-package median **1.777052→1.338086s** is diagnostic, not
Linux/21-copy/whole-CI acceptance. [Diagnosis](docs/evidence/reliability-2026-11-14/ci-offline-optional-import-diagnosis.json) /
[final local verification](docs/evidence/reliability-2026-11-14/ci-offline-optional-verification.json) /
[1399 inputs](docs/evidence/reliability-2026-11-14/ci-offline-optional-inputs.json).

The original `ci-settings-completion-dispatch.json` bytes remain historical.
The subsequent independent `ci-offline-optional-dispatch.json` records this
repair's sole submission; once present, pause until user feedback. No waiter,
status polling, automation, cancellation, production recheck or deployment.
Production's last verified pointer remains3564cbf/schema0060.
The [previous platform-default checkpoint](docs/evidence/reliability-2026-11-14/ci-settings-completion-verification.json)
and its earlier timeout receipt remain separate historical evidence.

### Earlier cold-start checkpoint (history)

The preceding repair defers unselected task/format handlers and scan write/index
services, preserves editing-error reexports and includes imports in the original
two-second maintenance budget. Final46-module API regression passes
**591/65 skipped**, including23 new controls; CI scripts64, lint/typecheck and
single head0061 pass. All1395 inputs/thirteen protected files remain stable.
Three-sample Windows pure-import bundles improve locally, not proof of Linux
or whole-CI timing. [Import diagnosis](docs/evidence/reliability-2026-11-14/ci-worker-startup-import-diagnosis.json)
and [local verification](docs/evidence/reliability-2026-11-14/ci-worker-startup-verification.json)
require a new full exact CI before deployment; no local PostgreSQL/serving stack
or production operation is added.

Earlier dispatched repair **`9a0841461671dfdabd5d50a56f55e68f8ffde227`** is selectively
committed/pushed: fourteen owned files, thirteen unrelated files byte-preserved.
Full exact [CI `43543975636`](https://github.com/foolkking/chat-reader/actions/runs/43543975636)
was confirmed dispatched at **10:01:44.250642 +08:00**. Its dispatch wall-clock
boundary is **10:51:44.250642**; the existing waiter started at **10:03:18.450682**
and completed a fresh3000 monotonic seconds. The first request was
**10:53:18.448494**, with the result received at **10:53:21.276186**:
dispatch wall-clock3094.197852 seconds and fresh monotonic3000 seconds both pass.
At that snapshot API/reading comparison succeeded; Web/Settings were running.
The run was independently confirmed **completed/cancelled at11:04:21.516068
+08:00**: API/Web/reading comparison succeeded; Settings exceeded its unchanged
60-minute job limit and both release jobs were skipped. It printed451 passes
and three termination-window failures; the470-case matrix and independent
restore remain incomplete. The actual gate is still `running/test_count470`,
without final result counts. The tail failure causes and untimestamped API
shutdown timing are not yet established. No cancellation request was sent.
[Independent failure/timing receipt](docs/evidence/reliability-2026-11-14/ci-settings-scheduling-failure.json)
preserves four official logs/three digest-verified diagnostic ZIPs, not
deployable artifacts. The entire CI, artifacts and deployment remain unaccepted.
[First-read receipt](docs/evidence/reliability-2026-11-14/ci-settings-scheduling-first-read.json)
preserves the actual clocks, including the2.188ms difference from the prior UTC
estimate. [Dispatch receipt](docs/evidence/reliability-2026-11-14/ci-settings-scheduling-dispatch.json)
does not inherit the preceding run's partial success.
Waiting-period [final consumer/operator preparation](docs/evidence/reliability-2026-11-14/ci-settings-scheduling-consumer-final-preparation.json)
passes83 local controls and rechecks1392 inputs/thirteen protected files. It
requires all17 exact supervisor unit cases and both real-PG poll1/poll20 cases
in the new official log, plus the unchanged470+restore1 Settings matrix;
retained failed-run schema/frame/performance outputs are not inherited CI acceptance.

Base candidate **`b2d3a653f9655a6480d4f669cc12446030655037`** was selectively
committed/pushed with twenty owned files and thirteen unrelated files preserved.
Full exact **CI `43531859718`** was first read at **08:56:06.772164 +08:00**
after the fresh complete3000-second wall-clock/monotonic boundary. Independently
confirmed **completed/cancelled at09:09:01 +08:00**, with no cancellation request.
API/Web/reading comparison succeeded; Settings exceeded its unchanged60-minute
job limit. It printed344 passes before API shutdown, then five tail failures;
the470-case matrix and fresh-instance restore are not complete. Actual gate
evidence remains `running`, without final result counts. Both release jobs were
skipped. [Independent failure/timing receipt](docs/evidence/reliability-2026-11-14/ci-runtime-frame-failure.json)
preserves the [dispatch](docs/evidence/reliability-2026-11-14/ci-runtime-frame-dispatch.json)
and four official logs/three digest-verified diagnostic ZIPs, not deployable artifacts.

Local repair removes only the mandatory idle poll after a supervised child exits.
The next iteration still checks shutdown/supersession, the supervisor lease,
canonical reconciliation and the execution lease before claiming. Empty queues,
unavailable boundaries and errors retain the configured1-second poll; fresh-child,
maintenance, stall/grace, signal and memory limits are unchanged. Matched344-case
printed timings increased22.9% despite1138 unchanged exact application/Settings/
workflow inputs; this does not establish a code regression or prove the whole
slowdown fixed. In9a's official logs, matched344-case printed timings fell
3415.803→2975.303 seconds (440.5 seconds less), but the run still timed out.
Worker logs contain zero maintenance-deferred/scheduling-paused lines; this
does not measure helper cold-import cost. The new pure-import/local regression
above does not inherit this failed CI or establish a Linux throughput result.
Production remains3564cbf/schema0060.
Final selected API regression **153 passed/43 skipped**, CI script tests **64**,
lint/typecheck and single migration head0061 pass. All1392 final inputs are
unchanged across the final regression; thirteen protected files and all548
earlier Web build inputs remain byte-identical. No new build, real PostgreSQL,
Linux memory/signal or full-site acceptance is claimed.
[Repair verification](docs/evidence/reliability-2026-11-14/ci-settings-scheduling-verification.json)
and [exact inputs](docs/evidence/reliability-2026-11-14/ci-settings-scheduling-inputs.json)
do not substitute for fresh full exact CI.

Focused repair **`74a1e8605bc00d64b543544041c3095566f2881f`** is selectively
committed and pushed: nineteen task files, thirteen unrelated files byte-preserved
and unstaged. Full exact CI **`43503483829`** was first read at
**05:28:55.244142 +08:00**, after its fresh fifty-minute wall-clock/monotonic
boundary. Independently confirmed **completed/failure at 05:39:07 +08:00**;
no cancellation was requested. API **6656 passed / 3 skipped / 5 warnings**,
Settings **470 passed plus independent restore1**; Web failed five cases and
Reader math10000 cold0 measured **213ms against the unchanged 150ms bound**.
Both release jobs were skipped. Four official logs and three official diagnostic
ZIPs are verified, not deployable artifacts.
[Failure receipt](docs/evidence/reliability-2026-11-14/ci-probe-pagination-failure.json)
preserves the [dispatch](docs/evidence/reliability-2026-11-14/ci-probe-pagination-dispatch.json)
and original failure; no earlier partial success is inherited.

The Web fixes align the old tests with the existing reference-caret, automatic
KEEP, sequential upload and original-receipt recovery contracts; application,
workflow, migration and deployment code are unchanged. Mounted editor **117**
(all original102 plus fifteen scenarios) and Files **15** pass with explicit
HTTP adapters, not authenticated server acceptance. The first mounted run's
final console-check failure is retained; every deliberate500 is now checked by
exact message, request URL and count, without suppressing unrelated errors.
Selected real API/TestClient checks **75** remain earlier local evidence with
unchanged API inputs, not an additional rerun. Final Reader **42** retains all
original39 scenarios plus three real-collector coordinate controls; Node UX
**2519**, CI scripts **64**, security/PWA unit **20**, lint/typecheck and a new
**548-input** same-installed-dependency isolated build pass. Final **1391**
source/test/config inputs were recaptured after the diagnostic fixture correction;
thirteen protected files and the empty index are verified. No local serving
stack or PostgreSQL restart. [Local verification and input manifests](docs/evidence/reliability-2026-11-14/ci-runtime-frame-verification.json)
do not replace a new full exact CI.

The unexplained213ms is not claimed fixed. Diagnostic-only full-sequence CPU run
**`43514182245`** completed/failure; its first read at **06:40:15.205718 +08:00**
passed the fresh fifty-minute wall-clock boundary and **3000.015** monotonic
seconds. All eighteen measurements and fifty-four cold profiles are retained.
Its three assertion failures concern raw scrollTop, not a proven TOC/GC/KaTeX
cause. Independent mounted evidence distinguishes legitimate whole-turn rebasing
from real backwards movement missed by the old wheel-only comparator.
Measurement **v4** uses shared connected real DOM anchors on every frame and
wheel sample, preserves raw reversals/all frames/long tasks, and retains the
original **2/34/150/250/40/120** budgets and **30×120px +34ms** inputs.
[Diagnostic result](docs/evidence/reliability-2026-11-14/ci-runtime-frame-diagnostic-result.json)
is not release acceptance. Only tests/fixtures and owned documentation changed;
no scheduler or production action. The two authorized old-import cancellations
are complete and are not reused for later imports.

Preceding repair **`7f8a6425a1d3b9f5c255925ce55340a406a3e063`** is selectively committed
and pushed: nineteen task files, thirteen unrelated files byte-preserved and
unstaged. Exact full CI **`43483733253`** was confirmed at
**02:33:11.802991 +08:00**; the first read at **03:23:11.814857 +08:00**
respected the 50-minute wall-clock/monotonic boundary. API hit its original
45-minute full-suite limit; Web's conflict-recovery test timed out waiting for
a nonexistent nested-footer `contentinfo` landmark. One cancellation request at
**03:26:36.093662 +08:00** was independently confirmed **03:27:03.210582**.
Settings is cancelled/incomplete; its retained log also contains one real
pagination failure (20 rather than 21 unique IDs across two changing snapshots).
Both release jobs executed zero steps.
Three existing job logs and two official diagnostic ZIP digests are verified,
not deployable artifacts. No repeated cancellation, scheduler or deployment.
The [single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) owns the focused
repair, evidence and local test limitations; production is unchanged.
The focused repair preserves strict retention checks while avoiding unnecessary
full-heap GC, scopes comparison to the actual nested footer, and waits within
the existing 20-second boundary for the original insertion's materialization
before pagination. Final selected API/PG regression passes **39**; a fresh full
exact-source CI is still required, not inherited from any earlier run.
Mounted editor **102**, Node UX **2510**, CI scripts **62**, security/PWA unit
tests **20**, lint/typecheck and a fresh **548-input** same-installed-dependency
isolated build pass. Final **1391** inputs and thirteen protected files are
verified; the owned test PostgreSQL is stopped with its data retained.
[Repair provenance](docs/evidence/reliability-2026-11-14/ci-probe-pagination-verification.json)
is selected local evidence, not release acceptance.

Preceding API fixture-port repair **`5fcb835b23bb76779f203519ce6346422544e14a`** was
selectively committed and pushed. Exact full CI **`43459604614`** was dispatched
at **00:07:59.560391 +08:00**; the first read at
**00:58:03.927117 +08:00** respected the 50-minute boundary. API and reading
comparison succeeded, Web failed, and Settings reached its original 60-minute
job limit after four failures. No cancellation request was sent for this run;
both release jobs were skipped. Recovery-test and exact synthetic-task closeout
repairs are locally verified; the new full CI above does not inherit its results.
No deployment is claimed.
The [single ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) owns progress;
thirteen unrelated files remain preserved, and no scheduler was created.

Two later, separate November14 instructions authorized safely ending the old
stalled import and a different newly stalled import before CI completion.
Both rolled back through the old worker's own failure path; all source bytes
were hash-verified and retained. The latest independent **00:44:39 +08:00**
snapshot had no active/queued tasks, leases or lock waits and a fresh idle
heartbeat. Services/configuration/volumes remain unchanged; this is incident
recovery, not deployment or a permanent fix to production's legacy code.

Focused repair **`a8d859b`** was committed and pushed, but was not dispatched.
Pre-dispatch validation found that API CI's default PostgreSQL port conflicted
with the guarded synthetic scan fixture. The follow-up confines API quality to
the existing dedicated **65438** port; all six jobs and every other workflow
field/bound remain unchanged. The same **39** cases pass on that owned port,
and CI fixture/source checks pass **62**. Exact-source CI is still required.

Fixture repair **`2ae0ed0ff26d1bc4cfe49b617cb6a08981f99a51`** is selectively
committed and pushed. Full CI **`43436935411`** was first read at
**22:38:46.069844 +08:00**, after the fresh 50-minute boundary. Web failed;
one cancellation was requested at **22:39:58 +08:00** and independently confirmed.
Settings had five pre-cancellation failures, not a 60-minute timeout; release
jobs never started. The focused repair passes API/PG **39**, source contracts
**9** and five rejection controls. It preserves synthetic-task/source receipts
and the original worker/gate bounds. A fresh **548-input** same-installed-dependency
isolated build passed; the old build was not inherited. Full CI is required; no deployment.

Repair **`829e1b794a795e4bee9a456717825089e88dd354`** is selectively committed
and pushed. Full CI **`43424349497`** failed API/Web and was cancelled at the
user's request, confirmed **21:14:35 +08:00**. The first valid result read at
**21:12:16 +08:00** respected the 50-minute boundary; the initial TLS read
failure is retained. Four test-fixture repairs now pass selected regression:
API/PG **34 passed / 4 Windows POSIX skips**, mounted editor **99** and **20**
exact Unicode repetitions. Application/workflow/deploy code and all **548**
previously built Web inputs are unchanged. Fresh full CI is still required;
no deployment is claimed. The preceding candidate `adc80ac` and
full CI **`43389645130`** failed: API/Web failed, Settings reached
its original 60-minute timeout, and downstream release jobs were skipped.
The first read at **16:48:50 +08:00** respected the 50-minute minimum.
CI-blocking repairs now pass local regression: PostgreSQL modules, 99 mounted
editor scenarios, twenty picker repetitions, twelve scan-recovery groups,
2591 Node cases and the 548-input isolated build. The editor repairs address
both initial-value replay and repeated header history commands, not merely
picker deduplication. The single ledger owns evidence and limitations;
no new accepted CI or deployment is claimed. Thirteen unrelated dirty files
remain byte-identical and unstaged. Waiting-period production checks found a
legacy import/progress/heartbeat lock chain and capacity risk; they are not fresh
release admission. Do not force-restart that import into automatic replay.

The user has now authorized implementation of the four-block reliability plan.
The earlier pause below remains historical; it does not prohibit this local work.
The [single current ledger](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md) owns
implementation, regression evidence and outstanding acceptance items.

- Source snapshots/exact content baselines, original-request receipts, multiple
  references and missing-file editing are implemented locally.
- The worker now supervises one fresh execution process with an independent stop
  record, bounded auxiliary writes, business checkpoints and outcome reconciliation.
- Candidate schema head is **`20261112_0061`**; production remains **`3564cbf /
  20261108_0060`**. This work does not inherit any earlier CI result.
- Local synthetic/API/PostgreSQL/browser checks are recorded in the ledger.
  Linux combined-process320/640MiB and the full original frame matrix await
  a successful full repair CI. Physical tablet and host-backup restoration remain
  **not accepted**; the user will perform remaining acceptance.
- Preserve earlier M/N/O edits and evidence. The November 12 follow-up authorizes
  one local checkpoint commit and continuation of the next batch, without waiting
  for CI. No push, CI dispatch, deployment, production cleanup or real-user-source
  replay is authorized by this checkpoint.
- Checkpoint **`a0faa85`** preceded the following administrator batch, now included
  in `adc80ac`. The batch adds Root's on-demand execution stop/result-check flow, exact execution
  fencing and atomic audit receipts; account-deletion interruption retains its
  original recovery path. No CI or production action was performed.
- The November13 continuation adds owner-task interruption recovery: existing
  cancellation permissions, batch-deletion checkpoint/receipt preservation and
  independent stopping in Tasks/noise scans. The same ledger owns verification
  and recovered working preferences. The subsequent release authorization
  supersedes the earlier local-only commit restriction; the exact-source CI
  above failed and is not accepted.

## Small-host goal closeout — 2026-11-12

**Paused for the user's next decision, not declared complete.** One current
[status / completed areas / remaining route](docs/system/SMALL_HOST_IMPROVEMENT_STATUS.md)
replaces the repeated running summaries. Historical sections below are provenance.

- Production remains `3564cbf`; schema `20261108_0060`.
- Committed candidate `7a4d61b` (A–L): exact CI `43025451379` passed all six jobs,
  not deployed. Later work does not inherit that result.
- M/N/O and the latest heartbeat skip-lock correction remain uncommitted.
  Their local results and limitations are in the overview; exact CI is pending.
- The November12 authorized queue recovery finished: one blocked import safely
  failed with its two source files hash-verified, two waiting exports completed,
  no active tasks or lock waits, worker heartbeat resumed. No restart/deployment,
  direct task-row rewrite, user-file deletion or automatic import replay.
  [Incident receipt](docs/execution/SERVER_QUEUE_RECOVERY_2026-11-12.md).
- Stop new exploration, commits, CI, deployments and cleanup after this closeout;
  preserve the user's work and evidence. The old continuous-work instructions
  below do not override the latest request to stop and summarize.

## Current release — recoverable operations — 2026-11-11

Application **`3564cbfdc1157cddcec53e85462b8e0a410fc4a2`**, exact CI
**42828329240**, six jobs/five official artifacts independently verified.
Deployed **November11 00:08:06 +08:00**; schema **20261108_0060** unchanged.
Ordered import recovery, retained stop/resume, source repair, quiet table/image
feedback, touch-boundary loading and explicit cross-device handoff are released.
Runtime health/images/config preservation passed; one later malformed static
Server Action request produced a retained warning, not a clean-log claim.

The separately approved A–D cleanup is complete. **Exactly one** verified backup
remains: **`chat-reader-20261110T155821Z`** (November10 23:58:21 +08:00).
Current images and that backup's matching recovery images remain; no direct
old-worker rollback, scheduled purge, production config replacement or user ZIP
replay. Successful sources, the recent failed source and live data are protected.
[Release, cleanup and eighteen-requirement receipt](docs/execution/RECOVERABLE_OPERATIONS_RELEASE_2026-11-11.md) /
[machine evidence](docs/evidence/release-2026-11-11/recoverable-operations-deployment-summary.json).
Physical tablet/production authenticated UI and backup restore/off-site recovery
remain unverified. Follow-up is a local documentation commit, not another CI or deployment.

Earlier candidate runs are retained in the
[implementation ledger](docs/execution/RECOVERABLE_OPERATIONS_2026-11-10.md).
All older release/backup counts below are historical; this section is authoritative.

## Previous release — reading interaction / missing ZIP assets — 2026-11-09

Application **`865b0a6e381bb3d5c2afba06b5c3aa4c59a61092`**, full CI
**42594459199**: six jobs, five official artifacts and independent acceptance.
API6199, Web Node2175, Web14 gates, Settings470+restore1, Reader19 groups,
candidate performance9, original64+12+4 traces and cold Viewer, five real-memory cases.
Formula reading, canonical header/tags, focus tools, timed Return and nonblocking
missing-asset ZIP imports are deployed; no migration/offline format change.
Final maintenance **18:48:16–18:55:46 +08:00**; runtime recheck **18:56:43**,
backup/preservation **19:01:13**. Schema **20261108_0060** unchanged.
First maintenance safely aborted on task-verifier mount-order/JSON comparison;
old services restored before corrected preflight/redeployment. Full history in
[receipt](docs/execution/READING_INTERACTION_ZIP_RELEASE_2026-11-09.md).
Three verified backups and three image generations remain, no cleanup/direct
rollback. Final free-space snapshot **7,819,320 KiB**. Original config/PG retained.
No real-user ZIP replay or authenticated production UI acceptance.
The candidate/pending/previous-current sections below are historical checkpoints;
this release and receipt supersede their status, not their preserved evidence.


## Release candidate — reading interactions / missing ZIP assets — 2026-11-09

Candidate: formula-cost virtualization, scoped hover/geometry reads,
canonical current-message header/title tag editing, focus-mode search and
timed Return presentation; missing ZIP resources import as honest fileless
attachments with warnings, without bypassing integrity/scanner/source checks.
No migration or portable/offline schema change. Local static/synthetic checks
and limitations: [implementation record](docs/execution/READING_INTERACTION_ZIP_FIXES_2026-11-09.md).
Local lint/typecheck, 2174 Web cases, 186 API cases (3 Windows symlink skips),
13 Reader and 12 Viewer browser groups passed. Full Next build passed in a
task-local, source-hashed copy with the same installed dependency versions;
earlier cross-drive/junction build failures remain in the record.
Full PWA/64-frame CI remains unrun.
The current release below is unchanged. The subsequent user goal authorizes
completion review, corrections, commit/push and full CI through successful
deployment. Each dispatch requires a fresh **50-minute minimum before the
first status read**; no schedules or real-user source replay.
[Review](docs/execution/ux-audit-reading-interaction-zip-2026-11-09.md)
identified missing CI wiring and incomplete language/theme cross-coverage;
the additional required browser gate does not replace the original matrix.

## Current release — bounded ZIP and reading tools — 2026-11-09

Current application **`d61b9c69004c3c482fd915fd6f77481fa1920ae7`**, full CI
**42522644855**: all six jobs, five artifacts, 14 Web gates and five real-memory
cases independently accepted. Production single head/current **20261108_0060**.
Maintenance **05:55:56–06:03:02 +08:00**; independent runtime check **06:03:30**,
backup/preservation recheck **06:06:22**. API/Web/PostgreSQL healthy, worker alive_idle.
Original production configuration, PostgreSQL and seven other containers unchanged.
Two verified backups and two image generations remain; **no direct rollback** to
the old worker after v2 drafts/0060. Available-space snapshot: **10,756,356 KiB**.
No cleanup, local application tests or user-ZIP replay; CI heartbeat is paused.
[Release receipt](docs/execution/BOUNDED_ZIP_IMPORT_RELEASE_2026-11-09.md) /
[contract](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md).

**Historical release checkpoints below:** the November 7–8 production/candidate,
pending-CI and former authorization statements before “Project and source map”
remain provenance, not current release instructions. The current section above
supersedes them; existing user-written cleanup history is retained verbatim.


Last synchronized: **2026-11-08**. Current facts and verification boundaries only;
dated implementation, CI failures and release narratives belong in execution records.
Start with [AGENTS](AGENTS.md), then [documentation navigation](docs/index.md).

**Additional unreleased candidate (2026-11-08):** disk-backed ZIP import,
message-indexed internal draft v2, async recovery and durable resource waiting.
Candidate migration **0060** adds queue eligibility fields; production remains
**0059**. On November 8 the user authorized committing this candidate and
submitting it with local reading-tools commit `2bb6ef0` to full CI on `master`.
CI acceptance is pending; no deployment or user-ZIP replay is authorized.
Static and pending runtime gates are separated in the
[record](docs/execution/BOUNDED_ZIP_IMPORT_2026-11-08.md) and
[contract](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md).
The user's existing local reading-tools commit and unrelated changes are preserved.

## Current release — natural image sizing

**Unreleased local candidate (2026-11-08):** compact image slider and
once-only adaptive-import fit; reorganized Reader tools, read-together tabs,
location bookmarks/contextual exports and private tag management. Static checks
have passed at review checkpoints; full exact-source CI and visual acceptance
are still pending. The November 8 completion audit found seven source-level
gaps; the user then authorized targeted corrections (draft guards, real-line
capture, manual-upload/default-fit semantics, search destinations and annotation
filter/export context). Corrections are in local checkpoint `2bb6ef0` and
require runtime/visual acceptance. The subsequent November 8 instruction
authorizes pushing that commit together with the bounded-ZIP candidate and
dispatching full CI once; it does not authorize deployment or automatic polling.
This does not change the production release below.
[Candidate contract](docs/system/READING_TOOLS_CONTRACT.md) /
[verification record](docs/execution/READING_TOOLS_2026-11-08.md).
[Audit](docs/execution/ux-audit-reading-tools-completion-2026-11-08.md) /
[correction record](docs/execution/READING_TOOLS_AUDIT_FIXES_2026-11-08.md).

Exact **`897ba788fd89e18c9634ca2271ba6146339939a0`** passed full CI
**`42371615326`** and was deployed after the user's separate “成功，部署”
authorization on **2026-11-07**. Source-bound original geometry, one saved
percentage, natural wrapping and width-preserving long-image folding replace
fixed preview cells. Controls commit on release; Viewer zoom measures intrinsic
CSS pixels. Optional offline v3 geometry preserves Dexie v2 and older packages.
The Skill panel retains its opening-language query hint while labels localize;
all three controlled preference-hydration regressions passed.
[Current contract](docs/system/IMAGE_READING_STABILITY_CONTRACT.md) /
[implementation and CI history](docs/execution/IMAGE_NATURAL_FLOW_2026-11-07.md) /
[release receipt](docs/execution/IMAGE_NATURAL_FLOW_RELEASE_2026-11-07.md).

All six jobs and five official artifact ZIP digests/content checks passed.
Reading/image cases **35/35**, original **64** frame traces plus **12** collapse,
**4** passive-wheel guards and a cold Viewer shell trace passed without relaxing
thresholds. API **6078 passed / 3 optional skipped**, Web Node **2111/2111**,
Web gates **14/14**, Settings **466/466** plus isolated restore **1/1**,
performance baseline/candidate **9/9**, exact-image **320 MiB** memory gate passed.
Synthetic CI is not authenticated production UI or physical-device acceptance.

## Release and runtime

Maintenance lasted **21:31:35–21:38:56 +08:00** (7m21s). Independent runtime
recheck passed at **21:39:40**; backup/preservation recheck completed at
**21:40:37**. No migration or Dexie upgrade; existing offline copies retain their
own snapshots. Only API/worker/Web were recreated from verified CI images.

| Boundary | Verified snapshot |
| --- | --- |
| Source / branch | Existing `master`; deployed application source `897ba788fd89e18c9634ca2271ba6146339939a0`; subsequent documentation-only receipts are not new application releases |
| Accepted / deployed-source CI | `42371615326`, attempt 1; six jobs and all five artifact contents passed after the 50-minute first-read gate |
| Production / retained rollback images | `897ba78` only after separately authorized November 8 cleanup; four current role tags and verified current archive retained; no direct local rollback |
| Runtime recheck | API, Web and PostgreSQL healthy; worker `alive_idle`; canonical HTTPS health and login return 200 |
| Database | Production single head/current `20261105_0059`, unchanged this release; prior private-search backfill remains committed, 52/52 |
| Verification / delivery | Stopped-writer five-component backup `chat-reader-20261107T133202Z` independently reverified after November 8 cleanup; original release attachment audit 390/390 hashes, zero issues. No local application tests, production build or raw ZIP replay |

The deployed release adds natural image sizing, explicit pixel/column feedback,
offline geometry snapshots and unified reading compensation, retaining the
consolidated authentication/offline and recovery consistency work, bounded small-ZIP memory path and structured failure/retry
handling. Qualifying single-document archives use 192 MiB effective-free admission,
a 128 MiB reserve and a 64 MiB workspace-growth budget; other imports keep standard
admission. Real exact-image 320 MiB worker CI is not proof of success on user data.
[Release receipt](docs/execution/IMAGE_NATURAL_FLOW_RELEASE_2026-11-07.md) owns official
artifact hashes, OCI/config identity, stopped-writer backup, deployment and preservation
evidence. [Adaptive ZIP contract](docs/system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md)
owns qualification and compatibility details.

The deployment initially retained three backups and three image generations.
On **2026-11-08**, the user separately approved latest-only retention and all
items in the reviewed cleanup table. Only `chat-reader-20261107T133202Z`,
the four current `897ba78` role tags and its verified image archive remain for
Chat Reader. Two older backups, eight old role tags, twelve old transfer
archives, four inactive VS Code Server versions and bounded caches were removed.
Mixed-transfer receipts/helpers were preserved and hashed; logs, business data,
volumes, unrelated images and the live VS Code launcher were not removed.
The old rollback pointer was archived, not falsely replaced with the current
revision. **No direct local rollback remains**; restoring an older application
requires reacquiring verified exact images and fresh stopped-writer/job/data
checks. Never automatically downgrade.
Independent check **2026-11-08 01:42:13 +08:00**: **66% used,
13,680,388 KiB available**, an observed increase of **9.78 GiB** from the
pre-cleanup snapshot. All eleven container identities/start times/restart counts,
mount sets, runtime configurations and volumes were unchanged. Retained backup
SHA/tar/PG TOC and current image-archive verification passed; this is not a
restore drill or redundant/off-site protection.
[Cleanup receipt](docs/execution/KING_STORAGE_CLEANUP_2026-11-08.md).
Future releases need fresh capacity admission, not automatic cleanup or reduced budgets.
Capacity and aggregate data counts are time-point
observations, not invariants. Writers resumed after deployment; do not claim all
canonical row counts stayed unchanged or restore data to make them match.
Production environment/Compose/Nginx and PostgreSQL were not replaced.

## Project and source map

| Area | Authority / entry |
| --- | --- |
| Runtime stack | Next.js **16.4.1**, React **19.2.8**, TypeScript; FastAPI, SQLAlchemy, Python 3.11+; PostgreSQL 16 |
| Dependencies | `pnpm-lock.yaml`, API `requirements-{runtime,test,build}.lock` with hashes; Corepack + pnpm **9.15.4**; Web CI/image Node **22.13.1** |
| Web | `apps/web/app/`, `features/`, `components/`, `lib/`; browser checks in `apps/web/e2e/` |
| API | `apps/api/app/main.py`, `api/routes/`, services/models/schemas; `apps/api/tests/` |
| Worker | `apps/api/app/workers/import_worker.py`; one concurrent background job |
| Data | PostgreSQL and `apps/api/alembic/versions/`; `schemas/` is reference material |
| Delivery | `.github/workflows/build-release-images.yml`, `docker-compose.production.yml`, `deploy/` |
| Detailed facts | [System index](docs/system/README.md), [API](docs/api-reference.md), [testing](docs/testing.md) |

The browser uses same-origin `/api/*`; Next forwards through `API_INTERNAL_URL`,
which matters at build time as well as runtime. Current canonical PostgreSQL data,
Alembic and code are rendering truth; raw imports and Continuation files are not.

## Stable product boundaries

| Area | Required behavior / current capability |
| --- | --- |
| Import | Adaptive JSON/Markdown/ZIP and separate `.cr` restore; preview and explicit commit precede worker canonical writes; never silently retry a user's source |
| Reader | Owner, public Share and Offline retain separate access; complete turns, stable real DOM anchors and no programmatic-scroll-as-user-scroll |
| Reading UX | Conversation favorites use a star beside search; existing `reading-list` route/API/data stay compatible; keyboard/help, collapsible sidebar and geometry corrections are deployed, not universal device acceptance |
| Rendering | Rich Markdown policy **v13**: bounded sanitized static HTML/details/media, Obsidian callouts/highlights and existing GFM/math/code; no arbitrary HTML/script execution or claim of all Obsidian plugins |
| Collections | Owner-scoped favorites/read state, saved searches, private annotation inbox, tags, new-message baseline and bounded read-only comparison; synthetic-example entry removed |
| Offline | `/library`, Dexie **v2**, package **v3**; retain v1/v2/v3 reads and existing device data; failed replacement keeps the last readable copy |
| Accounts | One deployment-provisioned administrator plus isolated users; private owner UUID comes from the session; explicit public Share remains capability/password scoped |
| Device boundary | Explicit trusted-browser permission keeps downloaded copies readable after online expiry; new/unupgraded devices retain legacy protection; explicit revocation/local lock and account switching still fence access |
| Context | Current/Index view, edit and drop beside annotations; saves retain the other member and latest three snapshots; no semantic validation/candidates/adoption |
| Context exchange | Conversation-scoped `.context.zip`; return does not modify Raw/assets; restricted/Share exports exclude private Continuation |
| Source tables | Rendered table/Markdown editing uses bounded paging, stale/pending guards and one undoable CodeMirror transaction; historical focused tests do not prove arbitrary extreme-table performance |
| Skills | ZIP/Markdown upload and replacement with user-supplied defaults; no Skill viewer/editor/history UI, uploaded-script execution or application model calls |
| Archives | Personal v1/system v5 accept additive `user_features_version:1` for collections and reading baselines; old formats remain readable; sessions, device trust, browser drafts and Share links are excluded |
| Cleanup / sync | Default KEEP, explicit source-bound review and versions; revision/outbox/conflict recovery; remote positions do not force Reader jumps |
| Recovery | Unknown writes require explicit read-only result checks; failed refresh does not undo confirmed writes; browser downloads differ from retained server tasks |

Detailed behavior and limits live in [product](docs/product.md),
[feature inventory](docs/system/FEATURE_INVENTORY.md),
[rich Markdown](docs/system/AI_RICH_MARKDOWN_CONTRACT.md),
[Context](docs/system/CONTEXT_PACKAGE_CONTRACT.md) and
[data/storage](docs/system/DATA_AND_STORAGE.md).

Implementation, measurements, review and CI receipts:
[comprehensive optimization](docs/execution/COMPREHENSIVE_OPTIMIZATION_2026-11-05.md),
[recovery/consistency follow-up](docs/execution/RECOVERY_CONSISTENCY_2026-11-05.md).
Current cross-module behavior:
[optimization contract](docs/system/COMPREHENSIVE_OPTIMIZATION_CONTRACT.md).

## Pending verification and operational limits

- **Original user ZIP:** production retry and canonical import result await an
  explicit user retry; deployment did not silently re-import it.
- **Real 47-conversation offline update:** bounded per-conversation recovery is
  deployed and CI-tested; the actual user download/update has not been repeated.
  See [diagnosis](docs/execution/OFFLINE_LARGE_PACKAGE_DIAGNOSIS_2026-11-01.md).
- Authenticated production UI, physical clipboard, screen-reader/real-device
  interactions and sustained load remain unverified. A real pg_dump/pg_restore
  drill against isolated synthetic PostgreSQL/asset data passed on 2026-11-05;
  this does not establish recovery of a production backup or off-site recovery.
- Scanner-disabled attachments are **unscanned**, not safe. Bounded previews are
  not hostile-document certification. Device quota/eviction remains a risk.
- Server-local backup points may share hardlinks; independent off-site recovery
  and scheduled backups remain unconfigured in the verified release snapshot.
- SMTP is unconfigured in the verified release snapshot; administrator reset
  grants remain available. Source-editor drafts now survive reload in the
  account-scoped browser store; other unknown-write/draft protections remain
  scope-bound, not a universal promise of crash durability.
- Noise detection is bounded recognition, not exhaustive Markdown/adapter parity
  or a universal latency/RSS guarantee. [Risk contract](docs/system/KNOWN_ISSUES_AND_UNCERTAINTIES.md)
  owns detailed limits and preserves older checkpoint provenance.

## Work and verification boundary

Follow the command and temporary-directory rules in [AGENTS](AGENTS.md).
Use process-local TEMP/TMP under `C:/Users/86182/Desktop/wkkk/<task-name>`.
Do not modify user imports, production volumes/configuration or unrelated residues.
The server operational checkout is dirty: do not pull/reset it or replay completed
release helpers; future releases need exact-source staging and fresh preflight.

Documentation/governance closeout and the subsequently approved bounded local
cleanup are complete. Only the merged local branch and reviewed regenerable
caches/empty directory were removed; no remote branch or production data changed.
The later image/reading plan includes all seven follow-up audit items and
commit/push on existing master. Each submitted run obeyed its fresh minimum
50-minute first-read boundary except explicit user-reported failure diagnoses.
Exact `897ba78` is fully green. The subsequent explicit “成功，部署” request
authorized the accepted release above; deployment and independent recheck are complete.
The CI recheck remains paused; no schedule was created or resumed.
The later November 8 cleanup was separately authorized and is complete; it does
not authorize future deletion, automatic retention changes or replaying the user's source ZIP.
The unrelated `apps/web/tsconfig.tsbuildinfo` modification and release/test
evidence remain preserved.
[Closeout receipt](docs/execution/KNOWLEDGE_CLOSEOUT_2026-11-04.md) records checks,
six-facet status, post-report approval and the verified cleanup result.

## History

The [pre-closeout state](docs/archive/PROJECT_STATE-history-2026-11-04.md) preserves
all earlier checkpoint text with source hash and rebased links. Use the
[execution index](docs/execution/README.md) and
[documentation inventory](docs/documentation-inventory.md) for dated evidence.
Historical “local-only”, “uncommitted” or “next action” instructions are not current
work orders and do not override the runtime/authorization boundaries above.
