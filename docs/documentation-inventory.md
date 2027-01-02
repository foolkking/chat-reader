# Markdown 文档台账

2027-01-02 补记 Reader `v0.1.88` 签名宿主部署、双域匿名探测、卷与附件只读核验，以及未做生产回退/登录态验收的边界，见 [部署记录](deployment.md#production-88) 和[脱敏证据](evidence/production-deploy-2027-01-02/reader-v0.1.88.json)。同步项目状态、网页更新状态和深度优化清单。

2027-01-02 补记任务中心离线任务失败结果分页，记录长/短受影响列表在 375px 下的可达性与键盘验证；复核插件授权安装页全部 15 项 E2E。无 API 的既有集成用例失败单独保留，未标成全量通过。见[任务中心证据](execution/DEEP_OPTIMIZATION_2026-12-30.md#task-pages-jan)及[插件安装页证据](execution/DEEP_OPTIMIZATION_2026-12-30.md#installer-cache-jan)。

2027-01-02 复核 03.01 固定投影快照边界：现成单测要求显式隔离 PostgreSQL；本机服务无凭据无法安全使用，一次性回环 PG 集群下运行又未推进，已停止且未据此标记通过。线上历史截点仍缺，见[清单证据](execution/DEEP_OPTIMIZATION_2026-12-30.md#projection-local)。

2027-01-02 记录[插件正式发布、搜索快照与未合入的并发实验](execution/DEEP_OPTIMIZATION_2026-12-30.md#closing-jan)、[备份连接与恢复核验](execution/DEEP_OPTIMIZATION_2026-12-30.md#serve-jan)和[阅读测量取证](execution/DEEP_OPTIMIZATION_2026-12-30.md#frames-jan)。同步 `system/CORE_BACKUP.md`、`system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md`、`system/ONLINE_UPDATES.md` 和传输文件清理说明。

2027-01-01 更新[插件 0.3.32 与桌面结果](execution/DEEP_OPTIMIZATION_2026-12-30.md#retry-jan)、[索引复用和队列](execution/DEEP_OPTIMIZATION_2026-12-30.md#index-jan)、[程序切换与回执](execution/DEEP_OPTIMIZATION_2026-12-30.md#switch-jan)、[六组大包](execution/DEEP_OPTIMIZATION_2026-12-30.md#extra-jan)、[集中并发](execution/DEEP_OPTIMIZATION_2026-12-30.md#burst-jan)和[阅读定位](execution/DEEP_OPTIMIZATION_2026-12-30.md#jump-jan)。同步 `system/BROWSER_EXTENSION.md`、`system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md`、`system/ONLINE_UPDATES.md` 和 `system/FRONTEND_ARCHITECTURE.md`。

2027-01-01 更新[插件暂存、失败恢复及桌面验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#folder-jan)，同步 `system/BROWSER_EXTENSION.md` 和 `system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md` 的暂存合同。

2027-01-01 更新[浏览器插件说明](../tools/browser-extension/reader/README.md)，记录 0.3.31 默认暂存与可选加密目录的授权、清理、无痕及续传边界。

2027-01-01 更新 `f7189663` [完整 CI](execution/DEEP_OPTIMIZATION_2026-12-30.md#build-jan)、[插件暂存和上传](execution/DEEP_OPTIMIZATION_2026-12-30.md#plugin-jan)、[任务公平性](execution/DEEP_OPTIMIZATION_2026-12-30.md#fair-jan)、[并发备份](execution/DEEP_OPTIMIZATION_2026-12-30.md#backup-overlap-jan)和[进度查询](execution/DEEP_OPTIMIZATION_2026-12-30.md#first-feedback-jan)。浏览器上传续签及队列规则见 `system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md`，离线读取和选段复制见 `system/FRONTEND_ARCHITECTURE.md`。

2027-01-01 更新[同提交测试](execution/DEEP_OPTIMIZATION_2026-12-30.md#ci-jan)、[界面和阅读](execution/DEEP_OPTIMIZATION_2026-12-30.md#focus-jan)、[用户数据与过期](execution/DEEP_OPTIMIZATION_2026-12-30.md#data-jan)、[连续操作](execution/DEEP_OPTIMIZATION_2026-12-30.md#journey-jan)、[分片耗时](execution/DEEP_OPTIMIZATION_2026-12-30.md#qualification-jan)及[短查询对照](execution/DEEP_OPTIMIZATION_2026-12-30.md#lookups-jan)。保留首错、轮换与同时负载的区别。

2027-01-01 同步[阅读与 API](system/FRONTEND_ARCHITECTURE.md#reader-navigation)、[合并与复制](system/BACKEND_AND_API.md#merge-and-copy)、[队列与回执](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#worker-queue)、[插件实际包读回](execution/DEEP_OPTIMIZATION_2026-12-30.md#subset-wire)及[容量配对](execution/DEEP_OPTIMIZATION_2026-12-30.md#matrix-4g)。分开记录条件跳过、首次失败和复测。

2027-01-01 同步[排空与前台耗时](execution/DEEP_OPTIMIZATION_2026-12-30.md#queue-drain) · [程序双域演练](execution/DEEP_OPTIMIZATION_2026-12-30.md#program-origins) · [拆分前的依赖和行为基线](execution/DEEP_OPTIMIZATION_2026-12-30.md#structure-baseline)

2027-01-01 同步[普通提交内存准入、执行进程恢复及排队查询](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#ordinary-retry)、[容量驱动入口](system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)及[恢复与并发实测](execution/DEEP_OPTIMIZATION_2026-12-30.md#commit-recovery)。API 回归、运行时间和容量结果分开列出。

2027-01-01 同步[空闲监督器检查](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#idle-probe)、[容量驱动](system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)、[长时观测](execution/DEEP_OPTIMIZATION_2026-12-30.md#idle-observation)和[百人混合负载候选](execution/DEEP_OPTIMIZATION_2026-12-30.md#mixed-burst)，分别记录长期基线和短时干预。

2027-01-01 同步[无痕测试入口](system/BROWSER_EXTENSION.md#opfs-staging)、[浏览器权限、窗口隔离和写满恢复证据](execution/DEEP_OPTIMIZATION_2026-12-30.md#private-window)、状态及导航。普通和无痕测试负载分别记录。

2027-01-01 同步[插件浏览器暂存与清理](system/BROWSER_EXTENSION.md#opfs-staging)、[单仓大包验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#extension-staging)、[托管同机对照和首轮查询分段](execution/DEEP_OPTIMIZATION_2026-12-30.md#paired-worker)、状态及导航。已撤回没有稳定收益的通用模板预加载。

2027-01-01 补充[轻量五人同步实测](execution/DEEP_OPTIMIZATION_2026-12-30.md#hosted-compact-five)、[托管同机对照](system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)、[通用执行模板](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#mixed-template)、状态及导航。启动布局和实际负载分别验收。

2027-01-01 同步[256 MiB 五人轻量对照](system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)、[十个托管作业的原始结论](execution/DEEP_OPTIMIZATION_2026-12-30.md#hosted-baseline)、状态及导航。三档同步压力结果和七项独立回归分列。

2027-01-01 同步[托管容量测试分支与队列统计](system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)、[触发和只读核验](execution/DEEP_OPTIMIZATION_2026-12-30.md#hosted-burst)、状态及导航。保留此前未能创建容器的记录。

2027-01-01 同步[容量工作流](system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)、[矩阵核对和进程准备诊断](execution/DEEP_OPTIMIZATION_2026-12-30.md#burst-selection)、状态及导航。旧触发和轻量启动白名单保持原样。

2027-01-01 同步[插件状态查询](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#plugin-progress)、[实际排队与各阶段查询成本](execution/DEEP_OPTIMIZATION_2026-12-30.md#plugin-progress)、状态和导航。保留读写竞争的旧反例、回执比对及未通过的百人场景。

2027-01-01 同步[多人分轮核验](system/PERFORMANCE_CAPACITY_CONTRACT.md#round-evidence)、[实测回放与异常反例](execution/DEEP_OPTIMIZATION_2026-12-30.md#round-evidence)、状态和导航。区分操作完成、阶段通过、状态未变和真实队列等待。

2026-12-31 同步[清扫依赖、上传取消和离线回收](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#maintenance-imports)、[新进程和整栈验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#maintenance-imports)、状态及导航。保留原始失败、两个平台的链接验证和整组时间代价。

2026-12-31 同步[会话与设备鉴权](system/AUTHENTICATION_CONTRACT.md#session-projection)、[地址与设备隔离、续期和混合操作结果](execution/DEEP_OPTIMIZATION_2026-12-30.md#session-projection)、状态及导航。区分局部收益与百人超时。

2026-12-31 同步[写入回执](system/BACKEND_AND_API.md#write-receipts)、[预备进程诊断](system/OBSERVABILITY_CONTRACT.md#worker-pressure)、[交错提交和运行成本](execution/DEEP_OPTIMIZATION_2026-12-30.md#write-receipts)、状态和导航。保留 Linux 空闲维护失败及编辑响应故障反例。

2026-12-31 同步[普通预览提交、等待和恢复](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#ordinary-retry)、[真实锁竞争与自动重领验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#ordinary-retry)、状态及导航。保留首次上传过期后仍能写入的修复前反例。

2026-12-31 同步[连续预览的内存回收及事务超时](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#preview-reclaim)、[分段观测和两档人数实测](execution/DEEP_OPTIMIZATION_2026-12-30.md#preview-reclaim)、状态及导航。保留普通提交失败和插件分析等待。

2026-12-31 同步[清扫和局部重建的执行依赖](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#derived-models)、[独立进程与混合压力证据](execution/DEEP_OPTIMIZATION_2026-12-30.md#derived-models)、状态及导航。区分局部 CPU、整组耗时与未通过的百人目标。

2026-12-31 同步[手工新建与已有消息的版本处理](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#first-turn)、[PG17 读回与混合请求验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#first-turn-cost)、状态及导航。分开记录准备耗时、并发超时及离线索引依赖。

2026-12-31 同步[更新空间预算与标签验证](system/ONLINE_UPDATES.md#program-space)、[临界值和合成镜像测量](execution/DEEP_OPTIMIZATION_2026-12-30.md#program-space)、状态及导航。区分磁盘采样、预算和真实发行验收。

2026-12-31 同步[程序恢复与版本指针](system/ONLINE_UPDATES.md#program-interruption)、[控制器中断、Linux 和 PG17 验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#program-interruption)、状态及导航。保留 Windows 原生库异常和真实切换待验范围。

2026-12-31 同步[交替任务执行](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#mixed-template)、[父进程复用和实际开销](execution/DEEP_OPTIMIZATION_2026-12-30.md#mixed-template)、状态及导航。保留百人和 Linux 预热失败。

2026-12-31 同步[解析排位与事务](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#parser-turns)、[PG17 和并发验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#parser-turns)、状态及导航。保留百人超时。

2026-12-31 同步[网页更新准备凭据与退回角色](system/ONLINE_UPDATES.md#program-receipts)、[宿主预检与传输包验证记录](execution/DEEP_OPTIMIZATION_2026-12-30.md#program-receipts)、状态及导航。未变更生产登记。

2026-12-31 同步[同时读写](system/PERFORMANCE_CAPACITY_CONTRACT.md#simultaneous-users)、[预览请求交接](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#preview-turns)、[账号额度](system/ADMINISTRATIVE_QUOTAS.md#policy-snapshot)、[每次设备授权](system/AUTHENTICATION_CONTRACT.md#device-polls)、[配对结果与失败](execution/DEEP_OPTIMIZATION_2026-12-30.md#simultaneous-requests)、状态及导航。

2026-12-31 同步[追加校验、路由和清扫交接](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#compact-handoff)、[下载超时与整组对照](execution/DEEP_OPTIMIZATION_2026-12-30.md#compact-handoff)、状态及导航。保留未通过的导入和耗时回退。

2026-12-31 同步[本机附件核验和兼容路径](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#asset-verification)、[首次安装和差分更新对照](execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-browser-cost)、[512 MiB 五人轮换](execution/DEEP_OPTIMIZATION_2026-12-30.md#operations-check)、状态与导航。

2026-12-31 同步[后台进程加载和任务探测](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#cold-executor)、[第 09 组冷启动和整栈对照](execution/DEEP_OPTIMIZATION_2026-12-30.md#executor-research)、状态与导航。分开记录模块节省、整组峰值与仍未通过的操作。

2026-12-31 同步[离开匿名登录队列](system/AUTHENTICATION_CONTRACT.md#leave-admission)、[09.03 交接与取消](execution/DEEP_OPTIMIZATION_2026-12-30.md#admission-cancel)、[多人实测和反例](execution/DEEP_OPTIMIZATION_2026-12-30.md#hundred-users)、入口及项目状态。

2026-12-31 同步[登录与会话](system/AUTHENTICATION_CONTRACT.md#session-pressure)、[容量输入](system/PERFORMANCE_CAPACITY_CONTRACT.md#measurement-boundary)、[09.02 本地验证及整栈对照](execution/DEEP_OPTIMIZATION_2026-12-30.md#login-pressure)、状态与导航。

2026-12-31 同步[服务端制品清扫](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#server-expiry)、[08.09–08.10 验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-expiry)、09.01 观测起点、状态和导航。

2026-12-31 补充[换号和原副本保护](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#account-switch)、[08.07–08.08 验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-accounts)、状态与导航。

2026-12-31 补充[本机切换与空间恢复](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#storage-recovery)、[08.04–08.06 验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-atomic)、状态与导航。

2026-12-31 更新[离线差分更新合同](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#record-updates)、[单对话实包及浏览器验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-changes)、状态与导航。原始规模、多账户和生产另验。

2026-12-31 更新[带附件包回导](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#attachment-bundle)、[交付前复核](system/DATA_ARCHIVE_CONTRACT.md#archive-access)、[跨入口验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-roundtrip)、[单对话离线替换基线](execution/DEEP_OPTIMIZATION_2026-12-30.md#offline-baseline)、导航与项目状态。

2026-12-31 更新[附件巡检与修复](system/DATA_AND_STORAGE.md#attachment-audit)、[边界、配对耗时和回滚验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-audit)、索引和项目状态。将带原件的 CanJSON 回导异常保留在 07.10e。

2026-12-31 更新[暂存与断点](system/ADMINISTRATIVE_QUOTAS.md#staging-space)、[上传故障和恢复验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-disk)、项目状态和索引。分列 Windows、Linux、浏览器和 CI 清册自检。

2026-12-31 更新[调额与原操作恢复](system/ADMINISTRATIVE_QUOTAS.md#recheck-limits)、[离线同步失败与重试](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#sync-rejection)、[额度与回执验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-recheck)、导航和项目状态。保留认证浏览器与离线专项的首次失败及补验记录。

2026-12-31 更新[管理端容量与全站并发](system/ADMINISTRATIVE_QUOTAS.md#capacity-controls)、[三种屏宽下的迁移和恢复验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-admin)、项目状态和导航。标明停用的传输值、继续执行的上限与需要确认的调整。

2026-12-31 更新[导出、下载与恢复](system/ADMINISTRATIVE_QUOTAS.md#export-integrity)、[长选区与实际文件读回](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-export)、导航和项目状态。保留未通过样本、修复与补验范围。

2026-12-31 更新[合并、编辑和批注同步](system/ADMINISTRATIVE_QUOTAS.md#mutation-budget)、[批量附件与同步回执验证](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-edit)、入口和项目状态。区分新装设置、旧值、隔离库回归和整栈测试。

2026-12-31 更新[分享选区、目录和代理合同](system/ADMINISTRATIVE_QUOTAS.md#selection-budget)与[配对样本和回归记录](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-share)，同步导航和项目状态。应用与代理测试分别记录。

2026-12-31 更新[清理范围和插件传输](system/ADMINISTRATIVE_QUOTAS.md#scan-scope)、[普通格式](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-formats)、[跨界实包](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-transfer)、[清理回归](execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-scan)、导航和项目状态。保留夹具失败、真实损坏包和未验项目。

2026-12-31 更新[任务等待与取消](system/BACKEND_AND_API.md#task-waits)、[并发与让出条件](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#worker-turns)、[退出与资源信号](system/OBSERVABILITY_CONTRACT.md#worker-pressure)、[第 06 组本地验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#queue-local)、入口与项目状态。区分准入读数、整栈资源、故障注入与生产情况。

2026-12-30 补齐[局部编辑与统计发布](system/BACKEND_AND_API.md#history-copy)和[并发、回滚及重试验收](execution/DEEP_OPTIMIZATION_2026-12-30.md#history-races)。第 05 组本地十项通过，长追加和资源短缺分项继续跟踪。

2026-12-30 更新[合并与后台拆分](system/BACKEND_AND_API.md#history-copy)、[原生追加和索引](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)及[本地回归、锁与临时空间](execution/DEEP_OPTIMIZATION_2026-12-30.md#history-local)，同步状态与导航。保留未完成的局部编辑与故障验证。

2026-12-30 更新[消息版本和渲染块](system/DATA_AND_STORAGE.md#version-projection)、[容量结算](system/ADMINISTRATIVE_QUOTAS.md#effective-capacity)及[读写配对与旧程序读回](execution/DEEP_OPTIMIZATION_2026-12-30.md#storage-write)，同步项目状态和导航。

2026-12-30 补充[开发版目录和检索分页](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#rank-and-toc)与[查询及编辑开销](execution/DEEP_OPTIMIZATION_2026-12-30.md#storage-local)，同步状态与导航。尾延时和写放大保留在验收范围。

2026-12-30 增补开发版[搜索对账与局部修复](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#projection-review)、[恢复复核](system/CORE_BACKUP.md)、[隔离测试与未决问题](execution/DEEP_OPTIMIZATION_2026-12-30.md#projection-local)。同步[状态](../PROJECT_STATE.md)和[导航](index.md)。

2026-12-30 增补开发版[备份调度与维护](system/CORE_BACKUP.md#backup-retry)和[隔离故障演练](execution/DEEP_OPTIMIZATION_2026-12-30.md#backup-local)。同步[导航](index.md)和[状态](../PROJECT_STATE.md)，区分上传、确认与实际恢复。

2026-12-30 更新开发版[部署流程](deployment.md#database-roles)、[环境变量](system/DEPLOYMENT_AND_ENVIRONMENT.md)、[备份角色](system/CORE_BACKUP.md#backup-role)和[角色演练记录](execution/DEEP_OPTIMIZATION_2026-12-30.md#roles-local)。生产仍按 `.86` 的既有角色运行。

2026-12-30 新增[深度优化清单](execution/DEEP_OPTIMIZATION_2026-12-30.md)，统一追踪十二个专项的范围与验收证据，从[项目状态](../PROJECT_STATE.md)及[导航](index.md)进入。

2026-12-30 补充[逻辑复制切换](deployment.md#production-86-wal)、[生产备份和隔离恢复](system/CORE_BACKUP.md#r2-admission)，同步[网页更新边界](system/ONLINE_UPDATES.md)、[项目状态](../PROJECT_STATE.md)和[导航](index.md)。

2026-12-30 同步 [Reader `.86` 部署](deployment.md#production-86)、[验收与失败记录](testing.md#release-86)、[worker 内存预留](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)、[宿主登记](system/ONLINE_UPDATES.md)及 [R2 单份归档余量](system/CORE_BACKUP.md#r2-admission)，更新[项目状态](../PROJECT_STATE.md)和[导航](index.md)。

2026-12-30 补充[离线资料库的选择范围、批量清理和状态重试](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#copy-management)。

2026-12-29 记录[生产在线维护](deployment.md#production-85)及开发分支的[个人搜索写入与空闲进程策略](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)、[内存与任务耗时对照](testing.md#idle-20261229)。生产继续运行 `.85`。

2026-12-29 补充[三档实测与同机 ZIP64 对照](testing.md#core-4076ed7e)、[Reader `.85` 双域部署](deployment.md#production-85)、[宿主登记与快切边界](system/ONLINE_UPDATES.md#manual-registration)和 [R2 容量核对](system/CORE_BACKUP.md#r2-admission)。同步[项目状态](../PROJECT_STATE.md)及[导航](index.md)，保留 `.84` 记录。

2026-12-29 同步[导入容量检查](system/ADMINISTRATIVE_QUOTAS.md#import-minimum)、[宿主登记接纳](system/ONLINE_UPDATES.md#manual-registration)和 [R2 暂存及容量检查](system/CORE_BACKUP.md#r2-admission)，在[项目状态](../PROJECT_STATE.md)和[导航](index.md)区分开发能力与生产状态。

2026-12-29 同步[项目状态](../PROJECT_STATE.md)、[生产部署](deployment.md#production-84)、[更新和回退](system/ONLINE_UPDATES.md)及[导航](index.md)。区分双域实测、隔离签名演练和实际宿主的旧登记。

2026-12-29 在[测试记录](testing.md#core-c5a531ff)区分同机对照、集中登录和轮换写入，补充两档扩容及 ZIP64 恢复。同步[批写的容量结算](system/ADMINISTRATIVE_QUOTAS.md#effective-capacity)和[导航](index.md)。

2026-12-29 记录[新增正文基线的差量写入](system/READING_TOOLS_CONTRACT.md#new-message-baseline)、[十万条以上读回、接续提示计时和低内存复测](testing.md#large-reading-baseline)。接口和归档结构保持不变。

2026-12-29 记录[低内存导出互斥、容量失败、集中登录与跨时区管理回归](testing.md#compact-download-workspace)，区分修复前整栈观测和本地复验。

2026-12-29 补充[管理员设置整批校验、快照恢复和账户容量读回](system/ADMINISTRATIVE_QUOTAS.md#effective-capacity)，说明 Context 服务端账户额度与独立 Skill 默认值的适用范围。沿用已有接口与数据结构。

2026-12-29 同步[程序更新确认及回执恢复](system/ONLINE_UPDATES.md#confirm-program-job)和[三档容量、集中登录与更新面板回归](testing.md#runtime-690edc91)。

2026-12-29 同步[账户选择器的分页和权限](system/ADMINISTRATIVE_QUOTAS.md#account-picker)、[归档进度的事务边界与实测](testing.md#archive-queue-20261229)。接口沿用管理员目录，完整视图仍为默认值。

2026-12-29 同步[独立文本来源](system/ADAPTIVE_IMPORT_CONTRACT.md#standalone-transcript)、[上传代理与部署选项](deployment.md#stream-api-requests)和[大文件复测](testing.md#standalone-transcript-20261229)。

2026-12-29 同步[附件失败与重试](system/ADAPTIVE_IMPORT_CONTRACT.md#attachment-recovery)、[插件任务提示](system/BROWSER_EXTENSION.md#attachment-recovery)、[完整 CI、容量和多人测量](testing.md#capacity-dbdbd73e)、项目状态和导航。

2026-12-29 同步[批量 ZIP 识别与回导](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#canjson-batch)、[导出和导入入口](system/USER_FLOWS.md)、[完整 CI 基线和本地复测](testing.md#batch-reimport-20261229)、项目状态和导航。

2026-12-29 同步[阅读位置与批注恢复](system/READING_TOOLS_CONTRACT.md#restored-reader-locations)、[接续索引在副本中的跳转](system/CONTEXT_PACKAGE_CONTRACT.md#restored-index-links)、[三档容量、并发和完整 CI](testing.md#capacity-76b8160f)、项目状态和导航。

2026-12-29 在现有合同补充[整包目标核对](system/CONTEXT_PACKAGE_CONTRACT.md#return-target)和[阅读请求时机](system/READING_TOOLS_CONTRACT.md#owner-turn-history)。[测试口径](testing.md#reader-return-20261229)区分隔离功能验收、同机对照和采样成本。

2026-12-29 更新[离线启动依赖](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#offline-shell-dependencies)、[换账号冷启动](testing.md#shell-return-20261229)和[接口实测范围](testing.md#api-operation-cases)。

2026-12-29 同步[接口与用例核对](testing.md#api-operation-cases)、[归档对象计数与重试](system/ADMINISTRATIVE_QUOTAS.md#archive-object-limits)、[整栈对照与末页刷新验证](testing.md#catalog-recovery-20261229)、项目状态和导航。

2026-12-28 补充[分析等待与恢复](system/ADAPTIVE_IMPORT_CONTRACT.md#analysis-recovery)和[附件目录筛选与归属](api-reference.md)。

2026-12-28 更新[部分消息导出、历史目录和笔记引用](system/USER_FLOWS.md#exact-export-selection)、[直下与后台请求](api-reference.md)及[分片偏移、来源顺序和降额后核对](system/ADAPTIVE_IMPORT_CONTRACT.md#web-import-parts)。

2026-12-28 更新[阅读预渲染](system/READING_TOOLS_CONTRACT.md)、[匿名排队](system/AUTHENTICATION_CONTRACT.md#waiting-before-password-submission)及[同机滚动和排队验证](testing.md#reader-wheel-poll-20261228)。

2026-12-28 补充[Chrome 无痕和 Edge InPrivate 的授权、存储与撤销](system/BROWSER_EXTENSION.md#private-windows)及分发兼容边界。

2026-12-28 同步[目录移动和键盘焦点](system/USER_FLOWS.md#sidebar-drop-placement)及[离线重复定位、同机大包和多人等待](testing.md#placement-search-replay-20261228)。

2026-12-28 同步[搜索返回与我的分享跨页撤销](system/USER_FLOWS.md#reader-find-return)和[单核轮转、真实浏览器回归](testing.md#find-shares-20261228)。

2026-12-28 同步[自动扫描与追加轮转](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#两个有租约的执行槽)和[五人超时、三档归档与集中访问](testing.md#scan-turns-20261228)。

2026-12-28 更新[单对话版本与作用范围](system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#package-scope)、[解释器交接](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#两个有租约的执行槽)和[单核测试数据](testing.md#offline-scope-20261228)。

2026-12-28 补充[大包提交与进度读回](system/ADAPTIVE_IMPORT_CONTRACT.md#commit-progress)，列明来源复核、阶段计量与执行槽检查边界。

2026-12-28 同步 [API 流式转发](deployment.md#stream-api-requests)、[打印范围](system/USER_FLOWS.md#print-conversation-range)、[功能清单](system/FEATURE_INVENTORY.md)和[大包与多人实测](testing.md#transfer-print-20261228)。打印分页在 `print/print-messages.ts`，回归入口为 `scripts/ux/print-messages.test.mjs` 和 `scripts/ux/upstream-mutation-proxy.test.mjs`。

2026-12-28 更新[首次部署和离线包的容量策略](system/ADMINISTRATIVE_QUOTAS.md#account-storage)及[三档大包、百人和千人轮换实测](testing.md#compact-archive-20261228)。

2026-12-28 核对[系统归档个人偏好与 Skill 选择](system/USER_FLOWS.md)、[256 MiB 单档读回和三档五人轮换](testing.md#compact-archive-20261228)及当前状态入口。

2026-12-28 更新[匿名登录排队](system/AUTHENTICATION_CONTRACT.md#waiting-before-password-submission)的轮询间隔与失效条件。

2026-12-28 记录[三档用时与失败阶段](testing.md#compact-archive-20261228)，说明[本地附件发布后的内核缓存估算边界](system/ADAPTIVE_IMPORT_CONTRACT.md#small-server-routing)。

2026-12-28 说明[三档 4 GiB 输入、合并启动和数据库计数口径](testing.md#compact-archive-20261228)。

2026-12-28 补充合并启动时的[验密排队和互斥](system/AUTHENTICATION_CONTRACT.md#password-workspace-under-memory-pressure)、[磁盘分段准入和空闲连接回收](system/ADAPTIVE_IMPORT_CONTRACT.md#small-server-routing)。

2026-12-28 补充[直接保存离线导出](system/FRONTEND_ARCHITECTURE.md)、[ZIP64 及断网读回](testing.md#offline-file-20261228)和[三档登录实测](testing.md#login-admission-20261228)。

2026-12-28 补充 [Context 阅读范围的笔记规则](system/CONTEXT_PACKAGE_CONTRACT.md)与[千人分批回访](testing.md#login-admission-20261228)。

2026-12-28 记录[匿名等候的会话边界](system/AUTHENTICATION_CONTRACT.md#waiting-before-password-submission)及[轮询对照](testing.md#login-admission-20261228)。

2026-12-28 同步[个人与系统归档的恢复顺序、重传校验、重复恢复与新账户重设密码](system/DATA_ARCHIVE_CONTRACT.md)、[额度与重试](system/ADMINISTRATIVE_QUOTAS.md#account-storage)、[归档浏览器验收与十万项追加](testing.md#archive-capacity-20261228)。

2026-12-28 补充[原生追加的连续页与跳选规则](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#编辑后的索引)和[分页读回对照](testing.md#append-seek-20261228)。

2026-12-28 核对[追加前的索引检查与修复范围](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#编辑后的索引)和[独立 worker 复测](testing.md#large-bundles-20261228)。

2026-12-28 补充[大包导出、整栈对照及多账号读写](testing.md#large-bundles-20261228)，限定[独立 worker 预载条件](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#两个有租约的执行槽)。

2026-12-28 记录 [Markdown 和 CanJSON 附件导出的进度频率与取消检查](system/ARTIFACT_LIFECYCLE_CONTRACT.md#attachment-bundle-progress)。

2026-12-28 补充[分批写入和同时登录](testing.md#login-admission-20261228)、[等候间隔](system/AUTHENTICATION_CONTRACT.md#waiting-before-password-submission)及[独立 worker 预载条件](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#两个有租约的执行槽)。

2026-12-28 补充[分享附件访问范围](system/ATTACHMENT_RENDERER_CONTRACT.md#shared-attachment-visibility)、[首次登录等待与取消](system/AUTHENTICATION_CONTRACT.md#waiting-before-password-submission)以及[多账号实测](testing.md#login-admission-20261228)。

2026-12-28 更新[状态](../PROJECT_STATE.md)、[导航](index.md)、[登录等候](system/AUTHENTICATION_CONTRACT.md#waiting-before-password-submission)、[账户额度](system/ADMINISTRATIVE_QUOTAS.md)与[多账户测试](testing.md#login-admission-20261228)，区分直接登录和匿名排队两种负载。

2026-12-27 更新[状态](../PROJECT_STATE.md)、[导航](index.md)、[任务轮转](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#两个有租约的执行槽)、[扫描合同](system/CONTENT_CLEANUP_CONTRACT.md)和[混合负载测试](testing.md#worker-rotation-20261227)。[实测数据](evidence/worker-rotation-2026-12-27.json)分别记录 `eea17879` 远端两档容器及常规 CI、隔离数据库的每轮领取与插件写入时间。

2026-12-27 更新[状态](../PROJECT_STATE.md)、[导航](index.md)、[两档按需启动](system/ADAPTIVE_IMPORT_CONTRACT.md#small-server-routing)和[单核验证](testing.md#compact-web-20261227)。[五人远端结果与本地操作记录](evidence/compact-operations-2026-12-27.json)按实测版本区分常驻 Web、共享锁和独立调度。

2026-12-27 补充[按需启动和 PostgreSQL 连接池](system/ADAPTIVE_IMPORT_CONTRACT.md#small-server-routing)、[认证交接](system/AUTHENTICATION_CONTRACT.md#password-workspace-under-memory-pressure)与[单核实测边界](testing.md#compact-web-20261227)。[五人原型与百包对照](evidence/compact-web-2026-12-27.json)保留未通过的试验、旧 CI 失败和后续清单校验。

2026-12-27 更新[状态](../PROJECT_STATE.md)、[导航](index.md)、[登录](system/AUTHENTICATION_CONTRACT.md#password-workspace-under-memory-pressure)、[低内存启动](system/ADAPTIVE_IMPORT_CONTRACT.md#small-server-routing)、[离线执行隔离](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#两个有租约的执行槽)与[实测范围](testing.md#compact-diagnostic-20261227)。[诊断记录](evidence/compact-diagnostic-2026-12-27.json)保留失败、分阶段源文件散列和读回结果。

2026-12-27 更新[状态](../PROJECT_STATE.md)、[导航](index.md)、[单核与多人对照](testing.md#core-operations-20261227)及[导入和追加合同](system/ADAPTIVE_IMPORT_CONTRACT.md#native-conversation-append)。[后续实测](evidence/core-operations-2026-12-27.json)按修订保留 434 个方法观测、登录失败、归档恢复对照与浏览器选区回归。

2026-12-27 补充[当前状态](../PROJECT_STATE.md)、[测试入口](testing.md#core-operations-20261227)、[导航](index.md)、[归档恢复与锁](system/DATA_ARCHIVE_CONTRACT.md#current-cr)、[小内存缓存和解析准入](system/ADAPTIVE_IMPORT_CONTRACT.md#small-server-routing)与[邮件重试条件](system/SUPPORT_REQUEST_CONTRACT.md)。区分小样本操作、4 GiB 对照、独立归档恢复及多人实验。

2026-12-27 更新[认证合同](system/AUTHENTICATION_CONTRACT.md#password-workspace-under-memory-pressure)与[接口观测说明](testing.md#api-operation-observation)，区分资源不足、凭据错误与已有会话。

2026-12-27 补充[流式提交与附件暂存](system/ADAPTIVE_IMPORT_CONTRACT.md#串行提交期间的磁盘写回)的分批写回复查、磁盘同步次数及隔离容量实验的观测范围。

2026-12-27 更新[项目状态](../PROJECT_STATE.md)、[导航](index.md)、[部署](deployment.md)、[网页更新](system/ONLINE_UPDATES.md)、[支持申请额度](system/SUPPORT_REQUEST_CONTRACT.md)、[导入排错](troubleshooting.md)和[附件下载与容量实验](testing.md#batch-1eed814f)。新增 [Reader `.83` 部署回执](evidence/production-deploy-2026-12-27/reader-v0.1.83.json)和[下载读回、资格与旧版 512 MiB 失败记录](evidence/production-deploy-2026-12-27/attachment-batch-verification.json)。

2026-12-27 补充[附件批量下载](api-reference.md#attachment-batch-delivery)的勾选顺序、同名处理、重试、进度写入和发布前检查。

2026-12-27 更新[项目状态](../PROJECT_STATE.md)、[导航](index.md)、[部署](deployment.md)、[网页更新](system/ONLINE_UPDATES.md)、[归档恢复](system/DATA_ARCHIVE_CONTRACT.md)和[核心流程实测](testing.md#core-e8dc4879)。新增 [Reader `.82` 上线回执](evidence/production-deploy-2026-12-27/reader-v0.1.82.json)与[门禁、插件和业务读回记录](evidence/production-deploy-2026-12-27/core-verification.json)。

2026-12-27 更新[CanJSON 下载文件名和 Gzip 写出规则](system/ADAPTIVE_IMPORT_CONTRACT.md#canjson-gzip-round-trips)、[导出接口](api-reference.md)和[长行、重复正文与异常文件实测](testing.md#gzip-replay-20261227)。

2026-12-27 开发版本补充[小内存路由加载与独立压测停滞判定](system/ADAPTIVE_IMPORT_CONTRACT.md#small-server-routing)和[插件的空间提示、等待、过期与重试](system/BROWSER_EXTENSION.md#device-import-recovery)。线上版本仍以部署回执为准。

2026-12-27 补充[插件整包重试](system/BROWSER_EXTENSION.md#整包上传的重试)及[完成、放弃后重复提交的边界](testing.md#excerpt-replay-20261227)。

2026-12-27 同步[设备单次查找](system/BROWSER_EXTENSION.md#one-time-lookup)、[串行导入最终检查](system/ADAPTIVE_IMPORT_CONTRACT.md)和[跨浏览器、低内存复测](testing.md#source-lookup-20261227)。区分历史脚本失败、隔离联测和正式发布。

2026-12-27 更新[任务结果与原件清理](system/RETENTION_CONTRACT.md#re-entry-contract)、[任务接口](api-reference.md)、[跨账户轮转](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)和[测试记录](testing.md#task-recovery-20261227)。

2026-12-26 补充[大批追加验收](testing.md#append-review-20261226)、[末尾增量索引](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md#编辑后的索引)与[直接上传暂存](system/ADAPTIVE_IMPORT_CONTRACT.md#web-import-parts)，同步项目状态和索引。

2026-12-26 补充[核心数据复核与系统归档实测](testing.md#core-review-20261226)，同步[流式处理](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#streaming-workspace)、项目状态和索引，区分 `.79` 迁移与 `.80` 生产部署。

2026-12-26 同步 [`.80` 生产切换](evidence/production-deploy-2026-12-26/reader-v0.1.80.json)、[三档容量实测](testing.md#capacity-0180)、[流式导入工作区和退避](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#streaming-workspace)、项目状态与部署入口。保留旧基线、失败和回退记录。

2026-12-26 生产部署回执：[Reader v0.1.79](evidence/production-deploy-2026-12-26/reader-v0.1.79.json)记录精确提交、19项资格、12项发布、双域读回、0072→0074迁移、单份核心数据恢复点及同 schema 程序回退预置。网页更新器 state 没有被改写。

2026-12-26 同步[核心数据验收](testing.md#core-integration-20261226)、[全站并发与账户调度](system/INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)、[容量管理](system/ADMINISTRATIVE_QUOTAS.md)、当前状态及导航。保留旧版发布和失败记录。

2026-12-19 发布核验：[Reader v0.1.78 与插件 reader-v0.3.27](testing.md#reader-0074-qualification) 分别记录提交、制品校验、资格与完整发布耗时。同步项目状态、导航、[0074 迁移](deployment.md#storage-0074)、额度、归档和应用回滚边界。发布不等于生产迁移或启用差分备份。

- [核心数据差分备份](system/CORE_BACKUP.md) · 0074 宿主配置、复制槽、隔离恢复与清理边界；另见 DATA_ARCHIVE_CONTRACT 的配置冲突选择。

2026-12-19 额度修订：记录合并消息上限 0/1 的业务语义、0074 降级边界及生产仍为 0072；更新额度/API/部署文档和导航。合并消息上限在 API、管理员设置和申请表允许从 0 起，测试覆盖用户申请及上限 1 的合并拒绝。

2026-12-18：记录 Reader v0.1.73/0072 生产部署、两域健康、核心数据备份单份轮换及隔离恢复证据；更新 `PROJECT_STATE.md`、导航、部署入口、测试回执和在线更新运维边界。注明 updater 现役指针/state 不一致导致网页更新不可用、旧应用对 0072 的回退兼容未验证，以及真正差分备份尚未实现。恢复证明不将本地合成结果或远端对象计数误称为未来差分流程已完成；此前精确 Release CI 与失败记录保留。

2026-12-17 Reader/plugin Release 发布完成但生产部署暂停：同步当前状态、导航、
部署入口和测试回执。记录 Reader `.73` 精确 CI（19 项资格、演练、程序及 8 配置
验收、签名发布）和插件 `.26`；保留 `.72` 失败。生产仍为 `.51/0071`，目标
`.73` 要求 `0072`；复核根盘全量备份空间不足、`/mnt/r2` 只读/10GB 配额及当前
没有差分备份实现。没有执行生产写入、停服、迁移、上传或恢复点删除。

2026-12-17 更新器程序快路径验收修正候选：同步 `PROJECT_STATE.md`、`docs/index.md` 与 `system/ONLINE_UPDATES.md`，记录 `v0.1.71` 精确发布门禁的 sidebar 拖拽竞态和恢复点只在 prepare 校验、apply 前未复核的真实安全缺陷；候选在 apply 预检及停止应用容器前再次验证 root-only seal、备份身份及计划绑定的 `recovery_at`，保留原负向断言。当前完整数据备份并非差异备份。仅在隔离工作树，尚未通过新精确 CI、发布或部署。

2026-12-16 导入/导出容量候选本地复核：同步 `PROJECT_STATE.md`、`docs/index.md`、`docs/testing.md` 与 Adaptive Import 合同。记录 4 GiB+17-byte ZIP64 附件、15,000 轮/附件、30,000 条消息的本地导入，4.3 GB Context 导出/磁盘目录恢复及当前 API 收集/本地门禁边界；明确宽规模用例不属于普通 CI、全量 API 本地运行未完成，避免把本机证据写成精确 CI 或生产验收。

2026-12-15 账户存储候选。`PROJECT_STATE.md` 和 `docs/index.md` 指向 `system/ADMINISTRATIVE_QUOTAS.md` 的计量和切换规则、`deployment.md` 的 0072 迁移步骤。`system/ADAPTIVE_IMPORT_CONTRACT.md`、`system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md`、`system/BROWSER_EXTENSION.md` 同步预览、ZIP64、断点和重试边界。

2026-12-15：依据普通 Adaptive Import 代码与测试，修正导入资源候选的覆盖范围，区分单 JSON、同类多文件/Markdown、Context ZIP、`.cr`、配对 JSON+Markdown及同步兼容分支；记录 v2 磁盘 draft 被替换时清理清单、索引、spool 与长正文 sidecar 的生命周期。同步来源替换的关闭 bounded-ZIP 同步分支改为 64 KiB 流式落盘，保留同步分析/提交语义；补齐配对解析及旧 Exporter JSON+Markdown 预览的磁盘路径。记录普通 Web 分片/重试、导入规模验证、上传与归档错误区分和四项可选额度的 0 语义；同步管理员额度合同及 Nginx 示例路径。补充浏览器 Dexie/Cache Storage 与服务端可再生成 `.crpkg` 下载制品（发布 180 秒后过期，后台回收，保护活动下载和本机副本）的区别。同步 `PROJECT_STATE.md`、`docs/index.md`、Adaptive Import/ZIP 与保留、制品生命周期合同。未改配额默认值、生产数据、CI、发布或部署。

2026-12-14 本地候选：同步 `PROJECT_STATE.md`、`docs/index.md`、Adaptive Import/ZIP 合同和在线更新合同。追加改为原生分页，不导出/暂存完整对话或复制附件正文；更新收敛为带签名转换证明的应用级更新/回滚，数据不回退，宿主备份路径可选。仍待本地专项验证；未提交、未运行 CI、未发布或部署。

2026-12-14 本地未发布导入候选：同步 `PROJECT_STATE.md`、`docs/index.md` 与 Adaptive Import/ZIP 合同，记录 Context CanJSON v2 的 SQLite 索引、附件正文不驻留、`.cr` 磁盘预览及普通 JSON 的未改边界。未改 quota 默认值、协议、数据库、CI、发布或部署。

2026-12-14 本地候选：同步[插件发行与缓存](system/EXTENSION_DISTRIBUTION.md)、[客户端入口](system/BROWSER_EXTENSION.md)、[部署说明](deployment.md)和当前状态。插件代码与发布工作流入库，增加 30 项 API、2 项浏览器回归，旧跳过策略不变。

2026-12-13 同步[管理员额度合同](system/ADMINISTRATIVE_QUOTAS.md#plugin-assets)、[插件导入](system/BROWSER_EXTENSION.md#插件附件导入)和项目状态。明确整包、附件和解析对象的检查范围及完整性失败处理。新增 20 项 API 回归，原有分片和跳过规则未变。

2026-12-13 本地候选同步[网页升级与恢复](system/ONLINE_UPDATES.md)、[部署顺序](deployment.md)和项目状态。涵盖原位进度、只读状态接口、双域探测和容量拒绝。

2026-12-13 本地候选：同步[浏览器插件「查任务」](system/BROWSER_EXTENSION.md)的资料库入口、提醒顺序、关闭与恢复方式。仅变更插件交互，未修改服务端接口。

2026-12-12 本地候选同步当前状态、导航和[浏览器插件合同](system/BROWSER_EXTENSION.md#excerpt-destination)。记录节选的两种目标、旧服务兼容、提交与恢复边界，以及本次恢复的隐藏入口。API 门禁在原分片上增加 5 项，收集总数为 7890，既有 3 项允许跳过的规则未变。

2026-12-11：同步[阅读修复与验证](testing.md#reader-stability-repairs-2026-12-11)、当前状态、部署/更新器入口及[脱敏证据](evidence/domain-plugin-2026-12-09/reader-stability-repairs-2026-12-11.json)。记录Mermaid密度覆盖、详情晚到分页竞态的红绿实测；Linux诊断9/9不认证发布，旧192ms超限仍未归因。新增两种输入的独立trace纳入汇总校验，原门禁不变。按实际规则澄清新标签创建授权与旧标签不可变是两层规则，未修改保护配置。

2026-12-11早期检查点：补充[容量原生诊断](testing.md#capacity-native-diagnostics-2026-12-11)及离线4.5px位移的原始帧关系；当时根因与Linux验证未完成。后续结果见上，原失败不改标。

2026-12-11（北京时间）：记录 `v0.1.44` 三轮精确标签资格均失败、无签名 Release/部署；第三轮 Reader 容量主门禁8/9、诊断重放8/9，保留首次环境失败、第二轮阅读稳定性失败及失败日志/报告哈希。注明 SSH 标签创建规则限制被服务端报告为绕过，标签不可重打；最近已有生产快照06:39仍为v0.1.36，本轮未触碰生产/DNS/唯一 E 盘恢复集。同步[当前状态](../PROJECT_STATE.md)、[测试记录](testing.md#v0144-reader-capacity-release-2026-12-11)、[部署入口](deployment.md)及[发布证据](evidence/domain-plugin-2026-12-09/ci-release-2026-12-11.json)。
2026-12-11（北京时间）：`v0.1.43` 精确资格与发布均失败、未部署；保存 Reader Escape 焦点竞态的失败 trace、原始作业日志和完整跳过状态。同步当前状态、测试说明及同一 CI JSON 回执。后续焦点同步补丁 `36fa1ca9` 已推送；该段记录检查点的精确 run `48652554031/1` 仍在运行，此后该分支 SHA 以19/19通过但不认证新标签；生产网关健康门禁也未通过。

2026-12-11（北京时间）：在线更新认证/候选恢复提交的精确CI完成：coverage extension按原 shard 登记18项更新回归，四个API与三个Web shard全部通过；首轮 source-pin 拒绝及未归因Reader焦点失败保留。API合计7882通过、原有3项跳过。同步[当前状态](../PROJECT_STATE.md)、[测试记录](testing.md#admin-update-exact-ci-2026-12-11)及[两轮CI回执](evidence/domain-plugin-2026-12-09/ci-admin-update-2026-12-11.json)。未签名发布、未部署、未改DNS或回滚集。

2026-12-11（北京时间）：`v0.1.42` 资格19/19通过，但发布演练发现 15 分钟有效根会话仍被旧负向夹具错误预期成403；更新器实际返回200符合免重新登录要求。发布 job 跳过，标签未重跑、无签名发布/部署。修正后的精确分支提交 `e8762ace69c57678e5649b348e31be497140a5f4` 在 `48634873132/1` 以19/19通过；新 release tag 的资格、签名和生产门禁仍待验证。同步[状态](../PROJECT_STATE.md)、[测试](testing.md#admin-update-exact-ci-2026-12-11)及[失败/后续CI回执](evidence/domain-plugin-2026-12-09/ci-release-2026-12-11.json)。

2026-12-10 23:36（北京时间）：在基线 `9182f32` 的同一未提交工作树复跑更新修复门禁：Go updater tests/vet/Linux构建、API 46项、Web lint/typecheck、更新器Python 39项和合成浏览器5场景通过；精确CI与生产仍未完成，旧全量API失败未分类。更新同一脱敏回执，未触碰DNS、生产或回滚集。见[认证与流程复验](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#update-auth-no-reauth-local-fix-2026-12-10)及[候选迁移回执](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#candidate-migration-local-2026-12-10)。

2026-12-10 23:36（北京时间）：在同一基线工作树复跑更新流程门禁：Go updater tests/vet/Linux静态构建、API46项、Web lint/typecheck、更新器Python39项及合成浏览器5场景通过；精确CI、签名发布和生产更新未完成，旧全量API失败标记未分类。既有首次测试、gzip环境失败及恢复结果均保留；生产、DNS和E盘唯一回滚集未触碰。见[认证流程复验](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#update-auth-no-reauth-local-fix-2026-12-10)与[Candidate迁移回执](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#candidate-migration-local-2026-12-10)。

2026-12-10 21:10（北京时间）：认证候选的46项相关API、Web类型检查/lint、5项合成Chrome流程维持通过；新增完整API有界复跑记录：7,880项收集后到约2%主动中断，旧quiet运行的失败标记仍未分类。生产v0.1.36未变；未发布、部署、查DNS或改回滚集。见[修复与边界证据](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#update-auth-no-reauth-local-fix-2026-12-10)。

2026-12-10 16:31（北京时间）：追加[Candidate差异核对](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#update-candidate-recheck-2026-12-10)。只读确认新版v0.1.41缓存及其余顶层字段不变，具体写入请求仍未识别；更新当前入口和同一JSON，保留15:55尚未完成字段核对的历史检查点。未修改状态或重放归档。

2026-12-10 15:55（北京时间）：新增[更新认证恢复诊断](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#update-auth-recovery-2026-12-10)（旧回执 `update-auth-recovery-2026-12-10.json` 未随当前仓库保留），同步状态、部署和导航。区分现役源码、未修复的签名候选、截图与独立生产状态；state摘要变化原因未核对，不重放归档或改写守卫。更正13:41检查点中的UTC标签为05:41 UTC，原失败保留。未修改应用、测试、生产配置或认证期限。

2026-12-10 13:41（北京时间）：[继续执行正常网关审计仍被拒绝](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#gateway-recheck-2026-12-10)，新增脱敏回执及协调器恢复后的独立状态核验。没有接纳、授权、准备或切换；未额外查询或修改DNS，原失败保留。

2026-12-10 13:22（北京时间）：用户确认域名对为`chat.king.2bd.net`与`foolkkk.cv`；新增父区、权威、递归、正常HTTPS及容器DNS路径对照，
定位403由生产机解析交错旧地址触发；同步状态、部署与入口，保留审计/探测失败，未更改NetworkManager或应用配置。

2026-12-10 12:54（北京时间）：[根区→父区→当前权威DNS追踪](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#dns-correction)
更正此前未查父区即推断Cloudflare在管的结论，新增脱敏DNS回执；同步状态、部署、导航及续接条件。
原403和两次审计失败不删除、不改标通过；未更改服务器解析器、DNS/CDN、业务配置或目标别名。

2026-12-10 12:45（北京时间）：补记[签名工具安装、现役缓存归档和公网403阻塞](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md#gateway-blocker)，
附独立脱敏准入回执，同步当前状态、部署和导航。保留两次审计失败；未把安装工具写成部署成功，
未重构历史文档或修改应用、DNS/CDN及恢复集。

2026-12-10：新增[签名发布及异机恢复证据](evidence/domain-plugin-2026-12-09/offhost-rollback-2026-12-10.md)和配套脱敏 JSON，
同步状态入口、导航和[单份轮换位置](deployment.md#king-one-rollback)。区分已发布、空间预估、实际恢复及未部署；
记录 E 盘长期目录、DPAPI 用户依赖和服务器本地恢复副本已迁出，保留旧失败，不修改应用或发布标签。

2026-12-09：[双域发布证据](evidence/domain-plugin-2026-12-09/README.md#v040-gates)区分标签资格、失败的发布门槛与隔离诊断；[导入合同](system/ADAPTIVE_IMPORT_CONTRACT.md#exporter-draft-admission)记录 v1 草稿首次读取拒绝时的可选路径及不得重放的边界。

2026-12-09：在[在线更新合同](system/ONLINE_UPDATES.md#registered-ingress)补齐已登记双域、同版检查缓存的独立授权归档、一次完整维护和失败恢复；[部署入口](deployment.md)保留容量与唯一回滚集边界。没有新增第二份部署手册。

2026-12-09：新增[多域名与自部署插件分发合同](system/EXTENSION_DISTRIBUTION.md)及[专项证据](evidence/domain-plugin-2026-12-09/README.md)，区分网页入口、业务后端与发行源，记录授权隔离、失败恢复、版本检查和浏览器重载边界；为本地候选，不代表生产上线。

2026-12-09：新增[批注复审证据](evidence/annotation-reading-2026-12-09/README.md)、改前审查及参考源码计划；同步USER_FLOWS当前候选，不把未部署状态写成上线。

2026-12-08发布收尾：同步当前Reader v0.1.36/0071、插件0.3.21，新增
[双端生产/桌面回执](evidence/plugin-popup-projects-2026-12-08/production.json)，
含精确CI、签名、健康、E盘加密实际恢复及唯一v0.1.35回滚集。
保留此前CI/本地失败与未验收项；本次文档提交不冒充已部署应用SHA。

2026-12-08：新增[双端审查](evidence/plugin-popup-projects-2026-12-08/README.md)，同步设备权限0071、发布边界和接口合同；实际CI及部署回执另行登记。

2026-12-08 本地候选：[表格、归档、离线专项](evidence/table-archive-offline-2026-12-08/README.md)
记录改前失败、说明字段误判的撤回、PostgreSQL 恢复、浏览器组件回归及 PWA 环境失败。
同步富文本、数据归档和离线合同；未更改生产、数据库版本或插件。

**2026-12-07 发布收尾。** 同步项目状态、导航、部署手册、额度/索引/插件合同：
Reader v0.1.35 / `c13e48be9f5c` / 0070 已上线，桌面插件 0.3.19 的 68 文件读回；
新增[脱敏生产回执](evidence/admin-quotas-2026-12-06/production.json)，记录精确 CI、
活动任务导致的提交前暂缓、迁移、网关、59 字段、真实隔离恢复及唯一 v0.1.33 回滚集。
旧失败、跳过、容量阻塞及真实账号未验收保持原状态。只更新当前入口及必要运维差异，
未重构文档目录；收尾文档提交不替代已发布应用 SHA。

2026-12-06 12:30 发布收尾：[生产及桌面回执](evidence/tablet-input-2026-12-06/production.json)
记录 Reader v0.1.33 / `ee3bbf6da806` 和插件 0.3.17 / `099491e7737b` 的精确 CI、
签名、API/worker 四模块核对、生产健康、前版五组件实际恢复及单份轮换、68 文件桌面
替换。同步当前状态、部署手册、认证／导航及插件合同；保留旧失败和跳过，不将
文档收尾提交作为已发布应用 SHA，也不将浏览器重新加载或真实平板验收改标通过。

2026-12-06 发布前本地补充：[平板多页与改名交互](evidence/tablet-input-2026-12-06/README.md)
记录 IndexedDB 队列阻塞、原生链接长按及输入事件泄漏的改前失败与改后回归；同步
[认证合同](system/AUTHENTICATION_CONTRACT.md)及[导航合同](system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md)。
不代表真实平板、远端 CI 或生产已验证。

2026-12-06 发布前本地候选：[保留本地编辑的增量及菜单审查](evidence/preserve-local-2026-12-06/README.md)
记录本轮双仓修改、基线失败、隔离 PostgreSQL 与浏览器检查；接口边界同步
[插件合同](system/BROWSER_EXTENSION.md)。不是 CI 或生产验收。

2026-12-05 20:11 发布收尾：[生产和桌面回执](evidence/source-update-2026-12-05/production.json)
同步 Reader v0.1.32 / 插件 0.3.16 的精确提交、标签资格、签名、真实镜像、只读功能
冒烟、完整恢复及单份轮换。保留预发布 CI 和桌面 ZIP 容器检查失败；真实账号
追加与 Chrome 重新加载仍由用户验收。仅文档收尾，不改变已发版的应用提交。

2026-12-05 初始检查点：[增量更新](evidence/source-update-2026-12-05/README.md)记录清除绑定后的
副本恢复、原始来源新旧证明、普通单聊提交意图恢复和本机回归。插件配套 0.3.16；
当时尚未发布，生产与桌面未改；后续交付以上段为准。接口边界同步至浏览器插件合同；
回执来源摘要须显式查询，旧回执字段及原诊断回归断言不变。

2026-12-04 发布收尾。生产、部署手册及插件合同已同步 v0.1.31 / 0.3.11。回执包含两仓精确 CI、HTTPS 和运行中镜像核对、升级前数据库与四卷恢复、单份留存、桌面文件校验。原失败及隔离写入另有记录。[发布回执](evidence/markdown-light-2026-12-03/production.json) · [追加验收与失败记录](evidence/markdown-light-2026-12-03/context-append.md)。

2026-12-03 补充：[Context 恢复及固定主体追加](evidence/markdown-light-2026-12-03/context-append.md)记录真实包范围、失败及局部证据；同步 API 和 ZIP 合同。CI、生产及桌面状态分开，不以构建成功替代交付。

2026-12-03 本地实施汇总：[Markdown 轻量化、附件预览和插件布局](evidence/markdown-light-2026-12-03/README.md)保存独立提交、四组依赖/数学性能对照、严格转换边界、实验不合入决定及截图。[完成度及效果复审](evidence/markdown-light-2026-12-03/ux-final-review.md)与 [final-review.json](evidence/markdown-light-2026-12-03/final-review.json)记录先审后修的 PDF 正文入口缺口、精确 SHA 复跑和未验收范围。原始度量和校验摘要同目录；未覆盖下方生产状态，原工作树和桌面未改。

2026-12-03 本地候选：[文内标签跳转返回阅读](evidence/markdown-light-2026-12-03/fragment-return.md)记录精确源码、旧版失败、Reader/Offline/Share 真实组件的合成浏览器回归与发布边界；当前行为见[富文本合同](system/AI_RICH_MARKDOWN_CONTRACT.md#document-fragments)。

2026-12-03：[无歧义批量保存与原行处理](evidence/batch-reconcile-2026-12-03/README.md)包括改前失败、同一浏览器升级保留任务、两个标签、一次 503、实际 PostgreSQL 回执及[生产／桌面交付](evidence/batch-reconcile-2026-12-03/production.json)。

批量导入的清除绑定、逐项授权和预览回执见[浏览器插件合同](system/BROWSER_EXTENSION.md#批量保存与原件清除)。

2026-12-02：生产 v0.1.29 与桌面 0.3.9 [签名、精确 CI、独立恢复及分发凭据](evidence/reader-import-reading-2026-12-02/production.json)；[图表末字、五种格式／六条规则、Reader / Share / 断网附件及旧插件实测](evidence/reader-import-reading-2026-12-02/README.md)。


- 2026-11-30 已上线：v0.1.25 [生产、CI、桌面与回滚回执](evidence/reader-policy-markdown-2026-11-30/production.json)、[专项证据](evidence/reader-policy-markdown-2026-11-30/README.md)、[插件合同](system/BROWSER_EXTENSION.md#grant-reconciliation)、[正文合同](system/AI_RICH_MARKDOWN_CONTRACT.md#document-fragments)、[部署与回滚](deployment.md#scoped-policy-0067)。

2026-11-30 05:45：[Reader v0.1.20 生产回执](evidence/reader-remediation-2026-11-30/production.json)记录了精确 CI、签名包、生产网关、数据库迁移和单份回滚集的恢复。当前版本见[项目状态](../PROJECT_STATE.md)；[修复记录](evidence/reader-remediation-2026-11-30/README.md)区分真实生产读回、隔离测试和未重放的原任务。

2026-11-30：[固定目标追加、整理、Markdown 和 854 条合并](evidence/reader-remediation-2026-11-30/README.md)新增当前候选的真实失败、独立测试与上线边界；同步 [Web 追加合同](system/ADAPTIVE_IMPORT_CONTRACT.md)和[网关、迁移与回滚](deployment.md#fixed-target-append)。

2026-11-29：[854 条合并的生产时序、复现及发布边界](evidence/merge-search-progress-2026-11-29/README.md)，对应[搜索写入与合并进度](system/SEARCH_READING_CONTRACT.md)。

2026-11-29：新增[批量选择、数据库并发和 Markdown 逐模块审查](evidence/batch-markdown-2026-11-29/README.md)，同步[插件](system/BROWSER_EXTENSION.md#bounded-batch)、[导入执行](system/ADAPTIVE_IMPORT_CONTRACT.md#bounded-plugin-pair)及[富文本](system/AI_RICH_MARKDOWN_CONTRACT.md#source-fidelity)合同。证据按源文件、规范样例、真实本机浏览器和 PostgreSQL 分开；不代表生产版本。

2026-11-27，`45923416147` 两次完整运行均在 API 分片 3 的同一项 2 秒领取门槛失败。独立诊断 `45927769711/1` 在同组用例记录到 2.104 秒的全堆回收（149,898 个对象）；该次观测在领取窗口外，不能作为原两次超时的直接栈证据。[分片按测试模块回收垃圾的边界](system/RELEASE_SAFETY_BASELINE.md)，原计时、断言、调度和 worker 均不变。

2026-11-27，`v0.1.11` 资格运行 `45857898638/1` 的 Web 分片 2 在插入消息后删除对话时返回 500。PostgreSQL 记录了搜索索引写入与消息版本级联删除之间的死锁。修复及真实 PostgreSQL 并发回归见[后台重建的事务边界](system/BACKEND_AND_API.md)和 `apps/api/tests/test_derived_rebuild_delete_postgres.py`。

2026-11-26 发布复审：补记[旧版读取范围决策的边界](system/BROWSER_EXTENSION.md#core-remediation-candidate)及[生产容量下界](deployment.md)，核心候选的本机验收与线上状态分开。

2026-11-26 项目映射补充：[逐行映射与旧服务回退](system/BROWSER_EXTENSION.md#core-remediation-candidate)、[Web 会话创建合同](api-reference.md#插件导入项目确认2026-11-26-工作树未部署)及[独立安装包与测试回执](evidence/extension-core-2026-11-26/project-mapping.md)。旧包、旧失败与生产事实保留。

2026-11-26 核心整改交接新增本机安装包及源码指纹索引、隔离服务回归、原失败和真实账号验收单，补齐追加设备收据、范围能力绑定和来源任务隔离说明。资格数量和已实际运行的数量分开记录。[候选交接](evidence/extension-core-2026-11-26/README.md) · [精确运行索引](evidence/extension-core-2026-11-26/verification.json) · [接口合同](system/BROWSER_EXTENSION.md#core-remediation-candidate)

2026-11-26（核心整改候选，未发布）：[改前审查及实施记录](execution/ux-audit-extension-core-2026-11-26.md)区分真实测试 Chromium、合成浏览器、隔离 API/PG 与未验证的端到端导入；保留超时、计数及选错控件的原失败。[插件合同](system/BROWSER_EXTENSION.md#core-remediation-candidate)新增范围追加与统一工作区，明确 `sidePanel` 只在站外主动工具栏入口使用、旧250条合同仍兼容、设备不获最终追加权。同步 Project State 和导航；未改变生产安装或发布事实。

2026-11-26（已交付）：[v0.1.10生产与插件0.3.0回执](evidence/merge-html-2026-11-25/v0.1.10-production.json)绑定精确两次完整CI、签名发布、生产迁移与独立复核、同ID原位替换及清理。同步Project State、[部署](deployment.md#v0110-production)、导航与[插件合同](system/BROWSER_EXTENSION.md)。未移动master或宣称个人浏览器验收；新备份未实际隔离恢复，保留旧验证点，不将“可清理”当“已安全删除”。

2026-11-26（v0.1.9 发布未通过）：[精确失败与归档导航审查](evidence/merge-html-2026-11-25/archive-navigation-audit.md)记录归档项目晚到位移、偏好换查询卸载链接，以及独立审查发现的失联交互锁。[交互合同](system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md#对话原生链接与迟到列表读取2026-11-26-候选)同步候选行为；保留原14/60/124门禁，新增独立12项检查而不增加默认PWA跳过。[本地验收及源码摘要](evidence/merge-html-2026-11-25/archive-navigation-local-verification.json)保留首次定位GET 500与最终原套件结果。Project State 区分候选和当前生产，不以本地结果代替精确CI与部署。

2026-11-25（v0.1.8 发布未通过）：合并提交的完整分支 CI 已通过，标签资格停在一次 Web DELETE 500。[失败与 TCP 回归](evidence/merge-html-2026-11-25/README.md#branch-ci-and-the-v018-release-attempt)保留精确运行和制品标识；[Next 代理约束](system/NEXT_LTS_MIGRATION_CONTRACT.md#upstream-mutation-proxy--candidate-2026-11-25)说明写请求新连接、无重放和升级依赖时的回归要求。未放宽浏览器 204 断言。

2026-11-25（合并修复候选）：[生产只读诊断与合成 HTML 卡片回归](evidence/merge-html-2026-11-25/README.md)及[合并引用合同](system/BACKEND_AND_API.md#conversation-merge-execution-current)。统一源引用识别，不改权限、迁移或原对话；前一候选完整 CI 通过不代替本次新增修复的资格。

2026-11-25（提交前）：[统一设计修复与效果复审](evidence/extension-design-2026-11-25/README.md)对应两个原分支，补充20状态、前后截图、授权/计划/内存红绿证据和完整CI覆盖新增151项。同步Project State、导航和Fork 0.3.0候选README；不将本地207通过/63跳过冒充全项成功，不删除历史失败或唯一生产备份。

2026-11-25（复审后候选，未发布）：[统一设计 v2 修复前审查](execution/ux-audit-extension-design-v2-2026-11-25.md)保留全部初始失败；[候选交互、配对、目录与导入恢复合同](system/BROWSER_EXTENSION.md#unified-candidate)区分真实 API/worker 运行与合成来源、真实 ChatGPT 未核验范围。完整 CI/签名发布不得用本地测试替代。

2026-11-25（本地未发布）：[浏览器采集与续传合同](system/BROWSER_EXTENSION.md#capture-streaming-candidate)、[长消息内部草稿兼容边界](system/ADAPTIVE_IMPORT_CONTRACT.md#reader-long-message-candidate)、[测试与失败证据](evidence/extension-capture-2026-11-25/README.md)。同步 Project State、导航及 Fork 的 `reader/README.md`；区分旧 0.2.0 已发布行为与候选，不用局部通过认证既有浮层／配对／批量导入改动。

2026-11-25：[当前生产 v0.1.7 与升级前单套恢复点](deployment.md#v017-production) · [精确 CI、签名制品、同源探测与隔离恢复记录](evidence/reader-extension-append-2026-11-24/v0.1.7-production.json) · [私有浏览器包安装及设备授权](system/BROWSER_EXTENSION.md)。区分已启用的服务端、隔离环境 UI 验收与用户自己在生产进行的登录测试。

2026-11-24：[签名发布的两次失败及隔离复现](evidence/reader-extension-append-2026-11-24/delivery-check.md#release-repair)记录侧栏拖放、迟到排序及生产旧版 Compose 的边界。[网页更新合同](system/ONLINE_UPDATES.md)说明迁移前的宿主机能力检查。

2026-11-24：[只追加到末尾：插件选择与 Reader 固定目标、保留旧笔记和附件、排队后刷新与重新确认、双端 Context 文件](evidence/reader-extension-append-2026-11-24/README.md)；[收据丢失后的查找、设备级隐私选项及交付前测试](evidence/reader-extension-append-2026-11-24/delivery-check.md)；[安装和权限合同](system/BROWSER_EXTENSION.md)。这一记录不将隔离实验当成线上 CI 或生产部署。

2026-11-24：[授权设备达到 32 台上限时的中英文错误恢复](evidence/reader-extension-append-2026-11-24/README.md#authorization-limit)，含真实隔离 API 的 409→撤销 fixture→200 验证、375px 截图及未通过尝试分类；[合同](system/BROWSER_EXTENSION.md)。真实生产设备未操作。

2026-11-23：以下「未改变产品行为」描述的是修复前的取证。后续开发改动、适用范围与修复后证据分别见[当前项目导出合同](system/DATA_ARCHIVE_CONTRACT.md)与[已实现版本复验](evidence/project-batch-export-2026-11-23/README.md#implemented)；不代表已发布。

2026-11-23：[项目批量导出审查](planning/ux-audit-project-batch-export-2026-11-23.md) · [真实 ZIP、项目选择和插件打包边界实测](evidence/project-batch-export-2026-11-23/README.md) · [只换排序也会漏导、未刷新会纳入已移出项、重试边界](evidence/project-batch-export-2026-11-23/README.md#second-pass) · [Chromium/Edge：跨项目同名、空项目和归档边界](evidence/project-batch-export-2026-11-23/README.md#project-objects)。区分导出所选对话、项目可恢复迁移及从 ChatGPT Project 批量保存；属于审查，未改变产品行为。

2026-11-23：[侧栏搜索恢复、置顶回执与放大布局补测](evidence/browser-extension-polish-2026-11-23/README.md#catalog-recovery)。同一隔离安装包在 Chrome 与 Edge 验证；不替代[末尾选轮追加的设计与独立门禁](planning/ux-audit-reader-extension-2026-11-23.md#append-only)。

2026-11-23：[现状审查与 A–D 实施优先级](planning/ux-audit-reader-extension-2026-11-23.md)、[优化前的可复现观测](evidence/browser-extension-ux-review-2026-11-23/README.md)、[优化后的双浏览器回执](evidence/browser-extension-polish-2026-11-23/README.md)、[批量导入的授权样本门槛](planning/reader-extension-batch-sample-gate-2026-11-23.md)。区分当前会话保存、已存内容的 Context 导出以及未实现的账号／项目发现。

2026-11-23：[浏览器插件合同](system/BROWSER_EXTENSION.md)和[内测验收](evidence/browser-extension-2026-11-23/README.md)区分 Fork 采集、Reader 权限／存储和两种 ZIP。新开发 head 0063 不冒充生产 schema；真实账号、全量发现及正式分发未验收。

2026-11-22：[v0.1.5 生产部署](deployment.md#v015-production)及[精确回执](evidence/import-units-2026-11-21/v0.1.5-production.json)绑定 PR #7 授权、保护标签、独立资格与签名分发、现役程序和五组件备份。隔离快路径和实际完整维护分别计时；没有在 `king` 做性能演练。

2026-11-22：[导入消息级工作单元](system/ADAPTIVE_IMPORT_CONTRACT.md#message-sized-work-under-fixed-memory--candidate-2026-11-21)记录普通 Markdown 和旧 canonical 草稿的低内存路径、原子性与明确排除项；[最终复核](evidence/import-units-2026-11-21/README.md#最终复核与交接)分别绑定独立 worker 计量、默认 1900/640 MiB 的 30 对浏览器演练、最终分支 CI 与 PR 合并阻塞。保留最初失败；未冒充正式标签资格或生产计时。

2026-11-21 21:53：[单份恢复点及授权清理](evidence/import-units-2026-11-21/backup-retention.json)记录独立恢复／内容一致性证明、旧备份删除、配套回滚镜像保留和另一次 SSH 核验。可用空间与新候选完整预算不同，未据此发布部署。

2026-11-21：[快速/完整升级及恢复合同](system/ONLINE_UPDATES.md)记录签名版本对、只读程序接入、已恢复备份封存、磁盘临时目录和按角色回滚；[隔离证据](evidence/program-cutover-2026-11-21/README.md)区分真实浏览器计时、合成分发与生产结果。

2026-11-21 16:28：[候选精确资格](evidence/program-cutover-2026-11-21/ci-44883010518-qualified.json)保存 `508dae7` 的 19/19 CI、命令等待及独立镜像身份；[768 MiB 对照](evidence/program-cutover-2026-11-21/alternative-768m-not-default.json)只说明独立资源配置，不替代默认 640 MiB 导入失败或生产首次接入容量门禁。工作分支未发布部署。

2026-11-21：[v0.1.4 正式发布与生产回执](evidence/search-reading-2026-11-20/v0.1.4-production.json)保留首次资格失败、全量重跑、签名核对、真实生产耗时、数据核对及下次容量拒绝。[部署手册](deployment.md#v014-production)区分已成功切换与后续回滚条件。

2026-11-20：[标签资格 44757335968/1 原失败及修复](evidence/search-reading-2026-11-20/ci-44757335968-saved-search-placement.json)区分已保存搜索晚到（32px）与之前分页工具条（74px）。[前后截图](evidence/search-reading-2026-11-20/saved-search-late-read-before-after.png)只含合成数据。
2026-11-20：[v0.1.2 发布与宿主机准入回执](evidence/search-reading-2026-11-20/v0.1.2-publication-and-host-admission.json)绑定两个精确全绿 CI、签名/GHCR、生产下载和两次停服前拒绝；[更新器边界](system/ONLINE_UPDATES.md#king-enrollment)解释固定冷态扫描的独立有界期限及签名工具包升级要求。没有改写旧失败、宣布生产切换或自动删除备份。

2026-11-20：[搜索与阅读合同](system/SEARCH_READING_CONTRACT.md)覆盖全局/正文/分享/离线/管理员范围，
临时返回缓存、100 处延续游标和物理容器滚动权威；[问题表](evidence/search-reading-2026-11-20/ux-audit.md)是修改前证据，[验证回执及截图](evidence/search-reading-2026-11-20/verification.json)保留源指纹、60 项浏览器门禁、失败和设备边界，不宣称发布。

[CI 44676319339 修复回执](evidence/search-reading-2026-11-20/ci-44676319339-repair.json)记录精确失败 SHA/job、后续未运行门禁、实际源码红绿对照和新一轮验证边界；分页前后截图与手机行内条截图同目录。原失败不被后来的本机通过覆盖。

[第二轮 CI 44728601066 回执](evidence/search-reading-2026-11-20/ci-44728601066-repair.json)保留两项失败、14 项成功及三项下游未执行；附件夹具红绿、24 例实际 Reader 组件诊断和 72px 注入负对照不替代完整 CI。[测试合同](testing.md#reader-native-input-and-late-restore)明确输入到达／静止与响应释放顺序，未降低原位移门槛。

2026-11-20（本地未发布）：[对话内查找](system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md#reader-find)与[滚动所有权](system/IMAGE_READING_STABILITY_CONTRACT.md#virtual-reply-offset)记录本轮改动。[脱敏回执](evidence/reader-find-motion-2026-11-20/verification.json)区分真实浏览器、匹配器测量、失败对照与生产；[桌面](evidence/reader-find-motion-2026-11-20/find-1280px.png)／[手机视口](evidence/reader-find-motion-2026-11-20/find-375px.png)截图仅含合成数据。

2026-11-20：[v0.1.1 生产回执](evidence/reader-media-motion-2026-11-19/v0.1.1-production.json)
绑定两个发布尝试、真实 25 分钟等待、签名 Release、GHCR 回读、停写备份、恢复边界与生产健康。
[部署手册](deployment.md#v011-production)区分隔离网页升级测速、首次手动部署和随后单独完成的宿主机接入。
[更新器接入回执](evidence/online-update-2026-11-18/king-enrollment-2026-11-20.json)记录实际签名源检查、同镜像 API 挂载、两次操作异常的复核、正式空间预检被拒及保留边界；[运维入口](system/ONLINE_UPDATES.md#king-enrollment)给出当前可信路径。
[后续备份清理回执](evidence/online-update-2026-11-18/king-backup-retention-2026-11-20.json)记录最新备份的实际隔离恢复、唯一保留点、删除范围和清理后的独立健康及容量复核；不改写上述历史拒绝。

2026-11-19：[精确完整CI与发布检查点](evidence/reader-media-motion-2026-11-19/ci-and-publication-checkpoint.json)
绑定a3512d7、44551142239/1、19个成功job、独立镜像包、原生浏览器门禁与只读容量预算。
PR保护规则阻塞及正式签名尚未执行见[发布资格记录](evidence/reader-media-motion-2026-11-19/release-qualification.md#subsequent-exact-full-ci)。

2026-11-19：[部署手册](deployment.md#最新保留状态本机隔离恢复与单份服务器备份--2026-11-19)更新为单份服务器备份；
[脱敏证据](evidence/reader-media-motion-2026-11-19/local-recovery-and-retention.json)记录本机加密 PostgreSQL/四目录恢复、
两个历史镜像组、指定副本清理和独立健康核对。历史失败、两份保留状态不改写。

2026-11-19：[空项目首次排序点击的精确 CI 证据和本机红绿对照](evidence/reader-media-motion-2026-11-19/release-qualification.md#project-sort-native-press)记录目录展示查询与项目自身排序元数据的边界。

2026-11-19：[首次签名发布的资格失败与短正文红绿对照](evidence/reader-media-motion-2026-11-19/release-qualification.md)，
对应[完整轮次的阅读与回收合同](system/READING_TOOLS_CONTRACT.md)。不把普通 CI 当作标签资格。

2026-11-19：[四轮完整 CI 超时复核](evidence/online-update-2026-11-18/verification.md#timeout-review-2026-11-19)区分断言、整例超时、性能超限和有意等待的导出验收；[测试入口](testing.md#reader-offline-browser-evidence)记录离线包观测与账户隔离合同，不改变生产存储。
第五轮另定位首页批量选择被延迟排序关闭的竞态，见[红绿对照](evidence/online-update-2026-11-18/verification.md#batch-sort-review)和[主列表排序合同](system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md#排序按范围独立置顶只分组)。

2026-11-19：补充[阅读几何合同](system/IMAGE_READING_STABILITY_CONTRACT.md)的纯追加条件，以及[第三次全量 CI 的失败与复核](evidence/online-update-2026-11-18/verification.md)。管理员恢复区与版本区的收起状态在真实浏览器分别验证。

## 2026-11-19 · Reader 正文媒体滚动复审（未发布）

新增[媒体行几何与锚点复审](evidence/reader-media-motion-2026-11-19/ux-audit.md)，记录公式行外边距、
虚拟图片宽度估算、跨轮锚点提交的根因及修复，并汇总10组逐帧合成浏览器轨迹和28项既有阅读稳定性结果。
同步[图片/阅读稳定性合同](system/IMAGE_READING_STABILITY_CONTRACT.md)、
[前端架构](system/FRONTEND_ARCHITECTURE.md)、Project State 与文档入口。
仅本机隔离服务，无生产操作、发布标签或真实对话材料。完整本机回归和未通过的 PWA 环境边界一并记于[最终验收记录](evidence/online-update-2026-11-18/verification.md)。
同一记录保留两次全量 CI 失败及随后发现的纯文本停滚回收跳跃（同锚点 495.375→0.375px）；同步稳定性合同和[依赖审计例外退役记录](system/RELEASE_SAFETY_BASELINE.md#dependency-policy)。

## 2026-11-18 · 侧栏与在线更新（未发布）

[在线升级合同与操作手册](system/ONLINE_UPDATES.md)为当前唯一接入/Fork/恢复入口；[验证记录](evidence/online-update-2026-11-18/verification.md)保存真实界面对照、隔离计时与尚未验证的边界。更新 Project State、导航和原部署入口，不更改历史生产回执。
设置与版本可见性见[管理员合同](system/ADMINISTRATION_CONTRACT.md)和[运行诊断](system/OBSERVABILITY_CONTRACT.md)；手机首页、两端快捷操作和侧栏的不同边界见[路由表](system/PAGE_AND_ROUTE_MAP.md)和[使用流程](system/USER_FLOWS.md)。

## 26b35501 / 0062生产部署与授权清理收尾 — 2026-11-18

新增一份[脱敏发布证据](evidence/navigation-search-import-2026-11-17/production-release-26b35501.json)，
记录两份旧传输包删除、未降低的容量门禁、精确CI制品、fresh停写备份、0062迁移／保全、
镜像与运行态／TLS复核、保留备份，以及初次保护比较失败和无效容量预览。
定点同步Project State、导航、部署入口／环境、产品合同、Small Host台账、Release Safety、
Next版本合同和证据索引；旧成功／失败JSON不改写，旧暂停指令标为历史。
明确CI成功来自用户确认及本地精确证据，SSH不能证明Actions实时状态；
产品体验、真实设备与生产备份恢复演练未验收。未修改应用、测试、工作流或用户资料。

## 排序与重连 CI 修复 — 2026-11-18

更新 Project State、导航和[排序合同](system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md)，区分
`991eabc` 的完整 CI 失败与本轮本地复测；[Next 版本合同](system/NEXT_LTS_MIGRATION_CONTRACT.md)
和[发布基线](system/RELEASE_SAFETY_BASELINE.md#dependency-policy)记录候选锁定版本与有期限的依赖例外。

## 排序、搜索与导入体验候选 — 2026-11-17

新增`system/NAVIGATION_SEARCH_IMPORT_EXPERIENCE.md`承载范围／状态／接口／0062及验证边界；
定点更新Project State、导航、Backend/API、Frontend、Deployment和Testing入口。
保留历史CI／生产证据，不重写旧JSON。新增24项API接入附加覆盖清单，
六份旧测试适配单独绑定源摘要和原28个node ID；Settings一份入口适配绑定六项原生身份／超时，不改原调度与门槛。
区分合成组件截图、真实PG、未完成整站和Next安全提示；
全量诊断失败与旧build09原样保留。7f9ef44已推送并派发44063757196，6个job失败，
定点修复与UX2577／CI162+142／PG3／组件40+12+12及build复测另增证据，
不冒充完整CI成功。新普通完整CI提交后暂停；没有生产迁移、清理或部署。

## 第二轮CI两次完整成功与耗时收尾同步 — 2026-11-17

定点同步Project State、导航、唯一Small Host台账、Testing、Release Safety和证据索引；
新增`ci-scheduling-v2-two-green-results.json`，提交此前独立派发/首绿检查点而不覆盖旧JSON。
精确3d46555的43942265966、43952795958均为普通完整attempt1/all19成功，独立native/API/
原资源门禁与候选/发布同一镜像字节验证通过。记录20分39秒/22分24秒、61%–64%缩短、
约16%runner分钟代价、峰值14及逐片/关键路径/排队调度；本机等待不计入CI时长。
两次依赖缓存命中；完整冷缓存LinuxCI仍未验证，本机冷安装/离线复用不冒充全量。
本次仅文档证据收尾，不另派发、部署、清理共享缓存或修改受测源码，保留用户修改。
纯文档HEAD与实际受测3d46555明确区分。

## 第二轮CI实现与本地验证同步（历史检查点）— 2026-11-17

定点更新Project State、导航、唯一状态台账、Testing、Release Safety及证据索引；
新增`ci-scheduling-v2-local-verification.json`。记录19-job源码、API4/Settings4/Web3完整
覆盖证明、独立restore与提前非发布镜像准入边界，区分engine/OCI ID和真实config ID。
本地UX2556、Node156/Python138、格式识别13和静态检查通过；7010双collection和真实四片
blob小型控制不是全量执行。两次新完整成功与实际耗时/缓存验证待完成。旧JSON与用户资料
保留，不扩展历史image-only授权，不触发生产部署或重写README/AGENTS。
`ci-scheduling-v2-precommit-final.json`补充提交前空行修正后的精确源码SHA，原本地验证回执保留。
`ci-scheduling-v2-dispatch-f209b0c.json`记录推送后唯一新普通完整CI及新55分钟等待起点，
不读取/继承旧运行结果，不以派发记录冒充成功。
随后新增`ci-scheduling-v2-failure-43928590278.json`和`ci-scheduling-v2-contract-repair.json`，
定点同步四处合同失败、原断言完整保留及88项提前Playwright源控制、UX2556、Node159/Python139
和Windows冷/离线缓存诊断。旧JSON、原本地失败和历史运行不覆盖；新的完整成功仍待验证。
修复提交3d46555及新run43942265966的身份/独立55分钟等待追加
`ci-scheduling-v2-dispatch-3d46555.json`，未读取或宣称新CI结果。
随后`ci-scheduling-v2-first-green.json`记录实际全19成功、完整独立制品与20分39秒/173.3runner
分钟，并绑定同源码第二次完整运行43952795958的新55分钟等待；两轮和完整冷缓存验收不提前标通过。

## 第二轮CI实施：指定失败修复的独立检查点 — 2026-11-17

定点同步当前状态、导航、唯一台账、测试和Release Safety边界；新增
`ci-scheduling-mounted-contract-repair.json`，保留全部旧JSON。
旧43907985394运行仍为failure，五项父workflow查找错误已修，完整UX2556及CI控制通过；
第二轮19-job拓扑和两次新全绿计时尚未完成，生产不变，不宣称提速。

## 最新：首轮优化CI失败与最小修复已同步，精确全量复跑待派发 — 2026-11-17

定点更新Project State、文档导航、唯一Small Host状态台账、测试入口、Release Safety合同及证据索引。
新增首轮失败与本地修复两份脱敏回执；精确CI43888192134/attempt1在43分29秒失败于Web两shard，
其他必要质量检查通过但没有发布制品。源码/官方日志SHA、失败根因、原门禁/90秒预算保全及本地
Node152、Python16+102、lint/typecheck、Actionlint验证均留有记录。失败用时不冒称优化收益；
修复后新普通完整CI和真实55分钟等待仍待执行。CI-only修改不要求重部署已验证应用；旧证据、用户
tsbuildinfo及无关工作区资料不改。

### 71342129生产部署完成及初始CI优化候选（2026-11-16历史记录）

将项目当前事实从部署前阻断同步为71342129/schema0061已部署、独立验证；新增脱敏发布证据
`ci-zip-markdown-production-release.json`（4,958 bytes，SHA-256 `fd17ce5d79dbe32ac0c087833d472e9d4256951dde855316415d85b8c9cc7d5a`）。
同步Project State、导航、Small Host唯一台账、部署指南、部署环境合同、测试入口、证据索引及
Archive合同；旧部署前记录保留并明确标为历史。旧JSON与用户原始工作区输入不改写。
产品验收仍由用户负责；CI调度优化尚无新完整CI收益实测，不能宣称已提速。

## CI调度执行合同同步 — 2026-11-16

接回并审查15文件CI-only候选，新增`ci-scheduling-verification.json`，同步当前状态、导航、测试、
唯一台账、证据入口及Release Safety合同。全模式固定8 quality/10 total；Web14完整聚合，Settings470
真实blob/JSON逐例聚合并保留独立restore1，Reader不再等待不消费的API产物。新增原60文件SHA与54处
测试体超时绑定，避免--list默认时间误判；未更改原测试或资源预算。新完整CI/55分钟等待与实际耗时
比较仍待执行，不宣称CI通过或提速；原历史JSON、原本机运行失败和用户资料不改。

## 部署前文档同步：清理完成、现役恢复、fresh发布待容量（历史）— 2026-11-16

定点更新Project State、导航、部署/环境、测试、证据入口和唯一Small Host台账；
不重整README/AGENTS、Archive源码合同、其他任务资料或历史JSON。
新增`ci-zip-markdown-production-resumption.json`（15,632 bytes），记录两项具体
确认后的清理、独立191条journal/保留备份复核、候选完整加载后的原容量拒绝、
唯一现役2463/0061恢复与19:02独立运行/八文件检查；首次只读cycle抄错失败保留。
最新实际差31.4MiB，额外169.4MiB传输包清理尚未获准；不扩大授权、放宽门槛、
重放hold/load/旧2463操作或伪造load成功。新独立0061备份/clean审计/候选部署
仍未执行；CI优化继续隔离。现有ci-zip-markdown-*的-text规则覆盖新证据，
未修改产品/CI源码、提交/推送或派发新CI，用户cache及原证据字节保持。

### 前一ZIP完整CI/保留备份同步（清理确认前历史）

定点更新Project State、导航、Archive合同、部署/环境、测试、证据入口和唯一
Small Host台账；README/AGENTS、原历史回执和其他任务资料不重整。
新增`ci-zip-markdown-independent-release.json`原字节保存34,511-byte证明：
7134/43820675687六job全绿、57分47秒和真实新55分钟双时钟等待，原全部质量/
资源/OCI/内嵌源码通过。原first-read的in_progress与失败回执不改写。
新增`ci-zip-markdown-production-readiness.json`只投影只读容量/保留备份/恢复镜像/
八文件保全及首guard失败；原则只留一份旧备份授权不冒充两项具体清理确认。
约3.58GB可用对7.36GB原预算仍拒绝，没有清理、停服、恢复、迁移或部署。
新增`ci-scheduling-isolated-verification.json`原字节保存7134/15文件候选的本地证明，
归档时重验源文件和日志SHA；Settings collection和blob merge4不代验470或CI收益。
只在ZIP成功部署后恢复新完整CI实测；产品验收仍归用户。
`.gitattributes`仅追加这两组新证据的-text字节保全规则，不改变已有归档。

续跑定点追加`ci-zip-markdown-cleanup-controls.json`（13,342 bytes）：Linux最终
74/0skip与实际Python3.6.8宿主重叠20项，保留真实父目录移动失败、旧缺dataclasses
及无stdout探针失败。17:26新元数据预检仍容量拒绝/confirmation false，预测约
89MiB余量不是清理结果；只链接同一台账，不归档private closed context或真实文件
身份。该JSON沿用已有ci-zip-markdown-*的-text规则；无新CI或生产清理/部署。

### 前一ZIP候选专项与工作隔离检查点

更新Archive合同的默认正文层级、任意辅助目录Markdown资源、显式分类/归属、
catalog v1可选标记兼容、原小预算准入和提交级SHA/整ZIP回滚边界。
Project State、导航、部署/环境、测试和唯一Small Host台账同步当前优先级：
先回归/普通完整CI/独立制品/fresh部署，之后才恢复已在任务临时区保全的12份
CI改动。原六job与source-proof一并恢复，不独带新的八job证明。
不重整README/AGENTS，不重写原失败或2463生产发布JSON，不修改其他任务资料、
用户来源或构建缓存；产品验收仍归用户。
新增`ci-zip-markdown-verification.json`与`ci-zip-markdown-inputs.json`只记录最终
专项API615/6、ZIP98、PG36/0skip、重叠初次checkpoint及全部实际失败/原字节SHA。
完整collection7010与213 portable控制保留原稳定ID，但不是CI运行通过；
1424输入、19 protected及12暂停CI文件已核验，原生产状态/备份不改写。

## 2463f298/0061发布事实同步与CI优化接续 — 2026-11-16

仅定点更新原八份入口/运行文档及本台账，不重整README/AGENTS或改历史JSON。
新增`ci-cold-merge-production-release.json`从63/64/74/75/78/83/84成功回执投影
聚合事实及原始SHA：已部署/独立健康、两备份、原8文件可逆保全、正确生产swap、
原子指针和最终224重叠控制。79/80冻结全卷假设失败保留；用户写入已恢复，原
871 imports全部字节仍在备份，15个live文件的具体删除原因未证明，不改称已知。
Small Host继续是唯一剩余工作台账；CI调度优化须新完整CI实测，产品验收归用户。
本次状态同步不重放部署/来源，不修改其他任务资料、旧备份或用户构建缓存。

## 前一完整CI通过及部署前重复无主文件保全（历史）— 2026-11-16

仅定点同步原八入口，不重整README/AGENTS、专题架构、旧历史或其他任务资料。
Project State/导航保持短入口；Small Host仍是唯一进度和剩余授权台账，
Testing区分真实全量CI、独立制品成功与生产clean=false，Deployment/环境
同步fresh旧版恢复、未备份/迁移及隔离未授权的边界。CI耗时调查仍在部署之后。

新增`ci-cold-merge-independent-release.json`原字节保存34508-byte独立精确证明，
六job/6909/115实际执行、原14/470+1/9/27冷帧及五memory通过，35 blobs/23
应用层diff IDs/393 API文件和Web revision核验；不改旧first-read的in_progress。
`ci-cold-merge-production-held.json`持有失败46与后续同192MiBexit1/OOM=false
及独立8重复对象参考检查，只保存聚合/哈希，不持久化真实文件身份/路径/内容。
这些8文件没有移动/删除，不能把诊断exit0或byte重复当成release clean PASS。
12无关文件+用户cache及109既有reliability JSON按raw冻结；旧失败/属性不改，
新证据沿用已有ci-cold-merge-*的-text规则。本批没有新产品、依赖、测试、
workflow或migration改动，没有新CI派发或部署，待归档不是新发布验收。

续跑追加`ci-cold-merge-deployment-executor-controls.json`，只记录任务临时目录
65/66准备：Linux113/0skip、Windows101/12权限skip由Linux补测，首97证据保留。
原入口定点链接同一台账；不把离线控制写成隔离授权、新63/64回执或部署成功，
不新增长期总览/产品命令或重整历史。原109回执、12无关文件及cache仍按raw保全。

## 前一冷合并准入修复及完整CI接续（历史）— 2026-11-16

仅定点同步原七知识入口，不重整README/AGENTS、旧历史或其他任务资料。
Project State/导航给短失败与待验证入口；Small Host是唯一进度台账；
Backend/API持有函数内真实策略解析、receipt先行和passive延迟边界；
Testing区分Linux244、重叠cold54、原浏览器4+2、五memory/静态及collection，
明确本机Chrome/host-backed诊断不替代新完整CI。证据入口保留全部失败，
尤其0执行grep和--list虽写passed但执行计数为0，未知SHA不能补造。

新增ci-cold-merge-failure保留三日志/两ZIP、27原失败ID和同一NameError；
ci-cold-merge-verification负责定点验证与全部限制；ci-cold-merge-inputs负责
1423输入（1421原输入不变/一处产品导入/一新测试）、550 Web、API快照、
74旧物理回执和13无关文件保全。前次worker-budget派发/首读按原字节归档，
新派发/首读另记实际candidate/run及新55分钟双时钟等待。只给本轮
ci-cold-merge-*追加字节属性，原属性/证据不改。其余部署/迁移政策不变，
不把局部通过、实际collection6912/新增115或产品委托用户改写成已验收。

## 前一小预算 worker 注册/单次待机与失败取证（历史）— 2026-11-15

仅定点同步现有知识入口，不重整README/AGENTS、旧历史或其他任务资料。
`PROJECT_STATE.md`/`docs/index.md`给当前失败和待验证边界；唯一进度仍在
`SMALL_HOST_IMPROVEMENT_STATUS.md`。`BACKEND_AND_API.md`负责真实入口/模型闭包/
单次待机生命周期；ZIP合同负责不变的资源边界和更高combined idle代价；
`OBSERVABILITY_CONTRACT.md`负责只读脱敏失败取证；testing明确Linux142、
ORM10/投影5与新Linux75/原Nginx1/Windows guard18的独立范围，不覆盖Windows
整批失败、Linux收集/中断失败或真实ZIP54两项失败。新增helper严格只读
libmagic发现边界只属于测试，不能写成产品MIME禁用/预热或资源门槛放宽。

`ci-worker-budget-failure.json`保留4ca1ed5正式原180秒资源失败、五日志/四ZIP
及OOM未知。已生成`ci-worker-budget-verification.json`/`ci-worker-budget-inputs.json`，
分别负责诚实的定点验证/全部失败保留与1422输入/69原物理回执/13无关文件
保全；实际收集6904/新增107不是全量执行。唯一旧gzip参数ID的mtime变化经
未改动builder正向编码证明，不改fixture或让不同平台全部legacy ID伪一致。
随后dispatch/first-read记录新candidate/run及新真实55分钟等待，不重写旧Reader回执。
当前1422输入明确区分1413旧清单中14变化、两项旧清单外的既有Git基线脚本、
七新代码/测试文件；15项API实际改动不冒称原700全不变。
新worker-budget证据属性保留字节，旧freeze按raw SHA核对。

## 前一Reader原生滚动物理位置栅栏与正式失败保全（历史）— 2026-11-15

仅定点同步七份已有文档，不重整全仓、改README/AGENTS/全局记忆或旧回执。
Project State/导航保持短入口；唯一Small Host台账维护实际失败、本地修复、
后续55分钟自行读取/失败继续修/成功部署再优化CI的当前进度。
Frontend Architecture持有边界物理位置栅栏合同；Testing持有原25/43用例
主体保全、最终37/45/UX2556及真实passive延迟控制的验收边界。
证据入口区分正式API6794/Web14/Settings470+restore1通过、Reader8/1失败
与独立诊断9通过，不把诊断或旧151ms未复现变为产品验收。

新增`ci-reader-scroll-failure.json`核验四日志/三ZIP和真实120px回退；
`ci-reader-scroll-verification.json`记录本地控制/静态及新550输入Windows构建；
`ci-reader-scroll-inputs.json`冻结1413输入，仅4原输入变化，保护700 API/schema、
64历史回执及13无关文件。原离线dispatch/first-read只按原字节归档；本次新
dispatch/first-read将分别登记实际新candidate/run和真实新55分钟等待。
仅给新`ci-reader-scroll-*`追加`-text`字节证据属性，旧属性/证据不变。
普通完整CI不复用旧质量/资源，不改原测试、native/memory/workflow预算或
生产/配置/来源/唯一备份，剩余产品验收仍归用户。

## 前一离线批次状态延迟与持续发布授权（历史）— 2026-11-15

定点更新Project State、导航、唯一台账、离线/可观测性合同和证据入口，不重整全仓。
Testing、Deployment、部署环境和发布安全入口同步最新持续执行授权；原暂停
检查点标历史，旧来源/资源/停写备份/迁移政策及原始回执内容不改。
当前入口明确旧“派发后暂停”已被新55分钟自行查看/持续修复/成功部署授权覆盖；
原60秒真实21份、470+restore1、单worker和资源门禁不放宽。
`ci-offline-latency-failure.json`只记录本次正式失败与脱敏ordinal时间线；旧证据、
README、AGENTS、Web CLAUDE和无关资料保留，本地控制不冒称发布。
当前源码范围已扩至监督PG离线进度快照收敛、原250ms进程退出等待及空恢复lane
准入；合同分别由离线与可观测性页面维护，不在入口复制详细执行/租约规则。
初期多个局部修复的原21份测试仍失败；空lane和最新交接候选也未通过Windows
原用例。旧失败/派发字节不重写，也不把原生期限和维护门禁标成已取消。
接续证据已证明空lane和有界健康交接候选在Windows原21份用例仍失败；
新增13项交接控制不改原17监督测试。入口/合同明确尚非Linux吞吐修复，
最终真实PG371/5 skips、Node214和静态已通过；新完整CI仍需独立核验，
不将第一轮owner夹具失败或部分PASS隐藏。
新增`ci-offline-handoff-verification.json`负责最终371/214/静态、Windows失败和
首次包独立诊断；`ci-offline-handoff-inputs.json`负责1413原始工作文件输入、
700 API/schema及550既有构建输入核对、62历史回执/13无关文件保全。
不新增另一状态台账，下一次普通CI的实际SHA/run由独立派发回执登记。
归档前实际发现Git会将四份新/待归档JSON的CRLF改成LF，字节守卫已阻止提交；
仅追加新offline回执及这一份旧dispatch的`-text`属性，保留原始回执字节。
既有reading证据、业务/质量输入和其他属性不改；此归档规则不放宽CI门禁。

## 前一Reader原生取证与主失败保持（历史）— 2026-11-15

项目仍为Next前端＋Python服务的monorepo；仅定点同步，不重整文档架构。
README、AGENTS、Web CLAUDE、全局记忆和旧历史证据保持原样。

| 所有者 | 本次处理与唯一职责 |
| --- | --- |
| Project State / docs index |短入口更新，明确151ms产品根因未修明及提交后暂停；原检查点标历史 |
| Small Host Status |唯一当前台账，保存正式8/1与本地诊断/验收边界 |
| Performance / Release Safety / Testing |原门槛、真实两阶段主循环、可选归因及失败后独立诊断不替代主FAIL |
| Evidence index |链接三份独立机器证据，不覆写旧派发或失败 |
| 本台账 |记录本轮职责/边界，不新增另一状态总览 |

新增`ci-reading-capacity-failure.json`负责四日志/三ZIP、原151/150失败及其他
质量成功/发布skip；`ci-reading-diagnostics-verification.json`负责原生控制、
全部失败尝试及最终43/379/89/100/源码36/静态证明；
`ci-reading-diagnostics-inputs.json`负责1410原始工作文件输入和保全。
只改四个既有harness/workflow及新增一个CI控制，原其他1405输入、62历史回执/
13无关文件不变，不删除旧断言/skip或放宽资源预算，不改变业务/依赖/migration。
原`ci-release-contract-dispatch.json`仅按原字节随本次归档；新独立
`ci-reading-diagnostics-dispatch.json`登记唯一空quality source普通完整CI，
确认即暂停，不等待/回查/安排/取消/部署，不把未复现当产品修复。

## 前一普通CI最终失败与严格安全合同修正（历史）— 2026-11-14

定点同步Project State、导航、唯一台账、Testing、Release Safety及两证据入口；
不重整全仓、不改AGENTS/全局记忆、旧回执或无关资料。
新增`ci-full-quality-final-failure.json`区分整次最终仅Web失败/三诊断ZIP已验证，
不覆盖仍在运行时的旧Web快照；`ci-release-contract-verification.json`和1409
输入记录单一测试修正、33拒绝控制、源码36/Python100/Node77及静态/保全。
业务/workflow/依赖/资源输入不变，五个runtime用例与所有新CI门禁保留。
选择性提交/推送并只派发一次空quality source完整CI；随后
`ci-release-contract-dispatch.json`出现即暂停，不等待/安排/取消/部署。

## 前一独立导入停止与部分Web失败检查点（历史）— 2026-11-14

新增`production-stall-recovery-followup.json`保存当前执行的单次定点停止、
4来源真实哈希保全及独立空闲/11容器保全，不覆盖旧事件或冒充部署。
新增`ci-full-web-failure.json`保存普通CI的Web44/1旧工作流断言失败和当时仍
运行的整次快照；诊断制品只有元数据，未下载或验收。
仅更新Project State、导航、唯一台账和本索引/证据入口；源码/测试/工作流/
1409输入及旧回执保持不变，未新提交/派发/取消CI或部署。

## 取证GET容错与一次普通完整CI授权 — 2026-11-14

用户报告b84ac1d/43599055418再次失败后，明确允许直接提交普通CI完成构建。
仅定点同步原九文档的当前入口、唯一台账、测试/发布/环境合同及证据索引；
不重整全仓、改AGENTS/全局记忆、旧回执或无关资料。新增
`ci-image-only-selector-failure.json`分担正式16秒builder/原API日志取证失败/
HTTP原因未知及制品0；`ci-evidence-transport-verification.json`与1409输入
记录初始26红测、最终100/Node77控制及有限同GET/脱敏，非Linux/完整CI验收。
旧`ci-image-only-selector-dispatch.json`保留原字节并随本轮选择性提交留存；
随后独立`ci-full-quality-dispatch.json`只登记实际新候选/唯一普通CI。
原工作流、两份SHA补丁、所有原业务/依赖/测试/资源门禁不改；空quality source
重新执行完整六job，不扩展旧image-only直系规则或继承旧质量/内存结果。
确认派发后暂停，不等待/轮询/安排/取消/部署，生产/配置/唯一备份未动。

## 前一精确selector授权（历史，唯一镜像CI已失败）— 2026-11-14

用户另行批准精确测试/来源策略/检出证明、选择性提交/推送和一次仅镜像CI。
仅定点同步原九份文档的当前入口、唯一台账、发布/测试/环境合同及证据索引；
不整理全仓、改AGENTS/全局记忆或重写旧回执。旧三份诊断和派发保留原时点/
字节，新增独立`ci-image-only-selector-lineage-verification.json`与输入清单
区分本轮授权、固定全Git链、原37/新增34、clean/dirty Node77、真实浅克隆
及静态证明，不把它们当作新完整质量/Linux内存/镜像或生产验收。
原SHA workflow补丁保留；新增第二份精确补丁只调整两处depth3和追加控制，
正式来源/已提交Git的CLI预检在提交后重新执行，不用旧缓存充当官方核验。
实际candidate/run另由`ci-image-only-selector-dispatch.json`登记；确认唯一
派发即暂停，无结果轮询/等待器/安排/取消/部署，回执出现后禁止重复派发。
其余应用/依赖/原质量用例、资源/制品门禁、资料/配置/唯一备份和无关文件保全。

## 前一控制失败与独立Git夹具诊断（历史）— 2026-11-14

用户反馈74f4636/43591310367失败后，定点同步Project State、导航、唯一台账、
Release Safety、Testing、Deployment/环境和证据索引；不重整全仓、改AGENTS/
全局记忆或旧证据。新增独立`ci-image-only-failure.json`保存正式九秒builder、
策略37/Node71-1、镜像/来源证明未执行、制品0及六次GET/原始日志指纹。
`ci-image-only-selector-verification.json`和输入清单保存干净精确红测、两原
场景/五新增Git夹具、干净/脏Node77及原策略37，未运行新Linux资源/完整CI。
只改selector测试、不改实现/业务/依赖/workflow/资源门禁；原直系parent/旧
测试不变策略明确仍拒绝新候选。再次仅镜像范围须单独审核/批准，未commit/
push/dispatch或部署；原派发/10–12目录现场和无关文件保全。
1406清单＝原1404不变＋两现有selector文件，非新增业务源文件或全仓数量；
清单初版方法拒绝在写回执前，原方法/日志保留，不掩盖或改写旧输入证明。

## 前一受保护镜像补跑与null状态修正（历史）— 2026-11-14

按用户明确批准，仅定点同步Project State、导航、唯一台账、Release Safety、
Testing、Deployment/环境和事实证据索引；不整理全仓、改AGENTS/全局记忆
或旧证据。4481fa3/43578495558四质量成功、470+restore1完整，旧镜像门禁
在正常null失败字段读取时崩溃，未有可部署制品或资源通过。
新增独立`ci-build-images-failure.json`、`ci-image-only-verification.json`及
`ci-image-only-inputs.json`分担正式失败、实际本地回归/保全、源码冻结。
原`ci-offline-optional-dispatch.json`按原字节保留历史时点。
默认完整六job保留；一次性已通过质量来源、直接修复parent、原应用/依赖/
测试输入不变、SHA绑定workflow补丁和生产者/消费者同证核验属于当前发布合同。
原五例内存、镜像与制品门禁全部新跑；不是新完整质量CI或任意跳过开关。
随后`ci-image-only-dispatch.json`登记唯一新候选/run，确认即暂停，不回查/
等待器/安排/取消/部署，旧两次导入终止授权不复用，生产/唯一备份不动。

## 离线子进程可选依赖与独立CI失败 — 2026-11-14

用户报告4a943ea的43566365014失败后，定点同步Project State、导航、唯一台账、
Testing、Observability及事实证据索引；不重整目录、修改AGENTS/全局记忆或旧回执。
新增`ci-offline-optional-failure.json`保存63分32秒job、完整469/1矩阵、
原21-copy准备失败、四日志/三ZIP及真实trace/worker关联，不冒称job超时、
独立Dexie行验证或新的monotonic等待。原PG poll1/poll20等日志成功只属于旧run。
`ci-offline-optional-import-diagnosis.json`保存308源码副本、三组交替Windows
纯导入/实际文本包对照与九项AUTH_ENABLED=true补充探针，不替代PG/浏览器/资源验收。
`ci-offline-optional-verification.json`和1399输入保存最终API486/72显式跳过、
CI72/离线Node205、原红测/两次失败方法、静态/单head及十三保护文件/
10目录2103旧文件保全；不累加重叠用例，
旧548构建输入不变不称新build/PWA。五个应用文件仅改变import边界，业务AST保留。
原`ci-settings-completion-dispatch.json`按原字节纳入本轮选择性提交，描述旧时点；
随后独立`ci-offline-optional-dispatch.json`只记录实际新提交和唯一run。
无项目job/step总限时，但GitHub每job六小时平台限制仍在；确认后暂停，由用户反馈，
不轮询/等待器/安排/取消/部署，不复用旧导入终止授权或继承旧CI局部成功。

## CI完成耗时观察与暂停边界 — 2026-11-14

按用户最新明确授权，两个workflow移除39个自设job/step总限时字段；
不是提高用例/worker/PG/资源/逐帧预算。GitHub每job六小时平台限制仍在，
确认唯一派发后立即暂停，不等待/轮询、建立安排或部署。
定点同步Project State、导航、唯一台账、Testing、Deployment/环境及
Observability的轻量核对合同；不重整目录、改AGENTS/全局记忆或旧证据。
原`ci-worker-startup-dispatch.json`按原字节纳入本次选择性提交，描述其旧时点。
新增`ci-settings-completion-failure.json`保存530a55b的正式超时及431/六项
尾部失败、不完整gate、四日志/三ZIP和中止等待的真实记录；
`ci-settings-completion-import-diagnosis.json`保存Windows实际内存核对前后
三路径各三样本，不外推Linux/整次CI。`ci-settings-completion-verification.json`
及1398输入记录新最终API307/60、CI72、静态/单head、workflow/AST保留、
十三保护文件及09目录1790文件保全。旧548构建输入未变，不称新build/PWA。
随后独立`ci-settings-completion-dispatch.json`只登记实际提交及唯一run；
其存在后保持暂停，由用户反馈结果，不继承任何旧run的局部成功。

## 可靠性发布授权 — 2026-11-13（CI失败，修复待发布）

按最新“验收由用户做，提交/等待CI/部署由本任务做”更新同一状态台账、
Project State、导航、Deployment及环境合同；旧本地-only限制保留为历史。
不重整目录、不重复运行用户验收、不放宽自动门禁，不修改旧失败证据、
无关tsbuildinfo/审查/清理记录或全局记忆。候选adc80ac的CI43389645130
已在50分钟后读取失败结果；API/Web失败，Settings原60分钟超时，下游跳过。
CI阻断修复、测试fixture失败和验证边界仍记录在同一台账；精确新CI及
部署尚待实测。源码重载/扫描焦点合同和既有证据目录按实际修复同步。
最终修复补同一依赖的一次性编辑器种子、按消息/请求消费Undo/Redo、
pending cell及扫描焦点恢复；99场景/20次picker/12扫描组、Node2591和
548输入隔离构建记在同一台账及`ci-repair-verification.json`，原红测保留。
新增机器输入清单只做溯源，不是另一份当前总览或生产验收。
修复提交829e1b7及新CI43424349497的50分钟首次读取边界同步同一台账与
两个入口；新增独立`ci-repair-dispatch.json`，旧派发/失败回执不覆盖。
等待期宿主只读锁链和容量风险只记在原台账，未新增另一套总览或生产写入。
43424349497在50分钟后读取API/Web失败并按用户要求取消；新增
`ci-fixture-verification.json`及输入哈希，记录三项PG失败、错绑停机夹具和
Unicode未settled预览断言的真实红测/最小修正，同步原台账与入口。
未改业务/工作流/门槛；条件式辅助SQL取消授权仅记边界，生产尚未操作。
夹具修复选择性提交/推送2ae0ed0；新增`ci-fixture-dispatch.json`绑定
CI43436935411及22:38:46.069725首次读取边界，同步同一台账和两个入口。
该run在50分钟后读取Web失败并单次取消，Settings取消前五项失败不是超时。
新增`ci-focused-verification.json`及精确输入，记录两项旧静态合同、人工扫描
遗留任务的PG红测/39项回归、源码9项及五个拒绝控制；同步同一台账与入口。
只校准测试及其精确收尾，不改应用/工作流/原门槛，不升级为完整CI或部署验收。
发现两项e2e也属于548项构建输入后拒绝沿用旧构建；新隔离构建与输入/副本
哈希通过，新增`ci-focused-build-inputs.json`保留精确溯源。
派发前发现API默认PG端口与原seeder守卫不兼容；仅对齐API job自己的
65438临时库，原六job及所有其他字段/门槛保持。同步Testing的端口合同、
同一台账及入口；新增`ci-api-port-verification.json`/输入，不覆盖a8d859b回执。
11月14日端口修复5fcb835选择性提交/推送后，同步同一台账与必要入口；
新增`reliability-2026-11-14/ci-port-dispatch.json`绑定完整CI43459604614及
00:57:59.560391首次读取边界，不继承旧CI成功或声明部署。
随后用户两次另行要求立即结束卡住导入；同一台账记录两项不同执行及来源、
完整锁链/字节核验、单次辅助SQL取消和原服务自行回滚，必要入口同步。
新增`reliability-2026-11-14/production-stall-recovery.json`保留脱敏操作/保全、
原方法守卫拒绝及新代码覆盖边界；不保存原业务ID、源内容或SQL，不重写旧回执。
证据索引将本日派发与事件登记归到顶部，不另建当前总览；工作流/业务/migration
和部署配置未改，生产仍旧版，CI/制品门槛与用户负责验收的边界不变。
43459604614在00:58:03首次读取，满足50分钟边界；最终Web失败、Settings
四项失败后达原60分钟上限，本轮未发取消请求，下游发布跳过。
新增独立`ci-port-failure.json`，复核四份官方日志和三份诊断ZIP摘要；
同步唯一台账及必要入口为修复中，保留派发/事件回执的原时点语义，未部署。
Task Center动作夹具加入原身份回执与精确finally收尾，新PG回归直接执行
其embedded Python；Node四项直接执行原TypeScript失败路径，防止只测helper
却再次漏掉finally。Web恢复断言改为真实并发比较/显式接受及按文件身份等待
refetch；既有mounted门禁保留全部原场景并追加三个宽度组，工作流不变。
同步Testing、唯一台账及必要入口；新增`ci-recovery-verification.json`、
`ci-recovery-inputs.json`和`ci-recovery-build-inputs.json`记录本地结果/失败方法。
三e2e属于548构建输入，重新隔离构建而非继承旧输出；不冒称新完整CI或部署。
修复7f8a642已选择性提交/推送十九个任务文件；同步唯一台账、Project State、
导航及证据索引为完整CI43483733253等待中。新增独立`ci-recovery-dispatch.json`
绑定02:33:11.802991确认派发和03:23:11.802991首次读取边界，不覆盖旧回执、
不创建安排，不继承旧成功项。十三个无关文件继续保全；生产未变，
两次定点终止授权已经执行，不将00:44:39历史空闲快照当作当前状态。
43483733253在03:23:11首次读取满足50分钟；API原45分钟full-suite超时，
Web比较定位超时；03:26:36单次取消并独立确认，两发布job均零step、未部署。
新增`ci-recovery-failure.json`保留三份既有job日志/两份官方诊断ZIP摘要、
真实trace最后动作、实际main红测及GC成本观测；同步唯一台账与必要入口为
修复中。零step日志请求失败和初版耗时归属错误另存，不当作应用根因；
原门槛/源码/生产事件回执及十三个保护文件保持，不重复取消或创建安排。
补查Settings原日志发现取消前另有一项真实分页失败；新增独立
`ci-recovery-settings-failure.json`，原文件trace关闭，不冒称存在trace。
同步Testing、唯一台账及必要入口：严格弱引用探针仅在仍活着时全堆GC、
真实main下唯一footer而非contentinfo、原插入materialization后再建立分页基线。
新PG回归通过真实认证/API及原follow-up复现跨快照20/21差异；原断言和
45/60分钟、90/20秒等边界不放宽，不改变应用/API/migration或部署配置。
新增`ci-probe-pagination-verification.json`及源码/构建输入清单，登记最终
API/PG39、mounted102、Node2510/CI62/PWA20、静态检查及新548输入隔离构建。
1391项最终输入/十三个保护文件无漂移，自建PG核验后停止、资料保留；
本机运行时不冒充CI，不新增另一套状态页或宣称完整CI/部署通过。
修复74a1e86已选择性提交/推送十九个白名单文件；同步同一台账和必要入口
为新完整CI43503483829等待中。独立`ci-probe-pagination-dispatch.json`绑定
04:38:55.083438确认派发及05:28:55.083438首次读取边界；当前任务内完整
等待50分钟，不覆盖旧失败/生产事件回执、不创建安排或改变生产。
43503483829在05:28:55.244142首次读取满足50分钟双边界；05:39:07独立
确认失败结束，取消请求0次。同步唯一台账及必要入口为Web测试修复/CPU诊断中；
新增独立`ci-probe-pagination-failure.json`记录API6656及Settings470+restore1
成功、Web五项旧交互语义失败、阅读math10000 cold0真实213ms超原150ms。
四份官方日志/三份ZIP摘要与来源核验，发布job跳过，不作为部署制品。
本地挂载117保留原102场景并追加三宽度15例；首轮总console断言失败单独保留，
修正仅精确匹配三次刻意500的消息、请求URL和数量，不放宽未知错误门槛。
Files15仍覆盖显式移除；未改业务/工作流/migration/部署或旧PG状态。
最终真实API/TestClient75、Node UX2510/CI64/PWA20、lint/typecheck通过；
两e2e变化拒绝旧构建，548输入同安装依赖新隔离build及1391最终输入核对通过，
十三保护文件无漂移、索引空，不冒充完整精确CI或Linux/生产验收。
源码/附件合同只校正既有验证说明：held first finalize下的串行上传、原回执
先读后显式重试、caret替换/插入、自动KEEP与独立Files detach；历史记录未改。
新增`ci-runtime-frame-diagnostic-dispatch.json`绑定精确失败SHA、43514182245、
05:50:15.070938派发及06:40:15.070938首读边界；原九例完整顺序/门槛保留，
任务内新monotonic等待，不建安排；diagnostic-only不冒充发布或根因已修。
43514182245已失败结束，首读06:40:15.205718满足wall-clock/3000.015秒双边界；
新增独立`ci-runtime-frame-diagnostic-result.json`保留18测量/54冷CPU及原失败。
沿用同一台账，校正当前入口的“等待”说法；原213ms未复现仍不标已修。
更新Performance合同的测量v4：每帧/每wheel共享真实DOM锚点，完整保留raw
reversals、chronological frames和longTasks；原输入/预算不变，不修改应用策略。
新增`ci-runtime-frame-verification.json`及最终1391源码/新548构建输入，
登记Reader42保留原39、collector红5/8和绿25、Node2519/CI64/PWA20与静态。
旧quiet夹具未先等edge settled、Files回执schema初版方法失败均保留；修正方法
不伪造产品故障、console/page数据或发布通过。重新核验十三保护文件/空索引，
不改规则、全局/生成记忆、无关资料或旧失败；完整新CI和安全部署仍待完成。
候选b2d3a65选择性提交/推送二十文件后新增独立`ci-runtime-frame-dispatch.json`，
同步同一台账及必要入口为完整CI43531859718等待中，绑定08:06:06.651342
派发和08:56:06.651342首读wall-clock边界及新3000秒monotonic等待。
派发不证明成功或部署、不覆盖旧失败/诊断/生产事件，不建安排或改变生产。
43531859718首读08:56:06.772164满足完整3000秒双边界，09:09:01确认
Settings原60分钟超时结束，本轮未发取消请求；同步唯一台账及入口，不再写等待。
新增独立`ci-runtime-frame-failure.json`保留官方四日志/三ZIP、344项取消前通过、
API关闭后五项打印失败、未完成gate JSON及同名耗时对照，不冒称可部署制品。
最小应用修复只去掉监督child退出后的强制idle等待，保留下一轮全租约/核对/
停止和空队列节流；同步Observability、Testing、台账及必要入口。
新增`ci-settings-scheduling-verification.json`及1392输入保留循环红8/9、
最终API153/43、CI64和静态/单head；PG慢poll20检查交新完整CI，旧548 Web
输入不变不称新build。十三保护文件保全，不改规则/记忆/旧资料或部署门槛。
修复9a084146已选择性提交/推送十四文件；新增独立
`ci-settings-scheduling-dispatch.json`绑定完整CI43543975636及
10:01:44.250642 +08:00确认派发。同步唯一台账、Project State、导航和证据入口
为等待中：dispatch边界10:51:44.250642，原等待器10:03:18.450682启动后的
新3000秒monotonic边界使实际首读不得早于10:53:18.450682。未读结果、不继承
旧成功、不覆盖历史回执，不重整文档结构、改规则/记忆或操作生产。
新增同日`ci-settings-scheduling-waiting-preparation.json`登记改绑后的本地
77项独立消费者/安全控制、13份已有输出schema与3份DOM对照；同一台账及
必要入口链接该脱敏回执，不创建另一状态页。新消费要求精确17唯一监督单测
和PG两参数通过，不用函数名/重复/跳过填数；1392输入及十三保护文件保全。
原等待器仍运行，未查新CI/下载/操作生产，不冒称新应用或完整发布验收。
追加`ci-settings-scheduling-consumer-final-preparation.json`保留最终83项控制
及最终helper SHA：原470全通过/0跳过+restore1及摘要/实际计数一致不放宽。
旧b2官方Web/性能ZIP及提取字节的独立内容核验仅登记为方法诊断；不继承
给新CI或覆盖前77项/失败回执，同步唯一台账与必要入口，不改业务和生产。
新增`ci-settings-scheduling-first-read.json`保存实际请求10:53:18.448494及
收到10:53:21.276186、派发wall-clock3094.197852秒/新monotonic3000秒通过。
不改写原等待器时间或掩盖UTC预计的2.188ms差异；同步唯一台账和必要入口为
API/阅读比较成功、Web/Settings在首次快照仍执行，整次CI/制品/部署未接受。
原首读等待器结束后有界等待整次完成，不重复派发或建立安排，生产未动。
完整43543975636在11:04:21.516068 +08:00独立确认Settings原60分钟超时；
同步唯一台账及五个必要入口，不再把run写为等待中。追加独立
`ci-settings-scheduling-failure.json`登记451打印通过、三终止窗口失败、
未完成470/restore、实际running gate、四官方日志/三核验ZIP及同名344项
打印耗时少440.5秒；不冒称精确handler耗时或已修复全部根因。
API6674/3及17唯一监督单测/PG两参数、Web/阅读比较成功只属于失败run诊断；
发布job跳过，无取消请求/生产操作，原等待器和原制品保持不变。
冷启动修复继续沿用同一台账：`OBSERVABILITY_CONTRACT.md`维护按任务/格式
加载现有处理器、扫描/应用写回隔离及包含导入的维护预算；`testing.md`维护
新鲜解释器导入护栏、原错误身份/委托接口和四维护lane预算控制。
`app/services/editing/errors.py`是现有MessageEditError的轻量定义，原service
路径继续reexport；个人/系统归档类型共用既有`archive_task_status.py`。
不新增服务、执行池、migration、测试/CI预算或第二套状态入口；本机纯导入
观测不等于Linux整链修复或发布通过，旧资料/规则/记忆与无关修改保留。
新增`ci-worker-startup-import-diagnosis.json`登记同布局307/308代码副本、
每路径三次Windows纯导入及两次方法错误；不记录正文/ID/配置值或外推CI时长。
`ci-worker-startup-verification.json`和1395输入维护最后一次46模块API591/65
（包含新增23项）、CI64、静态/单head、十一项消费者拒绝控制和十三文件保全。
同一台账及必要入口只登记本地已证/新CI待派发，不继承旧run，不新增另一账本。

## 用户任务中断恢复 — 2026-11-13（本地，未发布）

沿用同一`SMALL_HOST_IMPROVEMENT_STATUS.md`，记录恢复的用户工作偏好和本批
取消能力、批量删除断点/成功失败回执、扫描独立停止/只读核对语义。
同步Project State、导航、API、Observability、Content Cleanup、Retention与
Testing；增量机器证据归入`evidence/reliability-2026-11-13/`，不重写11月12日回执。
不增加migration、包版本、另一份总览或全局记忆；一次提交授权已用完，
本批仍未提交/CI/部署。Linux、原64帧、实体设备、宿主恢复和完整发布门槛保留。

## 管理员定点恢复 — 2026-11-12（a0faa85后，未发布）

用户批准的一次本地检查点已提交为`a0faa85`，没有推送/CI/部署。
后续工作沿用同一`SMALL_HOST_IMPROVEMENT_STATUS.md`，同步Administration、
Observability、API与Testing：按需执行处理、原代次只读核对、原子审计、
管理员中断与业务取消区分、原账户恢复及重复attempt的开始边界。
无新migration或生产清理；机器回执归入本轮既有证据目录，不覆盖前一批。

## 可靠性整块治理 — 2026-11-12（未发布）

沿用`SMALL_HOST_IMPROVEMENT_STATUS.md`唯一当前台账；旧收尾内容标为历史，
Project State/导航只保留授权、候选0061与现役0060的区别。
同步源码上传原子性、Observability、Artifact、API、Deployment、Testing和
Known Issues：真实引用、保存回执/精确基线、父子监督、取消/清理边界，
以及Linux内存、完整逐帧、实体设备与宿主恢复未验。
本地合成回执见`evidence/reliability-2026-11-12/verification.json`。
跨入口复审补充代码示例与真实引用区分、缺失附件变换、`.cr`引用/搜索重映射、
block-builder-v4缩进语义、删除消息引用统计及未推进/停止中状态区别。
本轮源码清单、失败检查点及合成截图与机器回执一起保留，不生成另一份总览。
旧M/N/O与生产定点恢复证据保留；本批随后本地提交为`a0faa85`，
未派发CI、未部署或清理生产。

## 目标收束及队列事件 — 2026-11-12

新增`system/SMALL_HOST_IMPROVEMENT_STATUS.md`作为本目标唯一状态入口，按用户
结果汇总已有成果、发布层次、四块剩余路线与结束条件；压缩Project State和
导航顶部摘要，原方案顶部退为历史指针，用户原历史段落不改写。
新增`execution/SERVER_QUEUE_RECOVERY_2026-11-12.md`及脱敏证据：定点取消
阻塞辅助语句、原导入回滚/源文件哈希保全、两导出完成；没有生产部署或删除。
同步Adaptive Import与Testing的心跳跳锁合同、真实PG91通过/4平台跳过。
按最新指示停止扩展，不提交、不派发CI，保留工作区与所有回执。


## 小机器持续改进 — 2026-11-11

新增`planning/SMALL_HOST_OPERATIONS_2026-11-11.md`和
`execution/SMALL_HOST_OPERATIONS_2026-11-11.md`，记录A–D设计与分块验证。
同步Observability/Artifact的独立维护、事务本地时限、轮换预算和中断语义；
状态/导航区分未部署工作与3564cbf现役，不扩大自动清理范围。
B同步导入/Retention/Observability及API合同：显式放弃清理回执、
受保护路径/未知结果、独立待处理窗口与原任务重试、账户删除时最小回执移交。
C/D同步Reading tools/Observability/测试入口：有限阅读请求、认证隔离、
管理员归档真实性及读取恢复；性能合同补充仅诊断的失败源码CPU取证，
不替代完整CI或改变冻结阈值。
E/F同步Reading tools/Adaptive Import/API/测试合同：完整轮次保护回收、
100条遗留恢复、canonical事务租约及辅助进度隔离；新增small-host-2026-11-11
合成完整帧与源码hash摘要。原CI失败/诊断及本地专项边界保留在执行账本。
G同步Artifact/Context/Observability/测试合同：精确私有回传输入的持久
回收回执、同维护通道预算、活动任务保护、管理员单处异常摘要；不扩大
导入源或一般archive_upload自动清理。08b5011六项CI通过与G待验分开记录。
H/I同步Context/API/测试合同：失败回传的来源核对与恢复动作、20秒只读
生命周期、失败导航草稿保留、3秒成功反馈及同页Reader精确目标入口。
新增context-recovery-verification合成摘要/截图；G六项CI通过与H/I待验
分开记录，原失败、未测完整写入核对和小机器资源边界保留。
J同步Context/API/测试合同与context-write-verification合成证据：
确认写入和刷新分离、原意图/只读回执及字节核对、历史原字节恢复，
同时记录H/I Settings语言水合断言失败与修正。页面重启、整站CI及
长时间上传/生产验收限制明确，不扩大备份或删除权限。
K同步Adaptive Import/API/测试合同与import-upload-verification合成摘要：
首次上传请求绑定、只读回执、传输进展/静默中断、账户内暂放/重入与明确
本页释放；410不可用和临时读取失败分离。J完整CI失败与精确CPU诊断未复现
分别保留，新增reader-diagnostic-j摘要不冒称性能根因已修复。最后浏览器扩展
因本机临时空间容量预检未运行，不能由前一版12矩阵替代，原证据不覆盖。
L同步Adaptive Import/测试合同：已知task与ZIP目录的完整响应时限、原task
只读恢复、准确读取提示、缺失/畸形任务停止轮询；补真实组件双语回调与
Settings实际JSON结果的队列协议投影测试，区分已运行Node与未运行浏览器。
K末轮补粘贴编辑保留/只读复制/按内容缓存字节计数；Node2432、静态、
完整上传API/真实PG25及最新mounted12通过，后续整站仍单独验收。
用户随后明确批准E盘临时目录；AGENTS、测试路径守卫和Testing同步允许
`E:\chat-reader-temp`独立任务子目录，保留C盘旧资料及失败记录，不改变全局环境。
新增import-kl-mounted-final和import-kl-build-final机器摘要与两张合成截图；
544输入精确构建、API112（重叠）及CI来源23通过，整站启动策略拒绝仍待验。
提交前补reader实际解析/渲染计数分离（measurement v3）；新增
import-kl-submission-audit记录Node2434、静态、重复精确构建和依赖策略核验，
不把测量修正或未复现归结为卡顿根因。状态/导航只保留本轮当前摘要，
各轮失败与容量限制继续完整保留在实施账本和原机器证据中。
K/L整批7a4d61b与CI43025451379另记派发回执；后续M/N同步Adaptive Import、
API及Testing：未知COMMIT来源保全、主错误与清理失败分离、同ID canonical
重试的读取代次隔离。后续工作未提交，不属于刚派发的精确候选。
O同步本机可选导航/提示记录的拒绝降级、归档唯一进度动作及诚实待核对文案；
新增import-mno-verification和两张实际Panel合成截图。K/L新增ci-kl-acceptance
核对六job、四份质量制品、Web14/Settings470+1/Reader候选9及五内存场景；
旧baseline8/9、skip和镜像未独立下载均如实记录。M/N/O最新API229+2skip、
Node2472、静态、mounted12+12与544输入构建只作为本批本地验收。

## 可恢复操作发布及单份备份收尾 — 2026-11-11

- 新增 `execution/RECOVERABLE_OPERATIONS_RELEASE_2026-11-11.md` 与
  `evidence/release-2026-11-11/recoverable-operations-deployment-summary.json`：
  绑定3564cbf/CI42828329240、18项验收、授权A–D清理、唯一备份和复核警告。
- 收敛状态/导航/部署/运行风险入口；实施账本与体验复审标清最终完成状态，
  保留之前失败、候选和用户原有历史材料，不重写旧证据为成功。
- 更新导入/ZIP、Artifact、PWA、阅读工具、富Markdown和复制合同的发布状态；
  修正Retention的暂停/放弃/草稿TTL/任务窗口语义与Cleanup的既有手动资产GC事实。
- 核对根AGENTS规则、源码/远端/生产版本；未改应用、migration、部署配置、
  机器生成记忆或用户其他文件。后续仅本地文档提交，无新CI/部署。
- 单备份属于本次明确人工授权，不新增安排或更改helper的默认双份策略。

以下台账记录的是原检查点，待验收措辞不代表现役状态。

## 可恢复操作实施中 — 2026-11-10

第五轮CI后的增量：导入代理请求体/新连接/未知提交核对，触摸完整轮次
边界加载及跨设备进度显式接续。同步`READING_TOOLS_CONTRACT.md`、
`PWA_OFFLINE_RESILIENCE_CONTRACT.md`、`ADAPTIVE_IMPORT_CONTRACT.md`；
新增必需`reading-position-browser`双存储浏览器门禁，旧稳定性门禁不变。

新增 `execution/RECOVERABLE_OPERATIONS_2026-11-10.md`，以逐项待完成清单
记录选择顺序、任务恢复、ZIP 引用兼容及后续密度/离线/导出工作。
同步两份 Adaptive Import 合同和状态/导航的未发布边界。
新增 `evidence/recoverable-operations-2026-11-10/` 的源码摘要、隔离测试
汇总和十二组合成截图，同步测试说明及执行/证据入口；新增浏览器门禁
已接入工作流，但尚未派发。
追加逐单元准入、版本约束来源替换、JSON 有界资源等待及独立格式失败
的当前候选合同；来源修复十二组合成浏览器门禁与隔离并发回归另行留证。
追加富 Markdown / 阅读工具合同中的表格动作、CSV 解析与图片短时提示；
表格十二组与扩展图片六组门禁、失败修正及源码检查点在同一账本另记，
不重写之前的测试摘要，也不宣称整个计划完成。
追加来源选择/排除检查点，更新API参考及导入合同：逐项文件调整、
FAILED/PAUSED整份来源排除、来源版本核对、外层事务后清理及回滚保留。
现有十二组合来源浏览器门禁扩展上述交互，隔离PostgreSQL验证真实事务。
追加PWA合同中的逐对话失败清单、队列暂停、未完成项重试、附件策略确认、
流读取空闲超时和旧副本保留；离线浏览器门禁使用真实Dexie/包解析，
并明确HTTP/身份适配与完整PWA尚待验收的边界。
追加Artifact生命周期/API合同：普通文件的后台单文件ZIP、全部选项与
所选消息保留、跨终态请求标识去重、只读核对及显式原请求重试。
追加阅读工具/消息Markdown复制合同：3秒成功呈现、完整单消息导出回退、
5秒位置保存提示及聚焦暂停。新增两项十二组合浏览器门禁，
隔离API/PG及失败修正另留证，未将组件结果当成完整阅读稳定性验收。
追加代码轨道/附件单入口/预设折叠/任务重试分类及有界inline文本预览。
新增完成度审查 `execution/ux-audit-recoverable-operations-2026-11-10.md`；
最新2239条Web、190条边界API、导出108/API与17/PG及浏览器证据分别留档。
保留本地首次构建容量预检停止记录；后续新鲜容量检查通过，
隔离同源码、同版本依赖的Next完整构建通过；完整精确CI仍是发布前置。
只记录脱敏诊断与隔离合成测试；不记录真实 ZIP 正文、路径或用户身份。
原发布、用户清理与审查证据保留。首轮候选`65db720`/CI`42764243257`
失败及逐类修正追加到同一账本/审查/证据目录；不覆盖原检查点。
修正后2324条Node、108条API及Chromium专项通过，尚待新精确CI/发布。
追加第二轮`b7b1102`/CI`42775496659`失败汇总与新源码检查点：
API6308/阅读性能通过，Settings469通过、1个请求体观察错误；
Web10个旧导入断言修正，上传改核对真实服务端字节。
记录本地首次全并发Shell超时及限并发2324通过，不改门槛或删除失败证据。
第三轮`19a8253`/CI`42784946090`的Settings470+恢复1全部通过；
Context遗留显式恢复修正与源码摘要另记；原Bundle字节、焦点及错误检查保留。
第四轮全绿的独立制品/轨迹/源码/内存核验、检查器OCI索引和Windows换行
误报修正、英文文案截图补齐及容量阻塞另留证；旧证据不改写，现役版本不变。

## 阅读交互 / 缺附件 ZIP 精确发布 — 2026-11-09

新增 `execution/READING_INTERACTION_ZIP_RELEASE_2026-11-09.md` 和
`evidence/release-2026-11-09/reading-interaction-zip-deployment-summary.json`。
同步状态/导航、部署/环境/风险、测试、两份行为合同、审查/实施及记录索引。
绑定865b0a6、CI42594459199、三轮50分钟规则、最终备份/独立部署验收。
首轮CI旧定位、第二轮手机帮助越界、首次维护验证器误报和恢复均保留。
八份已修改文档只插入本轮说明，原字节保留，暂存不夹带用户清理/审查文件。
原候选/待CI文字保留为历史检查点，由最新发布摘要明确覆盖状态。


## 阅读交互 / 缺附件 ZIP 本地修复 — 2026-11-09

新增 `execution/READING_INTERACTION_ZIP_FIXES_2026-11-09.md`；
同步 `system/READING_TOOLS_CONTRACT.md`、`system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md`
与状态/导航。本轮工作树候选与现役 d61b9c6 分开记录，既有清理/部署历史和
用户证据保留。没有新 migration、依赖、离线格式或部署动作。
新增 `evidence/reading-interaction-zip-2026-11-09/` 的合成数据/截图与源码摘要，
同步执行/证据索引；记录专项及最终完整隔离Next构建通过，早期跨盘失败留档，
未以旧CI代替本次验收，新的CI/PWA/原64条矩阵仍未运行。
后续新增 `execution/ux-audit-reading-interaction-zip-2026-11-09.md`：
先报告CI接线与组合覆盖缺口，再补强制浏览器步骤/证据和完整交叉矩阵。
同步测试/状态/合同的最新授权：完整CI至通过并部署，逐次50分钟首次回查，
不创建安排、不重放原用户资料；尚未宣称本候选发布成功。

## 有界 ZIP / 阅读工具精确 CI 与部署回执 — 2026-11-09

新增 `execution/BOUNDED_ZIP_IMPORT_RELEASE_2026-11-09.md` 与
`evidence/release-2026-11-09/bounded-zip-deployment-summary.json`；
同步状态/导航、部署/环境/风险、ZIP/阅读工具合同、API/测试及两级记录索引。
记录d61b9c6、CI42522644855、五份制品、五例真实内存、0059→0060、
新停写备份与独立复核；未放宽门禁，真实用户ZIP/生产UI仍未验收。
八份既有修改文档仅加入可逆的最新说明，旧字节完整保留；文档提交只
暂存本轮增量，不夹带原清理/审查记录、tsbuildinfo或其他用户修改。
历史候选和部署记录保持原检查点，后续“当前”解释以最新状态摘要为准。


## 有界 ZIP 导入候选 — 2026-11-08

新增 `execution/BOUNDED_ZIP_IMPORT_2026-11-08.md`，更新ZIP合同、API、
测试、部署环境与状态/导航。内部草稿v2与portable格式无关，候选0060与
现役0059分开；动态内存、等待暂停、兼容与待运行门禁均可追溯。
保留用户既有修改、阅读工具提交和清理回执；实施检查点未提交/CI/部署。
用户随后授权将阅读工具`2bb6ef0`与本次改动一并提交CI；本次不部署或重放用户ZIP。

## 阅读工具源码候选 — 2026-11-08

新增 `system/READING_TOOLS_CONTRACT.md`（候选行为与兼容边界）、
`execution/READING_TOOLS_2026-11-08.md`（实现、复查、静态证据与待验收）。
同步 Project State、导航、系统索引、路由/功能清单、图片合同、API 与测试入口。
明确区分未发布源码、此前绿色 CI 和现役 `897ba78`；未覆盖独立清理回执、
用户证据或既有修改。无 migration/Dexie/包版本变更，视觉与完整 CI 待验收。
修正收尾后用户仅授权一次本地提交；不包含独立清理文档、旧审查资料或增量缓存。
未推送或派发 CI，后续 CI 须等待新的明确指令。

同日完成度审查及用户授权修正：
`execution/ux-audit-reading-tools-completion-2026-11-08.md` 与同名 evidence
保留修正前七项问题和源码摘录，不改写成修正后通过证明；
`execution/READING_TOOLS_AUDIT_FIXES_2026-11-08.md` 记录对应修改、测试增补、
静态检查与未执行边界；`evidence/reading-tools-audit-fixes-2026-11-08/`
保留静态日志及候选源码哈希，不冒充运行/视觉验收。
同步上述候选合同、API、测试、状态、导航与执行/证据索引；
不改旧生产回执、独立存储清理记录或用户资料。

## King 独立授权清理及现役边界 — 2026-11-08

新增 `execution/KING_STORAGE_CLEANUP_2026-11-08.md` 与脱敏
`evidence/storage-cleanup-2026-11-08/summary.json`；同步 Project State、
导航、部署/运行/风险及两级证据索引。仅保留最新重验备份、`897ba78` 四个
role tag 和镜像包；旧回退指针归档。记录 92%→66%、约 9.78 GiB 实测净增，
11 个容器/运行配置/卷不变、日志和用户资料未删除。原发布记录不改写；
挂载顺序及 shell CR 传输两项验证更正如实保留，不重复删除或扩大范围。
没有应用/测试源码、分支、提交、CI、部署或自动保留策略变更。

## 图片自然排版精确 CI 与部署回执 — 2026-11-07

`897ba78` / `42371615326` 六项与五份官方制品独立核验后，用户单独授权
部署；新增 execution 发布回执和脱敏 machine JSON，同步状态、导航、
部署/运行/风险、图片合同与测试入口。当前/直接回退为 `897ba78`/`9cf235f`；
0059 不变，停写五组件备份与独立复核通过。记录原 64+12+4/cold、
35 reading、466+1 Settings 和 6078 API 验收，不抹去旧失败或跳过边界。
保留三份备份、三代十二个 role tag 和全部用户残留；92% 磁盘快照明确
要求下一次重新容量准入，不默认授权清理。文档提交不是新应用版本，
没有运行本地应用测试、启动安排或认证生产 UI。

## 图片尺寸可信与自然排版 — 2026-11-07 实施/候选历史

沿用当前 Next.js/FastAPI/PostgreSQL monorepo 文档结构，有界更新：
`IMAGE_READING_STABILITY_CONTRACT.md` 取代过时固定 4:3/冻结未知框/640×1600
建议，保持真实锚点及 64 条证据标准；同步复制、附件、离线、API 和测试合同。
状态、两级索引及本台账区分新源码候选与已部署 `9cf235f`；
新增 execution 映射与精确 CI 回执入口。未改写旧发布/失败历史、
AGENTS、用户审查或 evidence；新 CI、视觉和真实设备验收不由源码推断。
同日审查修正同步该合同、测试入口和状态：原 64 轨迹不变，另加 12 条
收起轨迹及冷 Viewer 面板记录，最低 35 用例；新增八项审查历史报告及
实施记录中的修正映射。首轮 Web Node 2094/2095 的旧下载文案断言失败
如实保留，未将未执行的浏览器门禁或修正源码宣称为通过。
第二轮 `42341779367` 经用户明确提前诊断授权，已结束无需取消；
原 Node/控件检查通过，消息删除门禁 117/118。执行记录保留合成 trace
对照：导航中基准与点击隐式滚动不匹配；只修正测量前提并加逐帧记录，
不放宽 48px 断言，不修改产品定位或冒充后八个门禁通过。
第三轮 `42346260030` 的删除门禁已 118/118，Markdown/Viewer 为 29/31：
375px 中英文旧断言误把手机缩略条视为默认展开。依据失败 trace 和现行
合同补齐默认折叠、显式展开/收起、当前项/点击切换及桌面默认展开验证；
不恢复旧产品行为、不跳过失败用例。用户报告失败后立即诊断，沿用明确
取消授权终止余下 job；官方制品身份和五个未验证门禁保留在执行记录。
第四轮 `42350035119` 已超过 50 分钟后首次回查：Markdown/Viewer 31/31，
reading 17/35。执行记录区分 12 项在线重试、4 项收起瞬时偏移、1 项虚拟
卸载前提及 1 项创建消息数量错误。现行合同补充显式立即重试和 DOM 提交时
调用同一个阅读几何 owner；测试文档记录真实滚轮卸载、原图像素/Blob
兼容、逐帧与只读诊断证据，原 64+12 门禁和阈值不变，尚未完成新 CI。
第五轮 `42356464930` 因用户报告失败提前诊断并取消余下任务：
reading 29/35，原 64 条轨迹完整；收起保位峰值 ≤0.5px。剩余虚拟收起
目标失挂由同一导航 owner 先取得已有真实行 lease 修正；浮点严格相等和
滚轮回调晚于默认滚动的测量前提分别修正，并新增四条普通被动事件回跳
证据，不替代原 64+12。精确制品、取消与待验证边界见执行记录。
第六轮 `42362703270` 的 reading 已 **35/35**，64+12+4 轨迹与冷 Viewer
记录完整通过；整体仍因 Default PWA 的旧图库 CSS 残留断言失败。只移除
减弱动画媒体查询中的无引用选择器，保留现有规则、失败断言及全部门禁。
执行记录保留 11 项通过、1 项失败、2 项未验证及取消回执；不将专项通过
写成完整验收，也不以本地静态检查替代新精确源码 CI。
第七轮 `42366683889` 的 Web 已 **14/14**、API/读取性能通过；Settings
为 **462/463**，独立归档恢复和镜像交付未执行。失败行对应迟到语言偏好
改变个人 Skill 查询身份；现行 Context 合同补充面板会话兼容语言提示
固定、文案继续本地化，测试入口记录三条受控读取时序浏览器回归和四条
组件适配器回归。原测试/超时不放宽，新源码仍待完整 CI；详情见执行记录。

## 发布后单独授权的备份／镜像清理 — 2026-11-06

沿用 Next.js/FastAPI/PostgreSQL monorepo 文档结构，仅同步运维事实：
保留最新两份重新完整校验的备份和 `9cf235f`／`67e6336` 八个 role tag，
删除两份更旧备份、八个无容器引用旧标签；无应用/测试源码或部署变更。
状态、导航、部署/运行/风险入口同步 85% 磁盘快照；现有发布回执追加后续
独立授权与清理结果，原部署机器回执保留不变，新增脱敏 cleanup JSON。
未删除用户资料/卷/归档/原证据，没有创建安排；清理前后服务身份/配置/健康
及保留备份复核见回执。本节不授权未来自动清理或替换精确 CI 身份。

## 图片/阅读稳定性精确 CI 与部署回执 — 2026-11-06

按现有 monorepo 文档结构做有界更新：精确 `9cf235f` / CI `42217357688`
六项、五份制品、Web 14/14、reading 23/23 和 64 条轨迹完整通过。
后续用户单独授权部署，22:07:48 +08:00 验收、22:10:03 独立复核；
0059 不变，新停写五组件备份验证并重查。生产／直接回退
`9cf235f`／`67e6336`，无清理、原 ZIP 重传或新安排，磁盘 91% 如实保留。
更新状态、导航、部署/测试、运行/风险及本轮行为合同；新增
`execution/IMAGE_READING_STABILITY_RELEASE_2026-11-06.md` 和脱敏机器回执。
实施记录只前置最终处置，不抹去失败与当时未验收边界。
未改应用/测试源码、AGENTS、原 build-info、用户审查/evidence；文档回执
提交不替代部署源码 SHA，不触发新 CI 或暗示生产认证 UI 已验收。

## 图片/阅读稳定性及七项追加审查 — 2026-11-06 候选与修复历史

新增 `system/IMAGE_READING_STABILITY_CONTRACT.md`，集中维护固定图格、
保存/离线尺寸和单容器补偿边界；新增同日期 execution 映射，明确未完成精确
CI、不得部署。同步状态/索引/测试、附件/复制/整合合同，旧发布回执保留。
没有改写两份用户审查/evidence、AGENTS、原 build-info 或生产状态。
首轮 `42158389972` 的 Web Node 回归 2033/2040，七项失败均为 Share
存储适配器缺少根元素 dataset；实施记录追加精确失败与修复边界，
补齐适配器并增补两项补偿/持久化隔离回归，不改产品守卫或门禁。
第二轮 `42161647311` 的 Node 2042/2042，新增阅读门禁 5/23，通过不完整；
追加精确日志/制品哈希及测试前提、Viewer 坐标/锁定/焦点根因边界。
合同与测试入口同步 Viewer 来源容器所有权和强制 64 份逐帧轨迹，
不以旧成功、延时或放宽阈值代替下一轮完整验收；生产快照不变。
第四轮 `42182491173`：Node 2058/2058，既有 focused Reader 门禁 43/45；
执行记录追加布局锁泄漏、相邻补偿/Range 交接修复、15 项回归及逐帧证据边界。
用户要求不创建安排，旧回查已暂停；源码仍待新精确 CI，不部署。
第三轮 `42174449666` 的 Node 2052/2054：独立 Share 导航回调适配器也缺少
根元素 dataset。实施回执明确是上轮测试依赖盘点遗漏、14 个浏览器门禁
尚未执行；补齐适配器并增加四项 Viewer/真实输入与导航/恢复交叉回归。
产品 guard 和当前行为合同不变，仍必须重新完成精确源码 CI。
第五轮 `42190675082`：Node 2073/2073、focused 45/45，但阅读 21/23。
合同/执行回执追加 Compare ±1px 显式精度和 pin 释放交接，以及 Viewer
未遮挡真实点击前提、输入/锁定帧证据；保留原峰值/最终阈值和 64 条轨迹。
新增九项真实源码回归尚待下一轮精确 CI，未部署、未创建/恢复安排。
第六轮 `42200992332`：Node 2082/2082，但 focused Reader 44/45。
新增连续证据定位自然流第 31 行的估算/真实高度差与滚动期 deferred ref
测量空档；合同及回执说明共享单行测量 adapter、七项实际 TanStack 回归和
逐行证据，不修改补偿时间/阈值/overscan，不将局部通过当成完整验收。
第七轮 `42210680532`：用户报告后提前诊断，Node 2087/2089，两个新适配器
误对私有惰性测量数组 slice 而得到空洞。回执区分测试错误与产品验证边界；
改用与产品相同的公开 getVirtualItems 并补三个完整窗口回归，不过滤缺失行、
不修改产品守卫；14 个浏览器门禁仍待下一轮执行。

## 恢复一致性 CI 与部署回执 — 2026-11-06

以 Next.js/FastAPI/PostgreSQL monorepo 的现有文档结构做有界状态同步，
不重构目录或改写历史过程。更新 `PROJECT_STATE.md`、导航、部署/测试入口、
运行环境、功能/认证/PWA/归档/整合合同和风险页：精确 `67e6336` 完整
CI `42043078359` 通过并经后续单独授权部署，0059/52 项回填及独立复核通过。
新增 `execution/RECOVERY_CONSISTENCY_RELEASE_2026-11-06.md` 与脱敏 JSON，
实施记录仅追加最终处置，保留失败和当时授权边界。
未改 AGENTS、应用/测试源码、原审查/evidence 或 build-info，未清理资料。
文档回执提交不替换实际发布源码/CI 身份；认证生产 UI、真实 ZIP/离线
更新和生产备份恢复仍为未验收，不以健康检查消除这些边界。

## 恢复一致性实施 — 2026-11-05

更新 `PROJECT_STATE.md`、`index.md` 和 `system/FEATURE_INVENTORY.md`，分清
生产 `be58b12`、已通过精确 CI 的源码 `46cb518`、当前未提交批次；
更正旧集合不可归档、全部版本不可变、删除立即物理执行与搜索类型不全的描述。
沿用 `COMPREHENSIVE_OPTIMIZATION_CONTRACT.md` 集中维护本批行为，API/归档/
测试说明只保留必要接口与导航，不再新建平行架构合同。
新增 `execution/RECOVERY_CONSISTENCY_2026-11-05.md` 记录审查项映射、
合成测量、验证失败修正与未完成浏览器门禁。原审查/evidence 和用户资料不改写。
后续记录精确 CI `41965280758` 的 Context 36/36 与 mutation 115/117：
侧栏打开的单次存在判断和不一致分页夹具已静态修正，补充两种分页合同、
偏移/终页及 Reader DOM 保留断言；当前交接 JSON 负责新 SHA/run/50 分钟门限。
同步状态入口和候选合同，不将早期本地测试或旧成功当作本次完整验收。
再后续 `41970074135` 的 focused Web 44/45 失败由实际 trace 定位为重复批注
定位尚在 aligning 时采样点击坐标；实施回执记录稳定锚点/几何与无重复请求
断言，不改产品逻辑、超时或门禁。mutation 修复在该 run 尚未执行，不冒称通过。
`41976927392` 随后通过 focused Web 和侧栏修复，mutation 117/118 暴露
分页重排在静止鼠标下触发 mouseenter、抢走键盘结果的问题；当前合同补充
真实移动才切换结果的边界，实施回执记录受控分页/真实指针与组件回归。
`41988369535` 的两个分页回归通过，但 mutation 117/118 在取消放弃草稿后
把助手输入追加到用户字段；合同与实施回执补充延迟模态焦点恢复不得抢占
新的字段/页面焦点，保留无主焦点恢复和顶层模态边界。新增受控计时器回归，
浏览器保留原内容断言并检查焦点，失败时留 trace；不以局部通过替代完整 CI。
`41998961573` 随后通过全部 13 个 Web 门禁（mutation 118/118）及 API/settings，
但容量 plain 10k 第二次冷读长任务 197 ms / 累计 314 ms 超预算。
实施回执记录非任务块被变化任务回调反复失效的代码路径、五项回归及性能
归因限制；性能合同要求原始测量 JSON 落入上传目录，不再仅依赖内存附件。
原预算/重复数/输入保持不变，修复后精确源码性能与完整 CI 仍待验证。
`42008141724` 容量 9/9 与 API/Web 通过，plain 10k 的 Markdown 调用变为
每次 69、warm 增量 0；实施回执保留测量环境/归因边界。settings 462/463
暴露草稿“已保存”状态早于父层关闭守卫更新；合同记录同提交发布、五项
受控生命周期回归和真实本机草稿/返回断言，完整 CI 仍需新源码验收。
`42018704204` 的 API/settings/性能通过，Web Context 35/36 失败留下的是
文件名默认值而非填写的 Skill 名称；实施回执明确旧用例无 trace 的归因边界。
当前上传以显式命令传递完整草稿，增加八项受控 mutation 回归、实际输入/
201 响应/列表一致性断言及失败 trace，未改变重试/跳过/门禁；完整 CI 待验收。
用户提前报告 `42029217379` Web 失败后，按例外读取精确日志：Node 门禁
2009/2017，八项新增 Skill 回归都因测试 JSX 遍历器在 undefined 叶子
重新进入根节点而溢出。回执区分测试适配器错误和未执行的浏览器验收；
修正遍历终止并增加两项适配器回归，下次派发仍重新计算 50 分钟门限。
`42033978054` Node 2019/2019、Context 36/36、focused 45/45 及
API/settings/性能通过，mutation 117/118 在历史返回后未等待结果就按方向键。
回执区分输入恢复与结果就绪，保留旧日志无法证明精确瞬间的限制；补充结果
身份/数量/焦点前置断言、三项实际 SearchBox 回归和失败 trace，不改产品行为。

## 综合优化候选 — 2026-11-05

新增 `system/COMPREHENSIVE_OPTIMIZATION_CONTRACT.md` 作为认证/本机许可、
删除/附件安全、搜索、导入恢复、归档扩展、正文草稿及依赖/恢复演练的当前合同；
新增 `execution/COMPREHENSIVE_OPTIMIZATION_2026-11-05.md` 记录实施、审查、
实测与 CI。同步状态入口、认证/PWA/归档合同、API、开发/测试/部署说明。
单一候选 migration 0059，生产仍是 0058；不改写上一轮发布和原资料验收边界。
首次候选 CI 的宿主 PostgreSQL 包依赖及退出清理恢复优先级已定位并修正；
恢复演练复用固定数据库容器内同主版本客户端，测试说明和合同同步，
失败、定向回归与再次提交边界保留在上述实施记录，不以局部通过代替完整 CI。

## 现役入口与知识收尾 — 2026-11-04

根 `PROJECT_STATE.md` 与 `docs/index.md` 改为紧凑现役快照/任务路由；
原文及旧链接保留在 `archive/PROJECT_STATE-history-2026-11-04.md`、
`archive/documentation-index-history-2026-11-04.md`，附原始 SHA-256。
新增 `execution/KNOWLEDGE_CLOSEOUT_2026-11-04.md` 记录代码/运行态/文档/规则/
记忆/工作区六面结果、未验收边界、只读清理预览，以及汇报后用户确认的
本地旧分支/可再生缓存清理和保全复核；发布制品、测试证据及未提交修改保留。
同步 README、product、architecture、testing、deployment、system 入口及身份、
功能、前后端、流程、Next 版本、风险与维护合同；旧 TASKS/results/优化账本明确历史用途。
根 AGENTS 与 Next 生成规则不改；数据/fixture/产品 Skill 不归档或清理。
本台账其余带日期条目是维护历史，不定义当前发布或自动执行授权。

## 小内存 ZIP 导入恢复 — 2026-11-04（已部署与清理）

新增 `execution/SMALL_ZIP_MEMORY_RELEASE_2026-11-04.md` 与
`evidence/release-2026-11-04/small-zip-deployment-summary.json`，记录精确 CI
`41737744696`、制品 OCI 哈希链、生产当前／回退版本、无 migration、备份复验与
经授权的旧备份／镜像清理。同步 PROJECT_STATE、index、deployment 入口、
system 部署事实和 execution 索引。原用户 ZIP 尚未由用户重新提交验收；部署后
聚合数据变化明确记录，没有声称数据计数完全不变。

## 小内存 ZIP 导入恢复 — 2026-11-04

新增 `execution/SMALL_ZIP_MEMORY_2026-11-04.md`，同步 PROJECT_STATE、
index/execution 入口、Adaptive ZIP 合同、API reference、环境配置和 testing。
记录默认启用、可关闭的有界轻量策略及结构化 failure 合同；不新增 migration。
原记录现由后续发布回执补齐精确 CI／限内存运行／部署结果；实际 ZIP 导入仍待用户侧重试。

## Reader、富 Markdown 与 Adaptive ZIP 发布 — 2026-11-04

新增 `execution/READER_ZIP_RELEASE_2026-11-04.md` 与
`evidence/release-2026-11-04/{ci-recheck,deployment-summary}.json`。
`PROJECT_STATE.md`、`index.md`、`testing.md`、`deployment.md`、
`system/DEPLOYMENT_AND_ENVIRONMENT.md` 和 execution 入口最初记录了
`3b839dc`／直接回退 `4b4f34f`、完整 CI `41633888061` 六项通过、
部署验收及备份复验。随后已成为 `be58b12` 的回退点；历史回执不改写。0058 未变；
用户侧完整离线下载／更新、认证 UI 和独立恢复演练
仍保持未验收。11 月 3 日先前 CI 失败及自动安全恢复历史不改写，见发布记录。

## Reader/ZIP 完成度再审 — 2026-11-03（发布前源码审查快照）

新增 `execution/ux-audit-reader-zip-completion-2026-11-03.md`，记录九类缺口、
先审后修的证据、计划完成度矩阵、实际源码修正、扩大回归的失败与最终回执。
同步 PROJECT_STATE、index/execution 入口、testing、两份 Reader 计划、
Adaptive ZIP/富 Markdown/PWA/Backend 合同与 API reference。渲染策略为 v13；
新增明确替换后响应未确认语义，但没有 migration、离线包或 Dexie 变更。
原实施记录和旧全量 API 失败结果保留为历史，不能替代当前候选验收。

## Reader、富 Markdown 与 Adaptive ZIP — 2026-11-03（部署前源码记录）

新增 `execution/READER_ZIP_IMPLEMENTATION_2026-11-03.md` 和
`system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md`；同步 `PROJECT_STATE.md`、
`docs/index.md`、execution 入口、API reference、Backend/API、Reader 两份设计、
富 Markdown 合同及 testing 状态。旧 11 月 2 日“部分实施”文字保留为历史审查快照，
不再作为当前源代码结论。契约记录专用/通用 ZIP、成员分页/分类、阻塞错误、
附件真实存储与 occurrence、排除引用惰性化、安全/兼容和无 migration 边界。
本段记录实施时的源码候选状态；后续精确 CI 与生产验收见本台账顶部
2026-11-04 发布记录。性能数值与浏览器视觉门禁不以源码/单测通过代替。

## Reader 收藏、键盘、几何与富内容接续 — 2026-11-02（部分实施，待用户验证）

新增 `execution/ux-audit-plan-completion-2026-11-02.md`：逐项完成度、源码证据、
修补记录与未完成的覆盖恢复/变化前锚点、分片 HTML、性能测量。
同步 PROJECT_STATE、两份设计、index/execution 入口和富内容系统合同，
撤回“计划范围源码全部实施”的表述。源码修补覆盖收藏恢复、集合分页、
精确折叠定位、键盘异步退役、HTML AST 类型、callout 源位置（策略 v11）、
表格惰性媒体和离线空范围确认；新增回归规格未执行，未提交或部署。

`execution/READER_FAVORITES_DESIGN_2026-11-02.md` 保留离线恢复、收藏、帮助、
侧栏/收件箱、阅读几何和系统性能的联合计划；离线失败分类与收藏入口已经进入候选源码，
但 Web 测试、CI、线上核验和部署由用户执行。`execution/READER_RICH_CONTENT_DESIGN_2026-11-02.md`
定义当前正文渲染范围：GFM/公式/Mermaid/脚注/任务列表沿用，新增有界安全 HTML、
Obsidian callout 折叠、`==高亮==`、原生 details 和同源受控音视频；不允许脚本、
事件属性、外部媒体、iframe 或猜测相对附件身份。实现文件为
`apps/web/features/rich-markdown/remark-safe-html.ts`、
`remark-reader-highlight.ts`、`rich-markdown-config.ts`、
`remark-reader-callouts.ts`、`features/conversations/markdown-renderer.tsx`、
`assistant-message-renderer.tsx`、`reader-keyboard-navigation.ts` 和
`lib/offline-download-plan.ts`。源码回归规格分别位于
`scripts/ux/reader-keyboard-navigation.test.mjs`、
`scripts/ux/offline-download-plan.test.mjs` 与
`scripts/ux/offline-download-retry-review.test.mjs`；均待用户执行验证。
当前状态不能被历史 CI/生产回执替代。

## 全量离线包容量诊断与修复 — 2026-11-01

`PROJECT_STATE.md`、`index.md` 和 execution 入口将完整离线导入从未验收边界
更新为已确认的客户端容量阻塞及源码修复待验收状态。新增
`execution/OFFLINE_LARGE_PACKAGE_DIAGNOSIS_2026-11-01.md` 与
`evidence/offline-large-package-2026-11-01/summary.json`，只保存脱敏字节、
计数、状态和来源；明确 ZIP 校验、合成浏览器测试与真实端到端证明不同。
同目录 `remediation-verification.json` 记录后续只读容量统计、
28/28 本机 PWA 验证、226,500,459 字节合成导入及未发布边界。
当前修复状态及版本／存储兼容边界以执行记录与
`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` 为准，不改写发布历史回执。

## 发布准备与空间清理 — 2026-11-01

`PROJECT_STATE.md`、`index.md`、`deployment.md` 与
`system/DEPLOYMENT_AND_ENVIRONMENT.md` 说明 CI `41228079428` 全部六项通过且已
发布；生产为 `4b4f34f`／直接回退 `127eae5`、schema 0058。新增
`execution/DEPLOYMENT_PREPARATION_2026-11-01.md` 记录精确备份留存、旧镜像清理、
容量预检、旧审计器误分类后的首轮恢复、第二轮停写备份和正式发布回执。
`evidence/release-2026-11-01/` 保留脱敏运行／备份独立复核与 CI 复核。
旧 `f8a6a06`／`b4effda` 镜像已清理；两个旧恢复点和新停写备份均保留。
`testing.md` 与可靠性实施记录区分最终精确 CI 和历史失败；
`DATA_AND_STORAGE.md`／`USER_FLOWS.md` 将已验收的共享引用、集合与专注合同
标记为随 `4b4f34f` 发布，保留真实客户端／恢复演练未验收边界。

## Reader CI 修复接续 — 2026-11-01（历史失败检查点）

`PROJECT_STATE.md`／`index.md` 以本页上方的发布准备记录为当前状态。较早 run
`41223452383`：API/settings/capacity
通过，Web **1,900/1,901**，唯一失败是新 utility 夹具把用户模拟写入计为锚点写回。
执行记录保留第十二次容量回归及第十三次 Web 证据；当前固定 DOM 锚点／真实
scroll-intent 代次隔离不改 Share／精确导航。`testing.md` 明确门禁和待复验边界；
计数断言随后修正，新的完整精确 CI 和发布通过状态见 2026-11-01 发布记录。

## 阅读与离线可靠性 — 2026-10-31（实施中）

`execution/READING_RELIABILITY_IMPLEMENTATION_2026-10-31.md` 跟踪批准的分批
目标，区分源码、CI、生产文件恢复与发布证据。当前合同入口保持旧生产状态，
不把本轮尚未验收的实现记成已发布。`api-reference.md` 记录两个新增只读
集合摘要及旧接口兼容；执行记录明确 12 个文件的无覆盖恢复与前置备份限制。
`reading-performance.yml` 负责同一隔离 runner 的先基线、后候选测量，
`build-release-images.yml` 调用它；run `41196506431` 的候选容量比较通过，
历史基线仍作为诊断保留；合成目录查询数的既有 283/2,821 到 7/7 对照不代表生产
PostgreSQL 延迟或发布验收。
DATA_AND_STORAGE／deployment 另记录候选共享对象引用集合、
`orphan_classification_safe` 的非删除授权语义及不完整扫描撤回分类规则；
执行记录保留第一次失败与聚合改写前的实测基线，不把源码改动当成性能证据。
testing 负责新增隔离比较门禁、原性能预算、恢复／摘要／浏览器覆盖边界；
候选必须满足原预算；不可变基线全量运行且保留失败，但不阻断独立通过的候选。
基础设施／构建／缺少测量证据仍失败，具体见 `system/PERFORMANCE_CAPACITY_CONTRACT.md`。
完整 API 与候选容量通过不覆盖 Web／settings 失败；testing 和执行
记录明确 v1 trace 干扰、v2 相同双侧协议及不能跨协议宣称产品提速的边界。
USER_FLOWS 另记录索引窗口覆盖复用、目录只读一次重试和账户隔离，不改变离线写入语义。
run `41128941676` attempt 3 的 API／设置／性能门禁通过，Web 清理门禁
4/6 并失败，故镜像构建／制品检查跳过。提交 `978080e` 修复旧侧栏启动器，
`09f820c` 显式化 Sidebar DOM 保留用例偏好。后续 run `41183167236` 已通过
Web 清理 6/6，但设置 27 个移动端失败、默认 PWA 两个定位超时和双侧滚动
容量失败，不能以旧 9/9 覆盖。`0bd8de6` 修正 Tasks 入口／combobox 定位，
补恢复就绪和回退诊断；独立 run `41192399714` 已在现有 master 派发。
`execution/ux-audit-reading-reliability-ci-2026-10-31.md` 与相邻
`evidence/reading-reliability-ci-2026-10-31/` 保留合成截图上的关键词挤压、
空桌面目录遮挡手机专注抽屉、小范围修复和待验证边界；
testing 新增真实目录行命中和手机关闭／焦点回归，不把截图存在当作最终视觉验收。
其余 PWA/auth 门禁、完整离线包下载及发布仍未验收。attempt 1 曾因
GitHub 账单／额度未启动性能 job；attempt 3 后来成功，不再将前者误写为当前状态。

## 累计 24 项补齐发布 — 2026-10-30

`PROJECT_STATE.md`／`index.md`／execution 入口维护当前 `127eae5`／0058、
直接回退 `0d1efac`；执行记录拥有 CI `41041436271`、官方制品 `12974040048`、
旧镜像及镜像归档精确清理、新停写五组件备份、生产和独立复核回执。
`system/DATA_AND_STORAGE.md` 负责 0057/0058、标签／基线／冻结生命周期，
`api-reference.md` 负责已发布接口，USER_FLOWS／PWA 合同负责交互与兼容性。
AUTHENTICATION_CONTRACT 记录已发布的单快照凭据检查；testing 保留确定性交错、
笔记反馈、本机检查和手机导航回归证据。部署文档明确 frozen 存在时旧镜像必须
拒绝回退并前向恢复；不把 live 写入默认值误写成 frozen 读取兼容。
旧 19／5、未部署及失败轮次仅作为历史检查点，不覆盖本次验收结果。

## 当前文档职责 — 2026-10-30

| 文档 | 当前职责 |
| --- | --- |
| `execution/WEB_FEATURE_OPPORTUNITIES_IMPLEMENTATION_2026-10-30.md` | 24 项有界功能发布、离线租约保护、CI `41041436271`、制品、新备份、清理边界、部署和独立复核。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md`、`deployment.md`、`system/DEPLOYMENT_AND_ENVIRONMENT.md` | 当前生产为 `4b4f34f`／直接回退 `127eae5`，schema `0058`；2026-11-01 后 `f8a6a06`／`b4effda` 已清理，并明确跨越 frozen 引入版本的回退限制。 |
| `testing.md` | 最终 CI 五项门禁、测试计数、此前失败修复及未声称的真实设备／认证 UI／负载边界。 |
| `system/DATA_AND_STORAGE.md`、`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` | 已发布至 0058 的基线／冻结生命周期、账户标签、离线短租约及 v1/v2/v3、Dexie v2 兼容合同。 |

## 历史两轮 Web 功能候选实施 — 2026-10-30

当时 19 项有界功能随 `0d1efac` 发布，WEB-05/08/11/21/22 尚需合同，
未计入该历史版本交付；后续补齐状态以上方当前回执为准。

## Web 功能候选第二轮 — 2026-10-30（仅审查）

| 文档 | 当前职责 |
| --- | --- |
| `execution/web-feature-opportunities-round2-2026-10-30.md` | 新增 WEB-15 至 WEB-24 共 10 项候选，区分源码现状与需求假设，包含最小范围、兼容边界和待验证条件；两轮累计 24 项，不是已批准实施清单。 |
| `execution/web-feature-opportunities-2026-10-29.md` | 保留第一轮 14 项的历史审查快照，追加第二轮链接，不改写原有数量或验证边界。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 增量候选入口；仅文档更新，未实施、未运行验收、未重查生产，不覆盖此前源码及发布状态。 |

## 恢复复审与 Web 功能候选 — 2026-10-29（仅审查）

| 文档 | 当前职责 |
| --- | --- |
| `execution/ux-audit-next-batch-followup-2026-10-29.md` | 上一批源码的 10 项恢复／表单／排序复审，区分五项新增交互与五项继承问题；含优先级、证据和待验收条件，不是修复回执。 |
| `execution/web-feature-opportunities-2026-10-29.md` | 14 项 Web 用户功能候选；区分现有能力、需求假设、最小范围、扩范围成本与验证顺序，不是已批准产品合同。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 仅审查交付入口；保持上一批源码未验收及生产／迁移边界，不宣称新增实现或测试通过。 |

## 下一批优化 — 2026-10-29（源码完成，未验收／未提交）

| 文档 | 当前职责 |
| --- | --- |
| `execution/ux-audit-next-batch-2026-10-29.md` | 保留原始 15 项实施前证据快照，不再代表当前未实施状态。 |
| `execution/UX_NEXT_BATCH_IMPLEMENTATION_2026-10-29.md` | 逐项源码实施、回归文件及验证／schema／回退边界；源码 0054 未运行。 |
| `system/BACKEND_AND_API.md`、`api-reference.md` | split workspace 的新幂等路径、复合键回执和旧接口兼容边界。 |
| `system/USER_FLOWS.md`、`system/DATA_AND_STORAGE.md`、`deployment.md`、`system/DEPLOYMENT_AND_ENVIRONMENT.md` | 当前 UX 与数据回执合同；明确生产 0053 不变、0054 待授权，区分应用回退和会丢回执的 downgrade。 |
| `testing.md` | 逐项已编写未运行的 Node、API/PostgreSQL 与 Playwright 回归及待验收门禁。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 实施进度及回归未运行事实；不代表 CI／发布／生产验收。 |

## 搜索与阅读恢复发布 — 2026-10-28

| 文档 | 当前职责 |
| --- | --- |
| `execution/SEARCH_RECOVERY_RELEASE_2026-10-28.md` | 本次合并批次范围、无本地执行边界、历史 50 分钟检查点及最新取消失败诊断等待指令、三个旧版镜像清理及制品／备份／部署事实；不把未运行用例算作通过。 |
| `PROJECT_STATE.md`、`deployment.md`、`index.md`、`execution/README.md`、`system/DEPLOYMENT_AND_ENVIRONMENT.md` | 当前发布入口；2026-10-29 已部署 `f8a6a06`／直接回退 `b4effda`、0053、停写备份及独立复核，历史检查点保留且不覆盖当前状态。 |
| `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`、`system/BACKEND_AND_API.md` | 作用域检索、边界可见锚点及精确范围合同；PWA 合同补等价目标不再次路由与明确非正文 UI 排除，不改变格式／身份／回退约束。 |
| `testing.md#searchrecovery-release-ci-correction--2026-10-28` | 逐轮 CI 证据；`f8a6a06`／`40738934749` 第一次尝试五项全通过，Web／API／设置及真实阻塞夹具、独立制品／停写备份／部署复核结果；无本地应用验证，不宣称生产认证 UI 或恢复演练。 |
| `system/DISASTER_RECOVERY_RUNBOOK.md` | 校准五组件备份实际八文件合同；完整恢复审计的聚合快照独立保存，不把部署行数比较或备份校验当作恢复演练。 |
| `system/KNOWN_ISSUES_AND_UNCERTAINTIES.md` | 当前验收边界链接本轮精确回执；保留旧噪声锚点但标明历史检查点，持续披露非完整语法／Office 保真、草稿持久性、认证界面／持续负载及异地恢复限制。 |

## 完整性复审实施 — 2026-10-28（源码完成，未验收）

| 文档 | 当前职责 |
| --- | --- |
| `execution/UX_AUDIT_COMPLETENESS_IMPLEMENTATION_2026-10-28.md` | 记录 9 项完整性复审修复的源码范围、兼容边界和未运行验收门禁；不是 CI 或发布回执。 |
| `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` | 当前同运行期草稿删除意图、完整分页／500 条排序边界、置顶优先级和 TOC 追加位置合同；不宣称失败删除在强制刷新后持久化。 |
| `system/ATTACHMENT_RENDERER_CONTRACT.md` | XLSX 坐标、Office 关系声明与缺失 manifest 降级、空 shared strings 和分类 ZIP 错误合同；ODS 不新增保真承诺。 |
| `system/BACKEND_AND_API.md` | 附件改名、搜索派生与离线 revision 的同事务边界，含未引用附件及失败回滚。 |
| `testing.md#completeness-follow-up-optimization--2026-10-28-source-only` | 9 项修复的已编写未运行回归、替身证据边界和待授权真实验收门禁。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 链接当前实施状态，并保留历史审查的证据边界。 |

## 完整性复审与下一轮 — 2026-10-28（历史审查）

| 文档 | 当前职责 |
| --- | --- |
| `execution/ux-audit-completeness-review-2026-10-28.md` | 9 项源码完整性发现、2 项新增／7 项继承边界、保留／增强／暂缓处置和下一轮有界批次；实施前证据快照。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 简短链接本次历史复审及其源码实施跟进，不改变未验收或生产／回退记录。 |

## 扩展优化实施 — 2026-10-28（源码完成，未验收）

| 文档 | 当前职责 |
| --- | --- |
| `execution/UX_AUDIT_OPTIMIZATION_2026-10-28.md` | 记录同日 12 个方向的源码实施、未实施的性能测量项、兼容边界和未验收状态；不是 CI 或生产回执。 |
| `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` | 本机副本、选择下载、空间估算及清理保护；搜索分页、草稿恢复、TOC/引用/上传状态和复杂预览的行为合同。 |
| `system/BACKEND_AND_API.md`、`api-reference.md` | 当前搜索响应的分页与 `matches_truncated` 字段，以及字面范围语义。 |
| `system/FEATURE_INVENTORY.md`、`system/PAGE_AND_ROUTE_MAP.md`、`system/ATTACHMENT_RENDERER_CONTRACT.md` | 账号、附件有界预览和下载降级的当前能力边界，避免把历史状态当现状。 |
| `testing.md#reader-completeness-and-recovery--2026-10-28-source-only` | 本批专项回归源码、测试替身边界和待授权的真实运行门禁；不把已编写写成已通过。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 本批完成范围、性能条件项和未验收入口；生产/回退仍以已接受的历史发布证据为准。 |

## 扩展优化方向 — 2026-10-28（仅审查）

| 文档 | 当前职责 |
| --- | --- |
| `execution/ux-audit-optimization-directions-2026-10-28.md` | 当前未提交工作树的扩展方向审查：12 个有界候选、源码与推断分级、验收条件、建议批次及不改动项；不是实现合同或生产验收。 |
| `index.md`、`execution/README.md` | 简短链接本次仅审查结果，不改变当前生产、三批搜索未验收状态或已精简的优化计划。 |

## 检索结果生命周期与重复定位 — 2026-10-27（源码完成，未验收）

| 文档 | 当前职责 |
| --- | --- |
| `execution/ux-audit-search-lifecycle-2026-10-27.md` | 保留实施前重复导航、索引新鲜度／去重及条件分页提示的源码审查；同日跟进链接实施记录，不改写原证据。 |
| `execution/SEARCH_LIFECYCLE_2026-10-27.md` | 记录三个发现的有界实现、实体权威、重建／访问代际、兼容及 source-only 边界；当时暂缓的 SEARCH-CAP 由 2026-10-28 源码批次跟进。 |
| `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#search-lifecycle-and-replay--2026-10-27-source-only` | 当前源码的显式再次激活、面板可见性、只读投影和窄内容订阅合同；不宣称大库性能或全站缓存治理。 |
| `testing.md#search-lifecycle-and-replay--2026-10-27-source-only` | 纯投影、受控生命周期／实际 effect 和真实浏览器用例的不同覆盖边界；均已编写未执行。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 源码完成但未验收／未提交入口；三批搜索源码与既有生产／回退状态分离。 |

## 检索完整性与离线入口 — 2026-10-27（源码完成，未验收）

| 文档 | 当前职责 |
| --- | --- |
| `execution/ux-audit-search-recall-2026-10-27.md` | 实施前源码 quick review、五项发现及验收条件；同日跟进指向实施记录，不将原观察改写成运行回执。 |
| `execution/SEARCH_RECALL_OFFLINE_2026-10-27.md` | 授权后的有界实施、复合筛选标签选择、兼容边界、回归分层与未执行状态。 |
| `system/BACKEND_AND_API.md#搜索与编辑`、`architecture.md`、`api-reference.md#search-and-toc` | 当前对话按消息身份保留结果，全局／项目仍按 hash 折叠；不改端点、数据库分页或 schema。 |
| `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md#scoped-search-and-library-targets--2026-10-27-source-only` | 离线先筛选后限量、内容域和文件名域、共享 canonical 目标与迟到选择隔离；包版本／Dexie 不变。 |
| `testing.md#scoped-search-and-offline-entries--2026-10-27-source-only` | 真实 FlexSearch、受控 bridge／projection／导航、API 与 375/1440px 离线浏览器用例及各自证据边界；全部未执行。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 当前源码完成但未验收／未提交入口；类型遗漏已补，不宣称 typecheck 或 CI 通过，不改变生产版本。 |

## 搜索正确性与精确定位 — 2026-10-27（源码完成，未验收）

| 文档 | 当前职责 |
| --- | --- |
| `system/BACKEND_AND_API.md#搜索与编辑`、`architecture.md` | 当前源码的字面检索、canonical Unicode 范围、100 条构造上限和正文／批注／附件偏移域边界；不声称候选分页或总内存优化。 |
| `api-reference.md#search-and-toc` | `matches` 原文范围和可加附件身份／名称字段；不新增端点或 migration。 |
| `testing.md#search-correctness-and-exact-navigation--2026-10-27-source-only` | 新增 API／PostgreSQL／受控 UX／隔离浏览器用例及未执行边界；旧版本 CI 不覆盖本批。 |
| `execution/SEARCH_CORRECTNESS_2026-10-27.md` | 只读发现、实施范围、静态检查和用户禁止本地执行／CI／提交／部署的检查点。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 本批本地未提交状态与当前生产分离的简短入口。 |

保留已有 Share URL、`.cr`、离线包 v1/v2/v3 和 Dexie v2。没有运行本地门禁、
服务或浏览器，没有 CI dispatch、提交、部署或生产数据操作。

## 噪声审查修复 — 2026-10-27（发布准备）

| 文档 | 当前职责 |
| --- | --- |
| `system/CONTENT_CLEANUP_CONTRACT.md`、`api-reference.md` | 当前抽样、匹配、代码／数学／链接／HTML 回退保护及明确确认合同；不把有界识别写成完整 Markdown 解析。 |
| [日期执行记录](execution/ux-audit-noise-matching-2026-10-25.md#37-review-fixes-and-application-renderer-contract--2026-10-27)与[最终回执](execution/ux-audit-noise-matching-2026-10-25-evidence/review-fixes-completed-2026-10-27.json) | 第 37 节记录审查修复、共享实际应用渲染语料、旧扫描重验、已完成专项、环境跳过及临时盘中断历史；第 10–36 节、旧 JSON 与中断回执保持历史含义，包括已撤回的第 36 节快路径。 |
| `PROJECT_STATE.md`、`index.md` | 简短区分本批发布准备与已接受 `c7dc074`，只链接详细过程，不复制每轮组合数和计时。 |
| `execution/NOISE_REVIEW_RELEASE_2026-10-27.md`、`deployment.md`、`system/DEPLOYMENT_AND_ENVIRONMENT.md` | 本次提交部署授权、精确源码 CI／制品／备份／生产验收进度；未验证阶段不得登记为已部署。 |
| `system/KNOWN_ISSUES_AND_UNCERTAINTIES.md` | 当前局限与未验证项；保留旧稳定锚点但明确转向最新边界，不重复日期执行记录。 |
| `testing.md` | 共享渲染／后端语料的运行入口、实际源码位置检查和正常／旧扫描 apply 安全回归；不将 SSR 视为浏览器验收。 |

## 已知风险状态校准 — 2026-10-26

| 文档 | 当前职责 |
| --- | --- |
| `system/KNOWN_ISSUES_AND_UNCERTAINTIES.md` | 将 10-14 的本地验证限制明确标为历史检查点；当前生产验收限制绑定到 10-25 发布记录，避免把旧环境失败误作现存缺陷。 |

## ChatGPT 阅读兼容与噪声精准匹配 — 2026-10-25（已部署）

| 文档 | 当前职责 |
| --- | --- |
| `system/AI_RICH_MARKDOWN_CONTRACT.md` | v10 有界安全 HTML/本地媒体、原 AST 保真 callout/高亮/details、可见安全降级、嵌套代码保护、Mermaid 文字替代及挂载子树解析复用；共享只读呈现的当前真值。 |
| `system/BACKEND_AND_API.md` | exporter parser v6 的 `say` 类型边界、Markdown parser v5 配对合同和有界映射预览元数据。 |
| `execution/CHATGPT_READING_REMAINING_2026-10-25.md` | 本次有界续办的实施、真实本地三链、性能测量、门禁结果及仍需源样本的八项；不覆盖原审查。 |
| `execution/ux-audit-chatgpt-reading-2026-10-25.md` | 原 20 项优化候选、实施 2 项/暂缓 18 项的历史检查点、四项不计数的撤回调查与原验证边界。 |
| `execution/ux-audit-chatgpt-reading-2026-10-25-evidence/` | 仅合成输入的基线/结果、探针、Chrome 回执和截图；原回执不覆盖，续办使用独立文件，不保存真实对话或凭据。 |
| `testing.md` | 可执行的 Node、Chrome、API、源码合同和 Web 门禁及明确未验收范围。 |
| `system/CONTENT_CLEANUP_CONTRACT.md`、`api-reference.md` | 当前字面空白保真、试运行样本上限/分散及可加字段；不放宽受保护候选确认。 |
| `execution/ux-audit-noise-matching-2026-10-25.md` | 噪声审查、100 项本地专项及原浏览器跳过边界；后续发布独立记录。 |
| `execution/CHATGPT_NOISE_RELEASE_2026-10-25.md` | 本批精确源码、首轮失败与窄修、五项全绿 CI、独立制品、五组件备份和 23:08:17 +08:00 生产验收。 |
| `PROJECT_STATE.md`、`index.md`、`execution/README.md` | 简短当前入口；指向已接受 c7dc074/回退 3fbf79d，不重复维护完整审查。 |

本次收紧受支持 exporter 正文类型并为映射样本补充 `content_truncated`；
不改变 schema、`.cr`、离线包 v1/v2/v3、Dexie 或部署流程。
import parser 为 v6，Markdown parser 仍为 v5。旧文档中的计数/发布状态仅在各自检查点内有效，
不把四项不可达遗留代码调查计入新的 20 项候选，不恢复无限优化计划。
完整 CI `40199643009` 和生产验收不覆盖本地失败/跳过的历史回执；
`deployment.md` 与 `system/DEPLOYMENT_AND_ENVIRONMENT.md` 维护当前 0053、
无构建替换、配置/PostgreSQL 不变及同 schema 镜像回退边界。

## 本地优化审查与精简 — 2026-10-24

| 文档 | 当前职责 |
| --- | --- |
| `system/CONTINUOUS_OPTIMIZATION_BACKLOG.md` | 原审查为 15 项保留、1 项修正、4 项撤销；#135 已随 3fbf79d 部署；#120 在 2026-10-26 本地固定 Actions SHA（未提交/部署）；#133 仍为条件只读观察。 |
| `execution/SYSTEM_OPTIMIZATION_REVIEW_2026-10-24.md` | 原实施和 no-change 证据、撤销/兼容修正及 #135 续办验证与限制；不是活动待办或生产验收。 |
| `execution/SYSTEM_OPTIMIZATION_RELEASE_2026-10-24.md` | 本批 3fbf79d 的五项全绿 CI、50 分钟门槛、独立制品、备份及 22:02:16 +08:00 部署验收；保留首轮失败，不扩大优化范围。 |
| `PROJECT_STATE.md` | 当前生产、回退及本地范围的唯一入口；不再额外维护发布事实 JSON 或逐段文本绑定检查器。 |

保留的行为继续归现有专题所有：`system/ADAPTIVE_IMPORT_CONTRACT.md` 负责导入
事务与输入保护，`system/OBSERVABILITY_CONTRACT.md` 和 `api-reference.md` 负责
有限的公开错误及固定附件恢复提示，`system/BACKEND_AND_API.md` 负责相关 ID 查询
与存活结果，`system/AI_RICH_MARKDOWN_CONTRACT.md` 负责代码复制恢复。
`testing.md` 保留资源隔离及原验证边界，详细失败与回执只放带日期记录，避免重复账本。
本次没有 migration、离线/Dexie 格式变化。用户随后授权提交部署本批结果，
发布状态由上述发布记录维护，不把本地审查回执当作生产验收。
首轮 CI 的审计阻塞由 `system/RELEASE_SAFETY_BASELINE.md` 维护当前安全策略：
现有间接 Zod 升到修复版 4.6.6，移除上游已撤回公告对应的无效例外；
保留原 braces 防御补丁和完整门禁，不新增例外。

## Noise-rule / thinking-summary corrections — 2026-10-23 (deployed)

`system/CONTENT_CLEANUP_CONTRACT.md` owns source preservation, conservative shared
folding, preference-aware summary-rule defaults, uncertainty confirmation,
matching safety and literal edit/trial behavior. `api-reference.md` documents
effective rule status and additive trial/protection fields; `testing.md` owns
the executable gates and their environment limits. `PROJECT_STATE.md` and
`index.md` link that current source contract and accepted deployment.
The user subsequently authorized submission/deployment together with the pending
image slider. `execution/NOISE_SUMMARY_RELEASE_2026-10-23.md` owns the release
progress and exact-source/wait/artifact/backup boundaries; `deployment.md` links
that record. No migration, offline package/Dexie change or historical restoration.
The existing cleanup CI gate now explicitly runs the new summary browser suite.
Its first submitted CI failure and desktop translated-menu/TOC repair are in
the release record; `testing.md` and the image-size contract cover the added
geometry gate. Old transfer-archive cleanup was separately user-authorized;
it is not backup/image/data retention policy.

## Magnetic image-scale slider — 2026-10-23 (deployed)

`system/MESSAGE_MARKDOWN_COPY_CONTRACT.md#owner-selected-image-size` now owns the
continuous slider, velocity-sensitive 25/50/75/100% attraction, exact keyboard/
slow adjustment and one-save-per-release/cancel behavior. `PROJECT_STATE.md`
and `index.md` distinguish this accepted batch from production rollback `0f116fe`.
`testing.md` links the pure snap tests and actual-control browser fixture, whose
API/persistence and surrounding Reader/image are explicit adapters. No API,
schema, offline, dependency or deployment boundary change; the user prohibits
commit/push/CI/deploy for the original batch; the newer authorization above
supersedes that hold. Existing release receipts remain historical.

## Original-relative image scale — 2026-10-23

This is the **preceding 13:00 +08:00 release checkpoint**, not the current
image-scale interaction. Its owner control was a lower-right floating 1–100%
selector; the later [magnetic slider release](#magnetic-image-scale-slider--2026-10-23-deployed)
supersedes that control while preserving the same persistence, API and
public-link contract. `system/ADAPTIVE_IMPORT_CONTRACT.md` now also owns the bounded
workspace file-drop rule: ordinary content only reveals a dimmed/blurred overlay;
the central target or sidebar Import button may open Import, while source-editor
and Context continuation targets retain their local semantics. `PROJECT_STATE.md`,
`index.md` and `testing.md` retain this historical source `0f116fe` / five-green CI
`39897308692` from the preceding `cfaa6ed` release. The dated
`execution/IMAGE_SCALE_DROP_RELEASE_2026-10-23.md` and sanitized
`evidence/image-scale-drop-release-2026-10-23.json` record the 13:00:36 +08:00
acceptance, exact artifact, verified backup and direct rollback `cfaa6ed`.
The later 22:06 +08:00 acceptance is recorded in
`execution/NOISE_SUMMARY_RELEASE_2026-10-23.md` and the current release snapshot.
Deployment/current-state entries agree on unchanged 0053/config/PostgreSQL.
No migration, offline package or Dexie change.

`system/MESSAGE_MARKDOWN_COPY_CONTRACT.md#owner-selected-image-size` owns original
preservation, same-attachment/mutable-URL behavior, source-bound metadata,
conversion bounds and portable/offline limitations. API/testing/deployment
describe owner routes, executable gates and the user's 50-minute wait per CI run.
`PROJECT_STATE.md` and `index.md` link current scope; the dated
`execution/IMAGE_DISPLAY_SCALE_2026-10-23.md` records evidence and release status,
not an independent runtime truth. No migration or offline package-version change.
The first exact CI failed new upstream dependency advisories; existing Next and
DOMPurify upgrade to 16.4.1/3.4.17, tracked in `system/RELEASE_SAFETY_BASELINE.md`
and reflected by `system/PDFJS_MIGRATION_CONTRACT.md`'s source platform snapshot.
No direct dependency/exception/gate is added. Only synthetic content and nonsecret
release receipts may be retained.
The second CI's unchanged-query/early-Back draft recovery and the small-image
View hit-target repair are documented in that same execution record; neither
changes routing contracts, schema or offline formats.
The preceding accepted runtime was `cfaa6ed` from five-green run `39848602312`.
`evidence/image-display-scale-release-2026-10-23.json` owns the sanitized
CI/artifact/backup/runtime receipt; the synthetic screenshot receipt retains
its local-versus-CI verification boundaries. Current state/index/deployment and
the execution record retain that release's 0053, unchanged production configuration
and then-direct image rollback `8ca8e90`; the newer receipt above owns current state.

## Single-message Markdown copy — 2026-10-22

`system/MESSAGE_MARKDOWN_COPY_CONTRACT.md` owns canonical whole-message source,
explicit stable image capabilities, per-attachment SVG-to-PNG safety, resource
limits, removal semantics and archive exclusions. `PROJECT_STATE.md` and
`index.md` link the current source/0053 head and latest direct-release
authorization. API/testing/deployment entries own commands and rollout boundaries;
authentication and attachment contracts link the narrow public-read exception.
`execution/MESSAGE_MARKDOWN_COPY_2026-10-22.md` records dated test/CI/deployment
facts, including the accepted exact-source run and production runtime checks.
Frozen synthetic evidence is linked there; no real conversation content, IDs,
URL tokens or credentials belong in these documents.

## Shared-body table release authorization — 2026-10-22

`execution/TABLE_BODY_RELEASE_2026-10-22.md` owns this newly authorized
commit/CI/deployment cycle. `PROJECT_STATE.md`, `index.md` and `deployment.md`
point to it and distinguish the mandatory post-dispatch wait from the earlier
local-only boundary. The new dated raw-evidence entries in `.gitattributes`
preserve recorded hashes/byte sizes across Git checkout; ordinary source
whitespace checks and all release gates remain unchanged.

## Shared body tables / compact structural editing — 2026-10-22

`execution/ux-audit-body-tables-2026-10-22.md` records the user's newly identified
gap between normal-body rendering and editable Table tool presentation. It binds
the code-only findings and four primary-source projects inspected with the
built-in browser. It remains the pre-approval research, with a continuation link
to `execution/TABLE_BODY_SHARED_PRESENTATION_2026-10-22.md`. The latter records
actual shared presentation, whole-draft row/column commands, bounded Undo and
the user's subsequent compact-header revision. `system/AI_RICH_MARKDOWN_CONTRACT.md`
owns the current presentation/editing boundary; `testing.md` owns the local
1,522/81/two-check gate and its explicit external adapters. The implementation's
evidence directory contains synthetic screenshots, authoritative DOM observations,
gate summaries and current source hashes; `evidence/table-body-shared-2026-10-22.json`
binds those artifacts. Exact-source body entry/expanded viewing remain deferred.
No dependency, migration, CI or deployment change.

## Release image registry data-limit continuation — 2026-10-21

Run `39593070512` passed the three quality jobs but ECR Public throttled the
Python image-base manifest with HTTP 429 before Dockerfile execution. The
CI-only `scripts/ci/image-base-sources.sh` now performs bounded ECR→Docker Hub
fallback at the same immutable digest and verifies `linux/amd64` before either
build. Its actual-shell synthetic suite and adjacent release evidence are linked
from `docs/execution/CI_REGISTRY_SOURCE_2026-10-10.md` and
`TABLE_TOOL_RELEASE_2026-10-21.md`; full exact-source CI remains mandatory.

## Release H attachment mobile-layer regression — 2026-10-21

The failed release run `39561847297` isolated a 375px Viewer/Sheet Escape
ownership regression. `scripts/ux/attachment-modal-browser.mjs` mounts the real
Reader handler, Viewer and Vaul Sheet with synthetic adapters; `testing.md`
records its local 12-scenario Chromium result and the API-backed CI boundary.
`ATTACHMENT_RENDERER_CONTRACT.md` owns the layer and keyboard-ownership contract;
the release execution record owns CI/release status. No API data contract,
migration or offline format changed.

## Table/operator release preparation — 2026-10-21

`execution/TABLE_TOOL_RELEASE_2026-10-21.md` records the user's renewed release
authorization, exact-source CI boundary and mandatory pause for their result.
Current state, navigation and deployment distinguish this preparation from
both the completed local phase and the last historical production audit.

## Table closeout and bounded operator repair — 2026-10-21

`execution/ux-audit-table-closeout-2026-10-21.md` closes open-ended table work
at the user's direction, preserves known large-table limits and verifies the
existing 20 source/29 artifact bindings without new editor changes.
`execution/OPS_BACKUP_READERS_2026-10-21.md` and adjacent evidence record the
local-only no-build backup/preflight repair, shell regressions and Docker/Linux
verification debt. Current state, navigation, deployment and testing distinguish
this unreleased work from the 2026-10-19 production audit; no new migration.

## Withdrawn large-table Markdown input trial — 2026-10-21

`execution/ux-audit-table-raw-input-2026-10-21.md` and its adjacent artifacts
record the matched profile, green content tests and subsequent counting probe.
Actual React `textInput` has no `inputType`; zero hint calls invalidate the
earlier claim that the path executed. Callbacks, trust API/state and the trial-
only test are removed; all 20 source/test hashes restore the delimiter-fix
checkpoint. Current documentation no longer presents the 123/1,514 trial checks
as acceptance of a new performance feature. Large-table long tasks remain open.

## GFM delimiter-like table cell parsing — 2026-10-21

`execution/ux-audit-table-delimiter-content-2026-10-21.md` and adjacent
29 artifacts, indexed by `evidence/table-tool-delimiter-content-2026-10-21.json`,
preserve the actual-renderer and mounted-workspace failure baselines,
the full/fast/incremental parser repair, 30 GFM-equivalence cases, desktop
Apply/Undo and 375px touch. Final checks: 122 focused / 76 Chrome / 69 files,
1,513 service-free cases, lint, nonincremental typecheck and single-worker build.
Only the intended parser source changed from the expanded-regression baseline;
after the failed raw-input trial was removed, a final six-gate rerun binds 20
unchanged source/test hashes.
Current state, testing, evidence and navigation indexes are synchronized; no CI,
push or deployment.

## Table input/content fidelity — 2026-10-21

`execution/ux-audit-table-input-layout-2026-10-21.md`, its 24 adjacent artifacts
and `evidence/table-tool-input-layout-2026-10-21.json` distinguish unbound
diagnostic failures/withdrawn trials from six final gates bound to 20 unchanged
source/test hashes: 117 focused / 72 Chrome / 1,508 service-free cases. Current
state, Markdown/flow contracts, testing and indexes reflect Unicode-content and
focus repairs, controlled input, conservative source reuse and the retained
shared renderer. Long tasks remain; no new migration, push, CI or deployment.

## Table row-boundary navigation — 2026-10-21

`execution/ux-audit-table-page-navigation-2026-10-21.md`, 30 adjacent artifacts and
`evidence/table-tool-page-navigation-2026-10-21.json` distinguish the missing-
command baseline, intermediate BODY-focus failure and final boundary controls.
All six local gates bind 20 unchanged source/test hashes: 111 focused / 67 Chrome /
1,502 service-free cases. Desktop and actual 320/375px touch exercise tail edits
and one Undo. Current state, flow/Markdown contracts, testing and indexes agree.
The preceding adaptive record corrects only its mislabeled long-task column;
original observations remain unchanged. New profile phases do not establish an
OOM/latency SLA, and nothing has been pushed, run in CI or deployed.

## Table parsing safety and adaptive-input evidence — 2026-10-21

`execution/ux-audit-table-pending-parse-2026-10-21.md`, its adjacent artifacts and
`evidence/table-tool-pending-parse-2026-10-21.json` own the actual Chrome failure
with enabled Apply during suspended source parsing, the pending-state repair,
latest-input/invalid-input recovery and all six rerun gates. The run binds 20
unchanged source/test hashes: 111 focused / 64 Chrome / 1,502 service-free cases.
`execution/TABLE_TOOL_ADAPTIVE_PREVIEW_2026-10-20.md`, adjacent artifacts and its
separate evidence manifest preserve the previous 62-scenario source checkpoint
and sequential profiles without pretending each trial had a source-hash binding.
Current state, Markdown/flow contracts, testing and indexes now distinguish raw
input from deferred parsing, normal/adaptive preview budgets and the 200-column
exception. Remaining long tasks are explicit; no new release or server acceptance.

## Editable Table tool local continuation — 2026-10-20

`execution/ux-audit-table-code-span-2026-10-20.md`, its adjacent evidence and
`evidence/table-tool-code-spans-2026-10-20.json` bind literal-backtick false
refusal, 70-pass/4-failure baseline, local linear matching, 900 actual GFM
comparisons, desktop Apply/Undo and 375px touch. All six gates bind 20 unchanged
source/test hashes: 111 focused / 62 Chrome / 1,502 service-free cases.
Current state, flow, Markdown/testing and indexes reflect literal-versus-code
semantics. Separate profiling still observes large-table long tasks; no
cross-device or server-memory/production acceptance is inferred.

`execution/ux-audit-table-html-cells-2026-10-20.md`, its adjacent evidence and
`evidence/table-tool-html-cells-2026-10-20.json` bind literal-tag/attribute false
refusal, unified structural validation and desktop/375px correction. They retain
the failing baselines and intermediate reference-fixture error, separately from
106 focused / 61 Chrome / 1,497 service-free cases and six source-bound gates.
Current state/flow/Markdown/testing/navigation entries keep real HTML and
unverified native-clipboard/resource boundaries explicit.

`execution/ux-audit-table-input-2026-10-20.md`, its adjacent evidence directory
and `evidence/table-tool-input-composition-2026-10-20.json` own the composing
Escape draft-loss baseline, shared-focus repair and trusted CDP cell/Markdown
observations. All six final gates bind 20 unchanged source/test hashes:
103 focused / 59 Chrome / 1,494 service-free cases. Current state, flows,
Markdown/testing and navigation entries distinguish these from real candidate
windows, cross-browser/Share browser and production acceptance.

`evidence/table-tool-recovery-actions-2026-10-20.json` binds the later removal
of unavailable Apply, dialog-level recovery description and retained
invalid/stale-draft safeguards. It preserves the 56-pass failing baseline and
new six-gate/57-scenario receipts; preceding empty-state evidence stays unchanged.

`execution/TABLE_TOOL_EMPTY_STATE_2026-10-20.md` and
`evidence/table-tool-empty-state-2026-10-20.json` own conditional removal of the
inert unavailable-table field, Back to source/focus recovery and linked disabled
Apply explanation. They retain the 56-pass failing baseline and the intermediate
viewport-reset test-assumption error, separately from final actual 1440/375px
geometry, 57 Chrome/83 focused/1,491 service-free checks and six local gates.
Current state/flow/Markdown/testing entries are synchronized; GFM's preceding
56-case scoped source/evidence hashes remain historical, not overwritten.

`execution/TABLE_TOOL_GFM_CONTEXT_2026-10-20.md` and
`evidence/table-tool-gfm-context-2026-10-20.json` own the source-bound actual GFM
probe, textarea/quoted-HTML/reference repairs, composed source coordinates,
fail-closed limits and single-frozen-snapshot reuse. They bind the failing
32-pass browser baseline, 83 focused/56 Chrome/1,491 service-free final gates,
18 unchanged affected source/test hashes and the post-repair visual probe.
Current state, flows, Markdown and testing docs distinguish those checks from
complete HTML conformance, real-device/server or OOM acceptance.

`execution/TABLE_TOOL_LITERAL_CONTEXT_2026-10-20.md` and
`evidence/table-tool-literal-context-2026-10-20.json` bind parser-recognized raw
HTML/comment/processing block protection, explicit sample editing, real outside
tables, same-offset CRLF parsing/reference extraction, failed intermediate
attempts and its then-green 75 focused, 49 Chrome and 1,483 service-free Web gates.
They separately retain the subsequently reproduced textarea discrepancies and
the introduced false refusal of a legitimate quoted table. The later GFM
continuation repairs them, without relabeling the older scope as complete
acceptance or binding later test hashes to that older run.

`execution/TABLE_TOOL_VIEWPORT_EDGES_2026-10-20.md` and
`evidence/table-tool-viewport-edges-2026-10-20.json` own the wide-row and long-column
offscreen controls, their separate failing coordinate baselines, CSS viewport-edge
repair, desktop/touch hit tests and full-draft/focus preservation. They bind
45 Chrome, 71 focused, 1,479 service-free cases and final Web gates, keeping the
intermediate short-landscape test-assumption failure separate. Current state,
flows, Markdown and testing docs reflect the repair; older 41-case records and
their then-unresolved probe are not rewritten.

`execution/TABLE_TOOL_CODE_CONTEXT_2026-10-20.md` and
`evidence/table-tool-code-context-2026-10-20.json` own the five prior GFM
fence/container mismatches and their repair, exact-source CodeMirror tree reuse,
prefix-only fallback, neutral nested-list preview and original indentation.
They retain the failing pre-edit and intermediate coverage-check attempts and
bind the final 71 focused, 41 browser and 1,479 service-free cases plus Web gates.
Current flow/Markdown/state docs supersede the old hand-written fence scan;
earlier dated records are not rewritten as passing attempts.

`execution/TABLE_TOOL_NAVIGATION_2026-10-20.md` and
`evidence/table-tool-navigation-2026-10-20.json` bind cross-page vertical movement,
edge-addition focus, native Shift+arrow selection, their intermediate failed
attempts and the final six local gates. Counts remain 67 focused, 37 browser and
1,475 service-free because existing scenarios were strengthened. They also retain
five then-new, then-unresolved GFM fence/container-context mismatches; those
diagnostics are not mislabeled as passing legacy-equivalence or browser results.

`execution/TABLE_TOOL_BRACKET_INDEX_2026-10-20.md` and
`evidence/table-tool-bracket-index-2026-10-20.json` bind the quadratic nested-image
baseline, lazy linear suffix index, legacy-context equivalence and large malformed
input recovery, plus a separately reproduced deep-quote fence-scan timeout and
line-scanning repair. Current state/flow/Markdown/testing docs distinguish
67 focused, 37 browser and 1,475 service-free local passes from real-device/server acceptance.
The later micro-UX pass also records reusable UTF-8 encoding checks and an
explicit settled-preview shape error, with the same focused/browser counts and
Web gates.
No speculative serialization cache or product parser worker was introduced;
existing size limits reject oversized grid input without truncating accepted data.

`execution/TABLE_TOOL_PARSER_REUSE_2026-10-20.md` and
`evidence/table-tool-parser-reuse-2026-10-20.json` own the callback-only duplicate
parser-entry failure/repair, live context and pending-preview safety checks,
35 Chrome scenarios and that checkpoint's Web/1,470-case local gates. Counting and promise
holds wrap the real parser only in the synthetic browser harness; current
flows/Markdown contract explain input priority, exact Apply gating and the lack
of global/historical caches. No migration or publication.

`execution/TABLE_TOOL_LONG_CELL_2026-10-20.md` and
`evidence/table-tool-long-cell-2026-10-20.json` record the display-only renderer
budget for oversized cells, exact source preservation on untouched Apply,
400-cell wide-page cap, incremental cell validation and before/after browser
observations. Its later same-day React deferred-preview experiment keeps Markdown
editing urgent and gates Apply until the rendered draft catches up; 30 browser
scenarios, 62 focused checks and Web typecheck pass, but five-sample measurements
do not show stable improvement and long tasks remain. It does not replace prior
counts or claim real-device/server-memory acceptance.

`execution/TABLE_TOOL_DEFERRED_PREVIEW_2026-10-20.md` and
`evidence/table-tool-deferred-preview-2026-10-20.json` bind the subsequent
React-deferred rich-preview iteration, busy/Apply state, 30 browser scenarios,
62 focused tests, lint/typecheck/diff checks and five-sample observations. The
measurement is inconclusive for stable performance gains; long tasks remain.

`execution/TABLE_TOOL_CONTENT_INTEGRITY_2026-10-20.md` and
`evidence/table-tool-content-integrity-2026-10-20.json` bind the next integrity
checkpoint: math/code/reference failures, the repaired source-forwarding test
adapter, bounded read-only link definitions, 61 focused checks, 27 Chrome
scenarios and all 68 UX files / 1,469 cases plus Web gates. Current state,
flows, rich-Markdown and testing documents distinguish conservative TeX/reference
repair limits from source mutation, and client evidence from server/OOM
acceptance. No dependency, migration, protocol or publication change.

`execution/TABLE_TOOL_PERFORMANCE_2026-10-20.md` and
`evidence/table-tool-performance-2026-10-20.json` own the subsequent input-latency
baseline, repeated-work reductions, four bounded synthetic workloads and latest
22-scenario checkpoint. Current state/flows/Markdown/testing distinguish client
JS heap and five-key observations from server OOM or cross-device acceptance.
Earlier snapshots below retain their original source hashes and counts.

`execution/TABLE_TOOL_WORKSPACE_2026-10-20.md` and
`evidence/table-tool-workspace-2026-10-20.json` extend the initial record with
actual workspace/form/CodeMirror evidence, three reproduced UI failures and
20 Chrome scenarios. Current navigation, flow/testing/Markdown contracts and
Project State distinguish real client integration with explicit API/loader
adapters from authenticated server/Reader/Offline/Share/resource acceptance.
The original 13-scenario evidence remains a dated earlier checkpoint.

`execution/TABLE_TOOL_EDITING_2026-10-20.md` and
`evidence/table-tool-editing-2026-10-20.json` own the current local table
interaction, synthetic screenshots, original failing mixed-newline regression,
test receipts and verification limits. Project State and `system/USER_FLOWS.md`
describe one actual editable rendered table above editable Markdown, edge
controls and bounded paging, not the retired multi-mode/duplicate-grid UI.
`system/AI_RICH_MARKDOWN_CONTRACT.md` documents the shared semantic/security
configuration and retained GFM alignment; `testing.md` documents the explicit
loopback browser gate and its adapters. No API, migration, canonical/export,
offline-package or Dexie contract changes; accepted production is unchanged.
The no-budget optimization goal remains active with no CI, push or deployment.

## Accepted OOM deployment and backup closeout — 2026-10-19

`execution/OOM_RELEASE_2026-10-19.md` and
`evidence/oom-release-2026-10-19.json` own exact-source CI **39231559224**
attempt 1, production **50f6de4/0052**, runtime acceptance, current/direct
rollback **50f6de4/f3b331a**, verified backup retention and post-cleanup
9.0 GiB available space. Project State, index, deployment/environment,
testing, API/import/backend/capacity contracts and evidence/execution indexes
now distinguish this release from the preserved pre-release local checkpoints.
The implicit-build helper P1, reviewed invalid-action Web errors, online-backup
atomicity limit and unexecuted long-load/PID1/browser gates remain explicit.
Rules and generated agent memory are unchanged. Documentation-only closeout
does not trigger another push, CI or deployment; local review files remain.

## Authorized OOM release preparation — 2026-10-19, historical checkpoint

`execution/OOM_RELEASE_2026-10-19.md` and
`evidence/oom-release-preflight-2026-10-19.json` own the new user-authorized
release cycle, failed local full-suite result, independent failed-case rerun,
resource-observation limits and native-exit propagation checks. Project State,
index, testing, deployment and deployment/environment facts distinguish this
authorization from unchanged accepted production. The earlier local-only audit
records retain their original timestamps and meanings. CI must finish and its
exact artifacts must be verified before deployment; dispatch pauses for the
user's result.

## Local search/gzip OOM continuation — 2026-10-19

`execution/OOM_SEARCH_GZIP_FOLLOWUP_2026-10-19.md` and the separate
`evidence/search-retention-2026-10-19.json` /
`evidence/compressed-admission-2026-10-19.json` own this continuation's local
snapshots, allocation/probe comparisons, real task failure/retry, native CanJSON
selector fix and PostgreSQL/rollback limits. Project State/index distinguish
these from unchanged production; Adaptive Import, Backend/API, API reference,
testing and the capacity contract describe the same local boundary. No new
migration, push, CI or deployment; the previous full API batch is historical,
not relabelled as this continuation's complete rerun.

## Authorized local OOM follow-up — 2026-10-19

`execution/OOM_IMPORT_EXPORT_FOLLOWUP_2026-10-19.md` and
`evidence/server-body-retention-2026-10-19.json` own the local baseline/repair
comparison, import commit admission, streaming draft/export retention, bounded
search/legacy-archive batches and verification limits. Project State and index
distinguish this new authorized working-tree repair from unchanged production
`f3b331a/0052`; Adaptive Import, Backend/API, API reference and the capacity
contract describe those local boundaries. No migration, push, CI or deployment.

## Accepted feature/import release — 2026-10-19

`execution/FEATURE_RELEASE_2026-10-19.md` and
`evidence/feature-release-2026-10-19.json` own exact-source CI 39135555660,
artifact 12141071331, the stopped-writer 0051→0052 migration, data comparison,
authenticated/independent runtime acceptance, preserved guard failures and
remaining low-memory/PID1/browser limits. Project State, index, deployment and
deployment/environment facts now point to f3b331a/0052 and the mandatory
consent-revoking direct rollback to 3e68d1f/0051. User flows and the API,
Adaptive Import, Cleanup and Context contracts describe released behavior,
not unshipped work. Fixed default Skill ZIPs are unchanged. Prior local records
retain their original test boundaries; no broader docs restructure or extra
push/CI/deployment is included in this documentation-only closeout.

## Authorized CI repair — 2026-10-18

`execution/CI_QUALITY_REPAIR_2026-10-18.md` records run 39130940184's passing API,
ECR settings-container failure and six stale preference-fixture browser failures.
It owns the 12-case high-revision browser matrix and 34 source/synthetic-shell
checks. `system/RELEASE_SAFETY_BASELINE.md` documents bounded same-digest official
PostgreSQL fallback and fixture-owned cleanup; `testing.md` preserves verification
limits. Project State and index distinguish the now-authorized/pushed release
candidate from earlier local-only checkpoints and unchanged production.

## Table, TOC, cleanup and annotation implementation checkpoint — 2026-10-17

`execution/CHAT_READER_TABLE_TOC_CLEANUP_ANNOTATIONS_2026-10-17.md` preserves
the original implementation and local-test evidence. These capabilities and
Context 1.1 were later included in the accepted `f3b331a` release; current
contracts and verification limits are indexed in the
[release record](execution/FEATURE_RELEASE_2026-10-19.md). Fixed default Skill
ZIPs remain unchanged.

## Plain Markdown and contextual file-drop enhancement — 2026-10-18

`execution/IMPORT_DESTINATION_MARKDOWN_2026-10-18.md` preserves focused
verification for one-assistant plain Markdown import, route-aware file drops,
destination persistence and its then-pending browser test. The feature shipped
in `f3b331a`; current contract and release limits are in
`system/ADAPTIVE_IMPORT_CONTRACT.md` and the accepted release record.

## Multi-file import stability — 2026-10-18

`execution/IMPORT_STABILITY_2026-10-18.md` preserves the local stability evidence for
bounded multi-file upload admission, durable queued initial adaptive analysis,
Task Center recovery/cancellation and synchronous downstream FastAPI routes, and
retryable resource-pressure responses, thread-safe admission initialization,
input-scaled memory headroom, host/cgroup-aware probes, streamed draft rollback
and per-message compact noise normalization reuse. The import workspace maps
the new memory/queue failure codes to bilingual recovery instructions.
Current contracts are `system/ADAPTIVE_IMPORT_CONTRACT.md` and
`system/CONTENT_CLEANUP_CONTRACT.md`. `testing.md` keeps test boundaries.
`evidence/import-service-oom-2026-10-18.json` is a sanitized read-only kernel/
container observation, not a stress test or repair acceptance.
`evidence/noise-detection-compact-reuse[-mixed]-2026-10-18.json` bind final
function-only timing/allocation to both source hashes; the corresponding
non-compact `noise-detection-reuse*` files retain superseded memory-regression
iterations. `evidence/noise-review-allocation-2026-10-18.json` compares bounded
synthetic candidate-page source projection with a reduced old-style full-version
join. `evidence/import-analysis-memory-2026-10-18.json` measures the Python
allocation ratio for two synthetic JSON shapes and binds the analyzer source
hash; it supports the configurable admission multiplier but is not RSS/OOM
acceptance. `scripts/performance/measure-import-analysis-memory.py`,
`scripts/performance/measure-noise-detection.py` and
`scripts/performance/measure-noise-review.py` reproduce the synthetic
measurements without user data.
The same stability change configures Starlette's pre-route multipart spool
threshold through `MULTIPART_SPOOL_MAX_SIZE_KB` (default 64 KiB), so a
multi-file batch cannot accumulate one megabyte of in-memory spool per file
before route-level admission runs.
This batch does not claim Linux/PID1, long-run low-memory, CI, or deployment
acceptance, nor noise-specific production OOM causation. The changes shipped in
`f3b331a`; the release record owns current deployment status and remaining
low-memory/PID1 acceptance limits.

## Local Unicode normalization — 2026-10-17

`execution/NOISE_UNICODE_NORMALIZATION_2026-10-17.md` owns cross-character NFKC
red/green reproduction, raw-envelope/old-consent semantics, runtime Unicode
differentials, compact-origin performance iteration and remaining limits.
`evidence/noise-unicode-normalization-2026-10-17.json` binds the historical local source,
aggregate scalar/work counts, synthetic timing/allocation, final related
**237 / 1 capability skip** and fresh PostgreSQL **10/10**. It stores no raw
source/rule text or business identities. Project State, index, testing and
`system/CONTENT_CLEANUP_CONTRACT.md` resolve the earlier open NFKC item; the
earlier literal evidence remains unchanged history. Current production status
is recorded in the accepted 2026-10-19 release.

## Local literal matching — 2026-10-17

`execution/NOISE_LITERAL_MATCHING_2026-10-17.md` owns the normalized-short
approximate-rule missed matches, no-copy boundary work, rejected Python-loop
performance iteration, synthetic allocation/timing limits and real API
trial-to-refined-apply evidence (**194 / 1 capability skip**, separate PostgreSQL
17 range/source **7/7**). `evidence/noise-literal-matching-2026-10-17.json`
retains aggregate measurements, source binding and three still-failing Unicode
equivalence probes without source/rule text at that checkpoint. The Unicode
follow-up above owns their later repair; these historical results are not
rewritten as if already passing. Current production status is in the accepted
release record.

## Local worker shutdown — 2026-10-17

`execution/WORKER_SHUTDOWN_2026-10-17.md` distinguishes the planned forced
idle-worker stops (`OOMKilled=false`) from the prior global OOM. It owns the
local startup-signal, idle wait, unstarted-claim compensation and active-task
drain changes, and the follow-up cancellation-safe compensation (four real
SQLite race reproductions before the fix). Current related tests pass
**127 / 4 POSIX-only skipped**, plus **4/4** disposable PostgreSQL 17 ordering
cases with confirmed row-lock waits. Initial PostgreSQL missing-owner fixture
errors and Windows/POSIX/PID 1 limits remain explicit. Project State, testing,
index and `system/OBSERVABILITY_CONTRACT.md` distinguish this historical
checkpoint from released behavior and its still-unverified Docker PID 1 limits.
The observability contract also corrects its stale 100,000-entry description:
the deployed diagnostic call explicitly supplies 2,000 entries / 150 ms per root.

## OOM stability accepted release — 2026-10-17

`execution/OOM_STABILITY_2026-10-17.md` owns the kernel-confirmed shared-host
OOM cause, evidence boundary, focused API/PostgreSQL/synthetic Linux shell
results and accepted exact-source **3e68d1f / CI 38933466143 attempt 2**.
`evidence/oom-release-2026-10-17.json` owns sanitized independent acceptance.
The deployment runbook, environment facts, testing summary, index and Project
State identify current/direct rollback **3e68d1f/aea13fe**, both 0051, and keep
the older 0050 downgrade rule separate. They preserve the initial false-negative
helper rollback, the live-writer backup's non-atomicity boundary and existing
stopped-writer recovery point; no host-global settings, other applications,
business storage or PostgreSQL were changed. No retention cleanup occurred.
At that 2026-10-17 checkpoint, further optimization was local only. The later
accepted release and current stop boundary are recorded above.

## Accepted UX release and low-memory deployment — 2026-10-16

`execution/UX_RELEASE_2026-10-16.md` and sanitized
`evidence/ux-release-2026-10-16.json` own exact-source run 38902167421,
all five jobs/13 Web gates, retained attempt-1 settings evidence, original
image/support checks and 14 selected synthetic screenshots. The initial
12-orphan gate and old-API host OOM remain historical, not rewritten as success.

After explicit user approval, low-memory maintenance verified a full original
backup, preserved/isolate-copied all 12 files without deletion, proved canonical
rows/other stores unchanged and the original asset tree exactly reconstructible,
then applied only 0051. All 84 old-column table fingerprints, four storage roots,
313 attachment hashes and 67 live counts pass; HTTP/auth/runtime acceptance,
safe rollback warning, pointers and two-backup retention are finalized.
The new isolation helper passes all 14 Linux synthetic tests.

`PROJECT_STATE.md`, `index.md`, `testing.md`, `deployment.md` and
`system/DEPLOYMENT_AND_ENVIRONMENT.md` now identify current aea13fe/0051 and
rollback 84988a2 (safe downgrade first), retaining the earlier blocked checkpoint.
`system/CONTENT_CLEANUP_CONTRACT.md` and `system/USER_FLOWS.md` align deployed
editable ranges with their CI evidence without claiming production browser,
real-device touch or assistive acceptance. No application/workflow source changed
in this operational/documentation closeout; no new CI was dispatched.
Current facts are in the short entries/system docs, dated details in execution/evidence.

## UX release execution — 2026-10-16

`execution/UX_RELEASE_2026-10-16.md` owns the separately authorized commit/CI/
deployment attempt, separate PostgreSQL 17 fixture, initial/second exact-source
CI findings, 235-plus-six focused local browser results and the separately
dependency-matched API transport diagnosis. Quality artifact names now
retain source/attempt separation on retries. `PROJECT_STATE.md`, `index.md`,
`testing.md` and the pending 0051
deployment boundary remain current summaries, not claims that a failed or
incomplete CI run has been accepted. Historical service-free boundaries below
are preserved rather than relabelled as deployment evidence.

The same execution record now preserves the unfinished 463-case settings gate,
23 failure contexts and 28-case authenticated follow-up. Current
`system/CONTENT_CLEANUP_CONTRACT.md`, `system/FRONTEND_ARCHITECTURE.md` and
`system/BACKEND_AND_API.md` describe independent post-ack metadata reads,
sibling Share-page invalidation, task-identity uniqueness across worker
state transitions and notebook draft reads independent of locale changes.
The same record preserves the 27/28 and 26/28 confirmation failures, the
separate locale-overwrite evidence, browser-captured input/React-185 rollback
and transition-only draft risk repair. It does not relabel earlier failed
browser runs. No API/schema compatibility boundary is removed.

The same release record owns run 38857719980's five failed browser cases,
the pre-open Dexie fault-injection reproduction, Response-method correction,
separate intermittent scoped-cleanup failures and durable-save admission
red/green regression. `system/FRONTEND_ARCHITECTURE.md` documents waiting only
for pending draft persistence, retaining the post-wait readiness check and
no-replay rule. Local checks do not accept the failed run or replace the
required new exact-source CI. The user owns reporting the next CI result;
dispatch must not start automatic watching or deployment.
The execution record also retains the post-save-fix 34/35 failure and
diagnostic-only passes, and documents a finite failed-sync response barrier
for the explicit cross-tab cleanup edit. Its original destructive/data
assertions remain; it does not substitute for the independent annotation
recovery probes. Exact-source run **38867774061** is also recorded there:
settings passed, API/Web failed before checkout on the ECR Public data limit,
and the secondary missing-summary-module message is explicitly classified as
a checkout cascade. The run is not release acceptance; a new exact-source
retry remains required.

The same release record and current state/testing/index summaries now own
run **38874465008**: passing API/0051 and default PWA, failed auth copy
adapter, and a not-reached negative PWA gate. The original quality ZIP digest
and trace distinguish a real 401/current recovery copy from an access failure.
The test-only follow-up retains and strengthens capability assertions; local
auth **18/18**, separate protected-Share **5/5** and Share lifecycle **23/23**
are not promoted to full exact-source CI or deployment acceptance.

The same record now owns completed run **38879420622**: API/0051, settings
**463 plus one restore**, and 12 Web gates passed; only the final negative
PWA gate failed (**17/18**) on a Chinese-only Viewer assertion against the
correct English recovery copy. Original Web/settings ZIP digests and the
failure context were verified. Its first test-only bilingual follow-up used
private preference requests and passed locally with API authentication disabled.
Run **38885644480 attempt 2** then exposed 401 responses from those requests
after the authenticated API restart. The corrected adapter uses browser
`Accept-Language` without a private session and retains the exact locale,
cache/focus/recovery assertions. Local negative **19/19**, separate repetitions
**10/10**, attachment Node **65/65**, lint, typecheck and the earlier
negative-test production build are bounded
local evidence, not complete CI/deployment acceptance. No current product or
compatibility contract changed.

The post-auth follow-up also retains the copied-source no-tests-discovered
diagnostic separately from the actual red/green results. A CI-matched split
fixture requires anonymous preference **401**, reproduces both old Viewer
failures, and passes corrected complete negative **19/19** plus separate
bilingual **10/10**. Auth-disabled passes remain separate evidence, not a
substitute for this fixture or the next full exact-source CI.

## Service-free UX continuation — 2026-10-16

`execution/ux-audit-service-free-regression-2026-10-16.md` owns the serialized
63-file run, initial **1,103 passed / 304 failed**, fourteen adapter repairs,
intermediate results and final **1,412 passed / 0 failed / 0 skipped**.
Its adjacent evidence retains the outputs and exact file/hash manifest.
The Share edge report separately owns the pre-edit retired-entry finding and
7-pass/2-fail reproduction, followed by nine passing actual-loader cases.
No tests were skipped or removed to obtain the final result.

`PROJECT_STATE.md`, `index.md` and `testing.md` own the current verification
overlay; older “unexecuted” statements remain original checkpoints and are
superseded only for the exact Node files in this run. Full Web lint and
nonincremental typecheck passed. No service/browser, real-storage/Worker,
PostgreSQL, full API/PWA/build, resource, commit, CI or deployment acceptance
is implied. No API/schema/format/dependency change in this continuation.

## Noise candidate exact markers — 2026-10-16 verification

`execution/ux-audit-noise-candidate-range-markers-2026-10-15.md` owns the
pre-edit source findings and precise-marker decision; its adjacent evidence
directory retains sanitized source observations and final aggregate results.
The audit started October 15; final local checks completed October 16.
`system/CONTENT_CLEANUP_CONTRACT.md`, `system/USER_FLOWS.md` and
`system/FRONTEND_ARCHITECTURE.md` own selected exact markers, retained/plain
fallback and correct checkbox lifecycle descriptions. `PROJECT_STATE.md`,
`index.md` and `testing.md` summarize verification.

`cleanup-range-selection.test.mjs` now owns six helper checks;
`cleanup-candidate-markers.test.mjs` owns seven real React collapsed server-markup
checks. **13 passed**, targeted Web ESLint, nonincremental typecheck and diff
whitespace passed. No API/schema change or repeat of the prior API suite;
no browser/mounted/expanded-event, PostgreSQL, service, build, CI, commit or
deployment acceptance is implied.

## Noise candidate editable ranges — 2026-10-15

`execution/ux-audit-noise-range-editing-2026-10-15.md` owns the pre-edit evidence,
two-level bulk/refinement design, error recovery and local verification boundary.
Its evidence directory retains only sanitized aggregate results, not messages,
IDs, tokens, credentials or request logs. This batch supersedes the previous
bulk-only batch's range-editor deferral.

`system/CONTENT_CLEANUP_CONTRACT.md` owns nullable reviewed ranges, source/edit
token validation, preserved KEEP/reselect consent and shared preview/apply
expansion. `api-reference.md` owns the two owner-scoped endpoints and payloads;
`system/USER_FLOWS.md` and `system/FRONTEND_ARCHITECTURE.md` own range selection,
pending-checkbox and unknown-write recovery. `deployment.md` and
`system/DEPLOYMENT_AND_ENVIRONMENT.md` distinguish source head 0051 (unapplied)
from accepted production 0050 and require a safe, separately authorized rollback.
`testing.md`, `PROJECT_STATE.md` and `index.md` summarize local verification
without implying PostgreSQL migration, browser, CI or deployment acceptance.

The focused synthetic API suite, Unicode helper tests, nonincremental Web
typecheck and targeted ESLint are recorded in the execution report. Auth
isolation and PostgreSQL competing-save/downgrade regressions are authored but
not executed. No service, browser, full build, new CI, commit or deployment ran.

## Noise review bulk selection and exact-range design — 2026-10-15

Historical partial batch; the range-editor deferral below is superseded by the
follow-up above.

`execution/ux-audit-noise-bulk-selection-editing-2026-10-15.md` owns the
source audit, design decision and evidence boundary for multi-candidate noise
review. The review UI now states the current filtered scope/count, exposes
bulk-save feedback, and labels each candidate's KEEP/DELETE state. Exact-range
refinement remains in the existing Markdown source-selection flow; a future
preview-range editor requires a version-bound API contract and is not implied
by this batch. Targeted Web ESLint and `git diff --check` passed; no service,
browser, build, full tests, commit, CI or deployment ran.

## Adaptive import session action lifecycle — 2026-10-15

`execution/ux-audit-import-session-action-lifecycle-2026-10-15.md` owns the
pre-edit concurrent session-snapshot and stale grouping evidence, implementation
limits and source checkpoint. `scripts/ux/adaptive-import-session-action-lifecycle.test.mjs`
owns the authored extraction of the actual session-action lease/token,
wrong-session suppression, competing-control state and grouping resync. It
remains unexecuted.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own the current
source-level action ordering and grouping-state behavior; `PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. Existing import API, parsing,
source retention, commit, `.cr`, offline package and Share contracts remain.
No tests/gates, services, browser, commit, CI, deployment or resource
measurement ran; mounted React, network ordering, API transaction and keyboard
acceptance remain pending.

## Source-editor attachment picker dialog — 2026-10-15

`execution/ux-audit-source-editor-attachment-picker-dialog-2026-10-15.md`
owns the pre-edit modal/focus evidence and the narrow hook wiring.
`scripts/ux/source-editor-attachment-picker-dialog.test.mjs` owns authored
extraction of the actual picker, root/search refs, backdrop attribute and the
unchanged shared Escape/Tab/restoration hook. It remains unexecuted.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
source-level dialog focus behavior; `PROJECT_STATE.md`, `index.md` and
`testing.md` summarize status. Query, filter, retry, layout, attachment and
API contracts remain. No new modal library, timer, request, dependency,
storage, `.cr`, offline package or Share change. Browser keyboard, screen-reader,
mobile and nested-modal acceptance remain pending. No tests/gates, services,
browser, commit, CI, deployment or resource measurement ran.

## Source-editor discard-and-switch cleanup — 2026-10-15

`execution/ux-audit-source-editor-discard-switch-2026-10-15.md` owns the
pre-edit bypass evidence and narrow cleanup repair.
`scripts/ux/source-editor-discard-switch.test.mjs` owns authored extraction of
the real workspace cleanup/close/discard handlers, unmount job retirement,
pending-banner feedback and parent switch contract. It remains unexecuted.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own the current
source-level cleanup order and unchanged save/keep-file policy; `PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. No new upload protocol, retry,
abort guarantee, message version, canonical Markdown, Share URL, `.cr`, offline
package, API schema or attachment retention policy. Already-sent/server-side
effects are not claimed reversible. Real upload timing, browser focus,
server-object and resource acceptance remain pending. No tests/gates, services,
browser, commit, CI, deployment or resource measurement ran.

## Share edge-window loading lifecycle — 2026-10-15

`execution/ux-audit-share-edge-loading-lifecycle-2026-10-15.md` owns the
pre-edit missing active-visit/error-owner evidence and the narrow lifecycle
repair, plus the 2026-10-16 retired-entry finding and failing reproduction.
`scripts/ux/share-edge-loading-lifecycle.test.mjs` owns
extraction of both real nested edge loaders and controlled current success,
retirement, direction-reversal, entry admission, current failure and finalization
cases. All nine passed in the full 2026-10-16 service-free run.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
source-level edge merge/anchor/error behavior; `../PROJECT_STATE.md`, `index.md`
and `testing.md` summarize status. Complete-turn requests, leases, real DOM
anchors, window/trim policy and no-abort behavior remain unchanged. No API,
query key, storage, Share URL, package/Dexie, timer, retry or dependency
change. Browser slow-response, scroll reversal/unmount, resource and
production acceptance remain pending. Full Web lint and nonincremental typecheck
passed; no services, browser, build, commit, CI, deployment or resource
measurement ran.

## Share unlock lifecycle — 2026-10-15

`execution/ux-audit-share-unlock-lifecycle-2026-10-15.md` owns pre-edit
duplicate/stale attempt and input-state evidence, the local repair and limits.
`scripts/ux/share-unlock-lifecycle.test.mjs` owns authored extraction of real
visit/layout, unlock ref/state/callback/reset and gate JSX/helper with controlled
hooks/transport/query outcomes and static markup. It remains unexecuted.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
source-level admission/retirement/input behavior; `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. Passwords remain memory-only;
current failure/whitespace are retained and only a current successful metadata
read clears input. No new request/retry/abort/timer/dependency, API/query key,
auth/cookie/rate-limit or Share URL/storage/package/Dexie policy. Sent POSTs
and server effects are not undone. Real auth, browser keyboard/password-manager
and slow-response acceptance remain pending. No tests/gates, services, browser,
commit, CI, deployment or resource measurement ran.

## Share stored-position shape — 2026-10-15

`execution/ux-audit-share-position-shape-2026-10-15.md` owns pre-edit unsafe
record/query/restore evidence, the bounded read guard and compatibility limits.
`scripts/ux/share-navigation-retirement.test.mjs` extends actual helper/
initialization/query/restore cases for wrong shapes/overflow, unanchored
fallback and unchanged current/legacy/minimal/extra metadata. It remains
unexecuted with controlled digest/storage/query/transport/DOM/hook adapters.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own source-level
accepted-record conditions and null-anchor behavior; `../PROJECT_STATE.md`, `index.md` and
`testing.md` summarize status. No stored-format migration, read-time deletion/
rewrite, exact-key/UUID/new-metadata requirement or new persistence field.
Key/bytes, real-anchor restore order, API, packages and Dexie remain. Invalid
records do not falsely disable usable storage. Well-shaped stale/out-of-scope
targets remain separate. No tests/gates, services, browser, commit, CI,
deployment or resource measurement ran.

## Share position-storage recovery — 2026-10-15

`execution/ux-audit-share-position-storage-recovery-2026-10-15.md` owns pre-edit
initialization/storage/discard evidence, optional nonpersistent reading and
remaining runtime boundaries.
`scripts/ux/share-navigation-retirement.test.mjs` extends actual initialization/
key/read/query cases with controlled disable-ref/setter/storage adapters.
`scripts/ux/share-position-storage-recovery.test.mjs` reuses actual
persistence/discard effects, status classification/error class and header JSX.
Both are unexecuted; controlled crypto/storage/queries/position capture/
time/layout/commits do not prove browser durability, scroll or announcements.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
readiness/failure/discard and no-new-height feedback behavior;
`../PROJECT_STATE.md`, `index.md` and `testing.md` summarize status. The finite
unavailable flag and visit-tagged disable ref are memory-only, not stored/API
fields. SHA-256 keys/bytes, idle/cached-unload save timing, transient/password
retention, Share URL/access, complete turns/anchors, package/Dexie and schema
remain. A denied removal is not claimed successful; no automatic retry,
polling, dependency or mid-reading restore. Position-shape validation has the
separate source-only follow-up above; well-shaped stale/out-of-scope targets,
indefinitely pending digest and edge/unlock remain separate. No tests/gates,
services, browser, commit, CI, deployment or resource measurement ran.

## Share tablet navigation dialog — 2026-10-15

`execution/ux-audit-share-tablet-navigation-dialog-2026-10-15.md` owns pre-edit
modal/focus evidence, the existing-hook repair and remaining runtime boundaries.
`scripts/ux/share-tablet-navigation-dialog.test.mjs` is authored and unexecuted,
with extracted Share visibility/ref/hook wiring/section attributes and the
actual unchanged dialog hook. Hooks/layout/ref attachment, DOM/order,
focus/keys and timers are controlled adapters, not mounted browser/assistive
acceptance.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current tablet
modal behavior; `../PROJECT_STATE.md`, `index.md` and `testing.md` summarize
status. Only the tablet section ref/semantics and existing-hook integration
are new. Phone/Vaul, visual dimensions, desktop rails, navigation/anchors,
Share access/URL, storage/package/Dexie and API/schema remain. Existing hook
listener/cleanup-timer behavior is reused, not a new global architecture.
Background inertness and actual keyboard/screen-reader/breakpoint/scroll/
viewer acceptance remain unproven. No tests/gates, services, browser, commit,
CI, deployment or resource measurement ran.

## Reader navigation-sheet lifecycle — 2026-10-15

`execution/ux-audit-reader-navigation-sheet-lifecycle-2026-10-15.md` owns
pre-edit cross-utility completion and feedback evidence, local intent fences
and remaining runtime boundaries.
`scripts/ux/reader-navigation-sheet-lifecycle.test.mjs` is authored and
unexecuted with actual extracted scope/ref/state/effect, utility/tab/action
callbacks, visit/account guard, JSX callers, TOC helper and status fragments.
Hooks, availability/account clock, parent/activation state and core navigation are
controlled; mode labels/fragment markup are not real remote/offline or
mounted overlay acceptance.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
surface/sequence ownership; `../PROJECT_STATE.md`, `index.md` and `testing.md`
summarize status. The stable internal utility callback, activation counter and
scope ref/feedback flags are memory-only. Query/prefetch, complete-turn/DOM-anchor, position,
package/Dexie, API/schema, overlay and dependency boundaries remain. Begun
helpers are not aborted; delayed workspace-open/source-editor confirmation
and other utility action lifetimes remain separate. No tests/gates, services,
browser, commit, CI, deployment or resource measurement ran.

## Share navigation-sheet lifecycle — 2026-10-15

`execution/ux-audit-share-navigation-sheet-lifecycle-2026-10-15.md` owns pre-edit
sheet completion/feedback and same-batch reopening evidence, local scope/
sequence/activation implementation and remaining browser boundaries.
`scripts/ux/share-navigation-sheet-lifecycle.test.mjs`
is authored and unexecuted with actual extracted handlers/effect/state, four
JSX callers, TOC locator helper and status fragments. Hooks, parent/activation
state and core navigation are controlled adapters; fragment markup is not a mounted
overlay or announcement result.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current sheet
activation/feedback behavior; `../PROJECT_STATE.md`, `index.md` and `testing.md`
summarize status. New scope/sequence/feedback flags and the explicit-open
activation counter are memory-only, not API or stored fields. Desktop rails,
overlay presentation, complete-turn/real-DOM
navigation, Share access/URL and storage contracts remain. No physical abort,
new timer/subscription/dependency or measured resource saving is claimed.
Common Reader sheet completion and Share tablet modal/keyboard wiring have
the separate source follow-ups above; runtime acceptance remains pending.
No tests/gates, services, browser, commit, CI or deployment ran.

## Share navigation and saved-position retirement — 2026-10-15

`execution/ux-audit-share-navigation-retirement-2026-10-15.md` owns pre-edit
late-navigation, restore-replay and unscoped local-readiness evidence.
`scripts/ux/share-navigation-retirement.test.mjs` is authored with actual
extracted callbacks/effects/manual intent and key/position/window helpers;
hooks, query state, digest/storage, transport, leases and geometry are
controlled adapters. It remains unexecuted; no historical Reader/Share check
verifies the current batch.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
ephemeral visit/intent/storage-readiness behavior; `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. The optional fifth navigation
argument and visit tag are internal memory contracts, not stored/API fields.
Share URL/auth, SHA-256 namespace/position bytes, complete turns, real DOM
anchors and optional old-server resolver compatibility remain. Already-started
work is not aborted; sheet-owned feedback and crypto/storage failure have
separate source follow-ups above, while edge and unlock remain separate.
No tests/gates, services, browser or CPU/RSS
measurement ran.

## Reader navigation retirement — 2026-10-15

`execution/ux-audit-reader-navigation-retirement-2026-10-15.md` owns pre-edit
async-boundary, late-failure and footer-resurrection evidence.
`scripts/ux/reader-navigation-retirement.test.mjs` is authored with actual
extracted Reader callbacks, visit guard, reset effect and locator/window
helpers; transport, neighborhood scheduling, leases, geometry and hooks are
controlled adapters, including source-reset token replay and per-source
locator-validation retirement. `scripts/ux/conversation-search-selection.test.mjs` is
updated to supply the shared publication callback and passed 48/48 in the
selection continuation. `scripts/ux/reader-navigation-retirement.test.mjs`
remains unexecuted; earlier navigation/readiness checkpoints do not verify
the Reader-retirement-specific changes.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
in-memory ownership and dismissal behavior; `../PROJECT_STATE.md`, `index.md`
and `testing.md` summarize status. Complete-turn/DOM-anchor, stored-data,
Share/package/Dexie, API and deployment contracts remain unchanged.
Already-started transport/helper work is not aborted. No tests/gates,
services, browser or CPU/RSS measurement ran.

## Conversation-search navigation lifecycle — 2026-10-15

`execution/ux-audit-conversation-search-navigation-lifecycle-2026-10-15.md`
owns the pre-edit late-completion, missing-feedback and duplicate-activation
evidence. `scripts/ux/conversation-search-selection.test.mjs` is extended with
controlled lifecycle cases and the extracted actual Reader publication adapter;
`scripts/ux/offline-search-retry.test.mjs` gains the required layout-effect stub.
The shared component file passed 48/48 on 2026-10-16 as recorded by the
selection report; the offline-retry file remains unexecuted. Neither result
is mounted React/browser or active-cancellation evidence.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
interaction behavior; `../PROJECT_STATE.md`, `index.md` and `testing.md`
summarize status. The optional callback ownership predicate/active prop are
in-memory component contracts, not stored/API/package fields. Begun Reader
navigation and footer previous/next are not cancelled or redesigned.
No tests/gates, services, browser or resource measurement ran.

## Conversation-search occurrence selection — 2026-10-15, local verification

`execution/ux-audit-conversation-search-selection-2026-10-15.md` owns the
pre-edit numeric-selection evidence, occurrence-level identity, missing-target
notice, visible-index arrow behavior and ephemeral return-state compatibility.
On 2026-10-16, `scripts/ux/conversation-search-selection.test.mjs` passed
48/48 with no failures or skips. It exercises the actual compiled component
with controlled hooks, query results, timers and navigation, not mounted React
or browser/search transport. Targeted ESLint, nonincremental Web typecheck and
`git diff --check` also passed.

`system/FRONTEND_ARCHITECTURE.md` and `system/USER_FLOWS.md` own current
interaction behavior; `../PROJECT_STATE.md`, `index.md` and `testing.md`
summarize status. The optional panel-state key is memory-only, not a new
persistence/schema/API/package field. Search/read/retry and DOM-anchor
contracts remain. The separate offline retry and navigation-lifecycle
regressions remain unexecuted. No service, browser, full API/PWA suite or
resource measurement ran.

## Conflict resolution recovery — 2026-10-15

`execution/ux-audit-offline-conflict-resolution-recovery-2026-10-15.md`
owns the pre-edit double-failure and late-submit evidence, unconfirmed marker
state, read-only recheck and already-waiting continuation guards. It extends,
not replaces, the preceding merge-draft repair.
`scripts/ux/offline-conflict-merge-draft-refresh.test.mjs` is updated with
controlled status failures and retired confirmation/prepare/retry/lookup/
invalidation/unmount cases; the entire file remains unexecuted.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`, `system/FRONTEND_ARCHITECTURE.md`
and `system/USER_FLOWS.md` own current behavior; `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. Receipts, descendant rebase,
draft keys, storage, API, packages, managers and deployment are unchanged.
No tests/gates, services, browser or resource measurement ran.

## Conflict merge draft refresh protection — 2026-10-15

`execution/ux-audit-offline-conflict-merge-draft-refresh-2026-10-15.md`
owns the pre-edit overwrite evidence, per-visit draft initialization, locale
independence and old read/save completion boundary.
`scripts/ux/offline-conflict-merge-draft-refresh.test.mjs` is authored but
unexecuted. It adapts the actual compiled component with controlled hooks,
promises and storage; it is not mounted React, Dexie or browser acceptance.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`, `system/FRONTEND_ARCHITECTURE.md`
and `system/USER_FLOWS.md` own current behavior; `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. Draft keys, resolution receipt,
outbox, package, schema, API and deployment contracts are unchanged.
No tests/gates, services, browser or resource measurement ran.

## Sync-center visible inspection coalescing — 2026-10-15

`execution/ux-audit-sync-center-inspection-coalescing-2026-10-15.md` owns
pre-edit overlapping-scan evidence, the effect-local active/latest-pending
scheduling bound and its cancellation/measurement limits.
`scripts/ux/sync-center-hidden-inspection.test.mjs` is updated with synthetic
burst, supersession, sibling-rejection settlement and retired-queue cases;
it remains unexecuted and is not actual Cache Storage/React/browser evidence.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`, `system/FRONTEND_ARCHITECTURE.md`
and `system/USER_FLOWS.md` own current behavior; `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. Verification rules, stored bytes,
package compatibility, Dexie, API, managers and dependencies are unchanged.
No tests/gates, services, browser or CPU/RSS measurement ran.

## Sync-center partial local reads — 2026-10-15

`execution/ux-audit-sync-center-partial-read-recovery-2026-10-15.md` owns
pre-edit aggregate-failure evidence, independent section settlement, missing-
section feedback, successful-read guards and the local-only Retry boundary.
The existing `scripts/ux/sync-center-tab-read-scope.test.mjs` and
`scripts/ux/sync-center-hidden-inspection.test.mjs` are updated with synthetic
reader/effect/guard cases but remain unexecuted. They are not React, Dexie,
browser, focus, access-lock or resource acceptance.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`, `system/FRONTEND_ARCHITECTURE.md`
and `system/USER_FLOWS.md` own current behavior; `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize status. No stored data, schema, package,
API, download/sync admission, mutation or deployment contract changed.
No tests/gates, services, browser or resource measurement ran.

## Conversation TOC stale-read recovery — 2026-10-15

`execution/ux-audit-conversation-toc-stale-read-recovery-2026-10-15.md`
owns the pre-edit evidence, stale section-list feedback and query-only Retry
boundary.
`scripts/ux/conversation-toc-stale-read-recovery.test.mjs` is authored and
unexecuted source/structure coverage; it is not React, API, navigation,
browser or screen-reader evidence.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`,
`../PROJECT_STATE.md`, `index.md` and `testing.md` summarize the current
behavior. Heading parsing, block/DOM anchors, navigation, canonical data,
Share URL, offline package and API contracts are unchanged. No validation ran.

## Conversation index read recovery — 2026-10-15

`execution/ux-audit-conversation-index-read-recovery-2026-10-15.md`
owns the pre-edit evidence, interactive jump/page failure finding and
same-intent local Retry boundary.
`scripts/ux/conversation-index-read-recovery.test.mjs` is authored and
unexecuted source/structure coverage; it is not React, API, navigation,
browser or screen-reader evidence.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`,
`../PROJECT_STATE.md`, `index.md` and `testing.md` summarize the current
behavior. Index offset/limit, navigation, DOM-anchor, canonical data, Share
URL, offline package and API contracts are unchanged. No validation ran.

## Conversation-files capability read — 2026-10-15

`execution/ux-audit-conversation-files-capability-read-2026-10-15.md`
owns the pre-edit evidence, unknown-capability upload gate and local
capability-only Retry boundary.
`scripts/ux/conversation-files-capability-read.test.mjs` is authored and
unexecuted source/structure coverage; it is not API, React, browser or
upload-protocol evidence.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`,
`../PROJECT_STATE.md`, `index.md` and `testing.md` summarize the current
behavior. Attachment session/item/finalize, permission, canonical data and
API contracts are unchanged. No validation ran.

## Offline export attachment-count read — 2026-10-15

`execution/ux-audit-offline-export-attachment-count-read-2026-10-15.md`
owns the pre-edit false-empty evidence, separate loading/success/error display and
status-only local Retry boundary.
`scripts/ux/offline-export-attachment-count-read.test.mjs` is authored and
unexecuted source/structure coverage; it is not Dexie, React, browser or export
artifact evidence.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`,
`../PROJECT_STATE.md`, `index.md` and `testing.md` summarize the current behavior.
Export options, attachment selection, offline package compatibility, Blob lifecycle
and API/worker contracts are unchanged. No validation ran.

## Import commit status recovery — 2026-10-15

`execution/ux-audit-import-status-recovery-2026-10-15.md` owns the source
evidence, terminal-state cleanup, explicit task retry and read-only status
refetch boundary. The implementation record is complete; runtime/browser
acceptance is not implied.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`, `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize the behavior. API, worker, database,
idempotency, parser, migration and task-center contracts are unchanged. No
validation ran.

## Inline attachment locale feedback — 2026-10-15

`execution/ux-audit-inline-attachment-locale-2026-10-15.md` owns the pre-edit
evidence, hardcoded-Chinese finding and locale-only display boundary.
`scripts/ux/inline-attachment-locale.test.mjs` is authored and unexecuted
source/structure coverage; it is not React, locale-switch, browser or
screen-reader evidence.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`, `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize the behavior. Attachment access, render,
cache, download, Viewer, Reader/Share anchor and API contracts are unchanged.
No validation ran.

## Source editor attachment-picker read recovery — 2026-10-15

`execution/ux-audit-source-editor-attachment-picker-read-recovery-2026-10-15.md`
owns the pre-edit evidence, false-empty-state finding, stale-row notice and
read-only Retry boundary.
`scripts/ux/source-editor-attachment-picker-read-recovery.test.mjs` is authored
and unexecuted source/structure coverage; it is not attachment API, Query,
React or browser evidence.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`, `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize the behavior. Upload/finalization,
attachment cache, editor, permission and API contracts are unchanged. No
validation ran.

## Adaptive import-session restore — 2026-10-15

`execution/ux-audit-import-session-restore-recovery-2026-10-15.md` owns the
pre-edit evidence, retained sessionStorage pointer, explicit restore state and
read-only Retry boundary.
`scripts/ux/import-session-restore-recovery.test.mjs` is authored and
unexecuted source/structure coverage; it is not sessionStorage, API, React or
browser evidence.

`system/FRONTEND_ARCHITECTURE.md`, `system/USER_FLOWS.md`,
`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`, `../PROJECT_STATE.md`, `index.md`
and `testing.md` summarize the current behavior. Import API, worker, canonical
data, package, Dexie and deployment contracts are unchanged. No validation ran.

## Offline library download status read — 2026-10-15

`execution/ux-audit-offline-library-download-status-read-2026-10-15.md` owns
the pre-edit evidence, subscription-error copy, stale-progress retirement and
status-only Retry boundary.
`scripts/ux/offline-library-download-status-read.test.mjs` is authored and
unexecuted source/structure coverage; it is not liveQuery or browser evidence.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`,
`system/FRONTEND_ARCHITECTURE.md`, `../PROJECT_STATE.md`, `index.md` and
`testing.md` summarize the current boundary. Download records, worker,
cancellation/retry semantics, packages, Dexie and API contracts are unchanged.
No validation or resource measurement occurred.

## Offline library local read state — 2026-10-15

`execution/ux-audit-offline-library-local-read-state-2026-10-15.md` owns the
pre-edit evidence, local-list/search-state distinction, guarded empty state,
retained refresh view and local-only Retry boundary.
`scripts/ux/offline-library-local-read-state.test.mjs` is authored and
unexecuted source/structure coverage; it is not runtime evidence.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` and
`system/FRONTEND_ARCHITECTURE.md` own current behavior; `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize it. No package, Dexie, API, schema,
search corpus, mutation or deployment contract change. No tests/gates,
services, product browser or resource measurement ran.

## Sync-center tab-owned local reads — 2026-10-15

`execution/ux-audit-sync-center-tab-read-scope-2026-10-15.md` owns the
pre-edit source evidence, visible-tab query ownership, bounded failure
existence checks and limits.
`scripts/ux/sync-center-tab-read-scope.test.mjs` contains an authored,
unexecuted extraction of the actual `liveQuery` reader with synthetic chainable
Dexie adapters; it does not establish runtime acceptance.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`,
`system/FRONTEND_ARCHITECTURE.md`, `../PROJECT_STATE.md`, `index.md` and
`testing.md` summarize the current boundary. No storage/package/API/schema,
offline format, mutation, dependency or deployment change. No validation or
resource measurement occurred.

## Sync-center scoped local read states — 2026-10-15

`execution/ux-audit-sync-center-read-states-2026-10-15.md` owns the pre-edit
source binding, unread/error/empty and result-ownership findings, finite scoped
read state, local-only Retry and inspection-failure fencing.
It extends `scripts/ux/sync-center-hidden-inspection.test.mjs` with authored,
unexecuted effect/view-expression/Retry and JSX-guard checks. Captured inner
Dexie reads and adapted setters do not establish React or browser acceptance.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` and
`system/FRONTEND_ARCHITECTURE.md` own current read-state boundaries;
`../PROJECT_STATE.md`, `index.md` and `testing.md` summarize status. Existing
action feedback, download/catalog policy, preference status, stored records,
packages and deployment are not redefined. No validation/gate/performance
acceptance occurred. That batch left aggregate read failures coupled; the
partial-local-read follow-up above now owns their isolation.

## Sync-center hidden resource inspection — 2026-10-15

`execution/ux-audit-sync-center-hidden-inspection-2026-10-15.md` owns the
pre-edit source binding, visible-copy inspection restriction, replacement-subview
subscription lifetime and acceptance limits.
`scripts/ux/sync-center-hidden-inspection.test.mjs` contains authored,
unexecuted extracted-effect/controlled-emission checks; the inner Dexie read,
React transitions and real Cache Storage are not exercised.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` and
`system/FRONTEND_ARCHITECTURE.md` own the current local-read boundaries;
`../PROJECT_STATE.md`, `index.md` and `testing.md` summarize status. No API,
schema, package, cache-validation policy, background-manager or deployment
change. No runtime/gate or CPU/RSS acceptance occurred.

## Offline continuation read states — 2026-10-15

`execution/ux-audit-offline-continuation-read-states-2026-10-15.md` owns pre-edit
source bindings, state/retry findings, null missing-record results, captured
database/access fencing and all acceptance limits.
`scripts/ux/offline-continuation-read-states.test.mjs` contains authored,
unexecuted compiled-panel/child-element and bounded installed QueryClient/
Observer cases. DB, hooks and access helpers are controlled adapters.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` owns current offline read semantics;
`system/FRONTEND_ARCHITECTURE.md`, `../PROJECT_STATE.md`, `index.md` and
`testing.md` summarize them. No renderer, navigation contract, stored byte,
format, migration, dependency, API or deployment change. No test/gate, browser,
storage lifecycle, focus, service or performance acceptance occurred.

## Offline attachment query scheduling — 2026-10-15

`execution/ux-audit-offline-attachment-query-policy-2026-10-15.md` owns pre-edit
bindings, four local attachment query repairs, preserved owner/Share/admin
defaults and sampled direct annotation/notebook/offline-continuation precedents.
`scripts/ux/offline-attachment-query-policy.test.mjs` contains authored,
unexecuted extracted-option/installed QueryClient/Observer regressions.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` owns the local-only scheduling
contract; `system/FRONTEND_ARCHITECTURE.md`, `../PROJECT_STATE.md`, `index.md`
and `testing.md` summarize it. No lifetime, verified-cache helper, Object URL
cleanup, API, format, schema or dependency change. No tests/gates, browser,
service, CI, deployment or resource acceptance occurred.

## Offline Reader query scheduling — 2026-10-15

`execution/ux-audit-offline-reader-query-policy-2026-10-15.md` owns the pre-edit
source finding/bindings, local-only query/prefetch policy, four navigation
placements, inherited remote/Share defaults and acceptance limits.
`scripts/ux/offline-reader-query-policy.test.mjs` owns the option/component
adapter, installed QueryClient/Observer and static JSX coverage; on 2026-10-16
the focused regression passed **10/10**.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` owns the current scheduling boundary;
`system/FRONTEND_ARCHITECTURE.md`, `../PROJECT_STATE.md`, `index.md` and
`testing.md` summarize it. Targeted ESLint, nonincremental Web typecheck and
diff whitespace passed; no query-key, range, migration, storage format,
dependency, API or deployment change. Mounted browser/offline-device and
performance acceptance remain open. Utility query owners are outside this
report; attachment scheduling has its own follow-up above.

## Offline search readiness and explicit retry — 2026-10-15

`execution/ux-audit-offline-search-readiness-2026-10-15.md` owns pre-edit bridge/
query-policy findings, source bindings, the current-Worker/access init guard,
one-shot Reader-to-Library rebuild wiring and all verification limits.
`scripts/ux/offline-search-readiness.test.mjs` and
`scripts/ux/offline-search-retry.test.mjs` own the explicit bridge/component
adapters and static wiring checks; the 2026-10-16 continuation ran **19/19**
cases successfully.

`system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` owns the readiness/retry semantics;
`system/FRONTEND_ARCHITECTURE.md`, `../PROJECT_STATE.md`, `index.md` and
`testing.md` summarize the source-only follow-up and its retained evidence.
No package/Dexie version, API, schema, dependency, global query policy or
deployment change. Service-free tests/gates passed, but product browser,
Worker/IndexedDB and performance acceptance did not occur. The separate
Reader-query report above covers core local reads, not this search-specific
option.

## Sidebar quick-search selection — 2026-10-15

`execution/ux-audit-sidebar-search-selection-2026-10-15.md` owns the pre-edit
source finding, source binding, local full-search precedent and identity-based
selection repair. On 2026-10-16,
`scripts/ux/sidebar-search-selection.test.mjs` passed **12/12** with explicit
hook/query/timer/router adapters; targeted Web ESLint, nonincremental typecheck
and diff whitespace also passed.

`system/FRONTEND_ARCHITECTURE.md` records the quick-search identity/default/
missing-target behavior; `../PROJECT_STATE.md`, `index.md` and `testing.md`
summarize status. The adapter is not mounted React or browser acceptance. No
API, URL, package, schema, dependency or deployment change; no service, build,
full API/PWA suite, commit, CI or deployment ran.

## ChatGPT rich-text fallback and resumed gates — 2026-10-15

`execution/ux-audit-chatgpt-rich-text-2026-10-15.md` owns the pre-edit findings,
official in-app-browser research limits, bounded display-only implementation and
27 focused SSR checks. Its `-evidence/` directory retains failed baselines,
intermediate harness failures, final 106-case selected Node run, five passing
pure API checks/one excluded external fixture, the 2026-10-15 continuation
outputs, lint and nonincremental types.
`execution/ux-audit-resumed-source-gates-2026-10-15.md` owns the four pre-existing
type errors, three invalid directives, minimal repairs and stale-fixture review.

`system/AI_RICH_MARKDOWN_CONTRACT.md` owns current v5 semantics, bounds and source
offset caveats; `system/FRONTEND_ARCHITECTURE.md`, `../PROJECT_STATE.md`,
`index.md` and `testing.md` summarize and link those facts. No API/schema,
dependency, deployment or persistent offline contract changes. No product browser,
build, CI, deployment or CPU/RSS acceptance; other source-only batches remain
unaccepted except for the specifically exercised local checks.

## Project drag notice lifecycle — 2026-10-15

`execution/ux-audit-project-drag-notice-lifecycle-2026-10-15.md` owns the
source-backed repair that gives project-sidebar drag feedback one cancellable
timer, preventing an older notice callback from clearing a newer notice.
Existing copy, duration, placement, drag mutation, optimistic update and
rollback semantics are unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Attachment panel refresh state — 2026-10-15

`execution/ux-audit-attachment-panel-refresh-state-2026-10-15.md` owns the
source-backed repair that keeps online attachment preview/detail surfaces and
selection IDs aligned with the latest file-list query. Existing attachment
requests, viewer sessions, permissions, upload protocol and resource budgets
are unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Inline attachment asset state — 2026-10-15

`execution/ux-audit-inline-attachment-asset-state-2026-10-15.md` owns the
source-backed repair that scopes inline attachment failure state, image ratios
and short text preview refreshes to the current attachment asset. Existing
lazy loading, request cancellation, permissions, cache, layout and resource
budgets are unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Attachment thumbnail asset state — 2026-10-14

`execution/ux-audit-attachment-thumbnail-asset-state-2026-10-14.md` owns the
source-backed repair that resets thumbnail failure state when an attachment
asset changes under the same attachment ID. Existing lazy loading, query,
permission, Blob URL and resource-budget contracts are unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Attachment viewer session state — 2026-10-14

`execution/ux-audit-attachment-viewer-session-state-2026-10-14.md` owns the
source-backed repair that gives each attachment-viewer open a fresh local
session boundary and remounts renderer state when an attachment asset changes.
Existing navigation, mode controls, download, permission, PDF and resource
contracts are unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Complex attachment view state — 2026-10-14

`execution/ux-audit-complex-attachment-view-state-2026-10-14.md` owns the
source-backed repair that resets spreadsheet tabs, presentation slides and
archive paths when the attachment asset identity changes. Parser, Worker,
download, permission and resource-budget contracts are unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Inline attachment preview stale content — 2026-10-14

`execution/ux-audit-inline-attachment-preview-stale-content-2026-10-14.md`
owns the source-backed repair that clears embedded text/Markdown/JSON/table
content when a new attachment Range read begins, preventing an older
attachment's text from remaining visible through a load or failure. Range
limits, cancellation, rendering, download and full-viewer contracts are
unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Reading position conversation switch — 2026-10-14

`execution/ux-audit-reading-position-conversation-switch-2026-10-14.md` owns
the source-backed repair that fences Reader reading-position status by
conversation visit. Switching conversations clears the previous view and
prevents old live-query, conflict-resolution, locating and retry callbacks from
publishing into the new conversation. Quiet autosave, sync-center detail,
offline storage and server contracts are unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Offline library refresh race — 2026-10-14

`execution/ux-audit-offline-library-refresh-race-2026-10-14.md` owns the
source-backed repair that serializes local-library reloads, coalesces queued
reloads to the latest request and fences stale/unmounted state writes around
IndexedDB reads and search-worker initialization. Offline package versions,
selection, download, deletion, search-content and worker runtime contracts are
unchanged.

No service, browser, validation, commit, CI or deployment was run per user
direction.

## Registration availability race — 2026-10-14

`execution/ux-audit-registration-availability-race-2026-10-14.md` owns the
source-backed repair that gives `/register` setup/session availability checks a
single latest-request lifecycle. Older retries and unmounted responses no
longer overwrite the current registration mode or error state; redirect,
invitation, registration-submit and API contracts are unchanged.

No service, login, validation, commit, CI or deployment was run per user
direction.

## Admin access independent reads — 2026-10-14

`execution/ux-audit-admin-access-independent-reads-2026-10-14.md` owns the
source-backed repair that settles administrator access overview, user,
invitation and profile reads independently, retains successful/previous data,
avoids false empty states and gates user mutations until identity is known.
`system/USER_FLOWS.md` owns the partial-read contract; `PROJECT_STATE.md` and
`index.md` link the checkpoint. Existing request, permission, write, API,
database, migration and deployment contracts are unchanged. No service, login,
validation, commit, CI or deployment was run per user direction.

## Admin access error copy — 2026-10-14

`execution/ux-audit-admin-access-error-copy-2026-10-14.md` owns the
source-backed repair that maps administrator access-panel connection,
authorization, conflict, validation, rate-limit, service and unknown failures
to stable bilingual guidance without exposing server `detail` text.
`system/USER_FLOWS.md` owns the user-facing recovery contract; `PROJECT_STATE.md`
and `index.md` link the checkpoint. Existing request, permission, confirmation,

one-time-link, API, database, migration and deployment contracts are unchanged.
No service, login, validation, commit, CI or deployment was run per user
direction.

## Admin Skill settings error recovery — 2026-10-15

`execution/ux-audit-admin-skill-settings-error-recovery-2026-10-15.md` owns the
pre-edit evidence and source-only repair for administrator system-Skill default
unification and built-in restoration. `apps/web/components/admin-skill-settings.tsx`
keeps confirmed writes separate from list-refresh failures, maps bounded
`AdminRequestError` states to bilingual recovery copy, and never renders server
`detail` or unknown exception text. It does not change the API, permissions,
confirmation, Skill content or cache contracts; browser and production
acceptance remain pending.

## System archive callback and limit recovery — 2026-10-15

`execution/ux-audit-system-archive-scope-2026-10-15.md` owns the pre-edit
evidence and source-only repair for `apps/web/components/system-backup-panel.tsx`.
System backup, upload, restore, retry and refresh callbacks now require the
mounted authentication generation; delayed destructive confirmations and
deferred focus are rechecked. Upload-limit copy distinguishes loading, offline
and failed reads. System archive v4/v5, ownership mapping, `.cr`, request/cache
keys and server-task behavior remain unchanged. Only diff whitespace was checked;
browser, service, test, build, CI and production acceptance remain pending.

## Attachment image lazy loading — 2026-10-14

`execution/ux-audit-attachment-image-lazy-loading-2026-10-14.md` owns the
source-backed repair that limits multi-image overview queries to items near
the viewport and disables inactive bottom-thumbnail prefetching. Existing
online/offline query keys, retry, Blob URL release, navigation, zoom,
download and permission contracts are unchanged.

No service, login, validation, commit, CI or deployment was run per user
direction.

## Login auth read duplication — 2026-10-14

`execution/ux-audit-login-auth-read-duplication-2026-10-14.md` owns the
source-backed repair that separates local sign-out-cleanup detection from
server authentication reads. The login page reads setup/session once after a
clear local cleanup state, and reads them once again only after a pending
cleanup is completed. Redirect, reauthentication, password-reset availability,
login and API contracts are unchanged.

No service, login, validation, commit, CI or deployment was run per user
direction.

## Offline library navigation reload — 2026-10-14

`execution/ux-audit-offline-library-navigation-reload-2026-10-14.md` owns the
source-backed repair that separates initial conversation selection from the
offline library refresh. Selecting or opening a conversation no longer changes
the refresh callback identity and therefore no longer rebuilds the full local
search input and worker; download completion, deletion and explicit retry still
refresh the library. No offline package, search-content or selection semantics
were changed.

No service, login, validation, commit, CI or deployment was run per user
direction.

## Mermaid error copy — 2026-10-14

`execution/ux-audit-mermaid-error-copy-2026-10-14.md` owns the source-backed
Reader repair that keeps Mermaid parser and dynamic-loading exception text out
of rendered conversation content while retaining the source fallback.
`system/USER_FLOWS.md` owns the user-facing fallback contract; `PROJECT_STATE.md`
and `index.md` link the checkpoint. Theme, security, performance-probe,
request, dependency, API, database, migration and deployment contracts are
unchanged. No service, login, validation, commit, CI or deployment was run per
user direction.

## Offline sync failure guidance — 2026-10-14

`execution/ux-audit-offline-sync-failure-guidance-2026-10-14.md` owns the
source-backed repair that maps offline outbox `NETWORK`, `AUTH`, `INVALID` and
unknown failures to stable bilingual recovery guidance in the Offline & sync
center. `system/USER_FLOWS.md` owns the user-facing retention and recovery
contract; `PROJECT_STATE.md` and `index.md` link the checkpoint. Existing
outbox, conflict, retry, request, API, database, migration, offline-package and
deployment contracts are unchanged. No service, login, validation, commit, CI or
deployment was run per user direction.

## Scoped offline cleanup sync — 2026-10-14

`execution/ux-audit-scoped-offline-cleanup-sync-2026-10-14.md` owns the
source-backed repair that keeps single-conversation offline cleanup from
submitting or resetting other conversations' annotation, notebook and
reading-position outbox records. `system/USER_FLOWS.md` owns the user-facing
scope contract; `PROJECT_STATE.md` and `index.md` link the checkpoint.
No API, database, migration, offline-package or deployment contract changed.
No service, login, validation, commit, CI or deployment was run per user
direction.

## Message version recovery — 2026-10-14

`execution/ux-audit-message-version-recovery-2026-10-14.md` owns the
source-backed repair for message version selection/deletion recovery, shared
desktop/mobile ownership, stale-head checks and derived-task read failures.
`system/USER_FLOWS.md` owns the current user-facing recovery behavior;
`PROJECT_STATE.md` and `index.md` link the checkpoint. Existing version,
reader-anchor, API route, authentication and deployment contracts are
unchanged. The source regression draft is intentionally unexecuted; no
service, login, validation, commit, CI or deployment was run.

## Shared confirmation lifecycle — 2026-10-14

`execution/ux-audit-interaction-confirmation-lifecycle-2026-10-14.md` owns
pre-edit source evidence and the first-pending-wins/token/scope lifecycle contract.
`system/USER_FLOWS.md` owns current cancellation behavior and caller-scope limits;
`PROJECT_STATE.md` and `index.md` link the local checkpoint. Existing API,
authentication, draft and deployment contracts are unchanged. New callback
regressions use the compiled provider with controlled hooks and scope/focus
doubles; they have not been executed and are not browser evidence. No service,
login, validation, commit, CI or deployment was run.

## Conversation deletion admission — 2026-10-14

`execution/ux-audit-conversation-delete-admission-2026-10-14.md` records the
pre-edit source evidence, immutable-request recovery contract and local repair.
`api-reference.md` owns the new account-scoped receipt GET, ordered payload
binding and all-status replay; `system/USER_FLOWS.md` owns user-triggered checks,
explicit original-key retries and in-memory/browser-lifecycle boundaries.
`PROJECT_STATE.md` and `index.md` link the source-only checkpoint. No migration,
retention/worker policy or deployment change was made. Newly written API,
PostgreSQL and browser regressions have not been executed; no service, login,
validation, commit, CI or deployment was run.

## Content-cleanup error copy — 2026-10-14

`execution/ux-audit-cleanup-error-copy-2026-10-14.md` records the source-backed
repair for cleanup scan admission and FAILED/STALE feedback. Known scope,
permission, rule, task and version cases use stable bilingual recovery copy;
unknown scan failures state that content is unchanged and retain the existing
rescan path. Scan, polling, deletion and data contracts are unchanged. No
service, login, automated validation, CI or deployment was run per user direction.

## Adaptive import error recovery — 2026-10-14

`execution/ux-audit-adaptive-import-error-recovery-2026-10-14.md` records the
source-backed repair for adaptive import operation errors. API status and safe
error codes now reach a shared bilingual presenter; known failures are
classified, validation copy is retained, and unclassified write outcomes are
marked unconfirmed. No runtime, automated verification, CI or deployment was
performed per user direction.

## Import format settings recovery copy — 2026-10-14

`execution/ux-audit-import-format-error-recovery-2026-10-14.md` records the
source-backed repair for raw API/transport exceptions in learned-format list,
revision and personal-update feedback. Status-aware bilingual messages preserve
read retry controls and the existing name draft; an unconfirmed write directs the
user to check current state before retrying. No runtime, automated verification,
CI or deployment was performed per user direction.

## Account-security error copy — 2026-10-14

`execution/ux-audit-account-security-error-copy-2026-10-14.md` records the
source-backed audit and local-only repair for account sign-out and password-change
feedback. Preference persistence and local pending-state reads are distinguished
from authentication requests; raw errors are replaced with status-aware bilingual
copy, including a no-blind-resubmit message for unknown password outcomes. The
existing pending-change review remains. No service, login, test, lint, typecheck,
build, CI or deployment was run per user direction; user verification is pending.

## Email-change panel lifecycle — 2026-10-15

`execution/ux-audit-email-change-panel-lifecycle-2026-10-15.md` owns the
source-only repair for `apps/web/components/email-change-panel.tsx`. Email-change
reads, send/cancel results and profile refresh callbacks are fenced by mount,
authentication generation and operation sequence; delayed cancel/close
confirmations are rechecked. Unknown network/5xx write outcomes require a
read-only status refresh before retry, while input and pending state remain.
Email grants, expiry, resend replacement, cancellation API, SMTP and session
contracts are unchanged. Only diff whitespace was checked; browser, service,
tests, build, CI and production acceptance remain pending.

## Email-change confirmation lifecycle — 2026-10-15

`execution/ux-audit-email-change-confirmation-lifecycle-2026-10-15.md` owns the
source-only repair for `apps/web/features/auth/email-change-confirmation.tsx`.
Concurrent checks are rejected; preview, confirmation and lost-response session
reads are fenced by mount, authentication generation, operation sequence and the
current URL token. Recovery success still requires the previously previewed user
UUID and target address. Grant, session, fragment URL and confirmation semantics
are unchanged. Only diff whitespace was checked; browser, service, tests, build,
CI and production acceptance remain pending.

## Preferences capability read lifecycle — 2026-10-15

`execution/ux-audit-preferences-capability-read-lifecycle-2026-10-15.md` owns the
source-only repair for `apps/web/components/preferences-panel.tsx`. The account
capability read that controls Administration navigation is fenced by mount,
authentication generation, latest request sequence and an abort signal. Retry
responses cannot restore a stale role, and unconfirmed admin controls remain
hidden while reading. Personal settings, backend role checks, permissions and
the capability-change event key are unchanged. Only diff whitespace was checked;
browser, service, tests, build, CI and production acceptance remain pending.

## Support Requests capability read lifecycle — 2026-10-15

`execution/ux-audit-support-capability-read-lifecycle-2026-10-15.md` owns the
source-only repair for the capability bootstrap in
`apps/web/components/support-requests-panel.tsx`. The account-capability read
and offline cached-role fallback are fenced by mount, authentication generation,
latest retry sequence and an abort signal; retry clears unconfirmed role and
capability state, so stale responses cannot switch inbox mode or expose the
wrong request surface. Offline access checks, cached fallback, request/draft/API
contracts and support permissions are unchanged. Only diff whitespace was
checked; browser, service, tests, build, CI and production acceptance remain
pending.

## Conversation split workspace lifecycle — 2026-10-15

`execution/ux-audit-conversation-split-lifecycle-2026-10-15.md` owns the
source-only repair for `apps/web/features/editing/conversation-split-workspace.tsx`.
The full dialogue-index read now has an in-place Retry and clears old rows and
selection before a replacement read. Load, preview and execute callbacks are
fenced by the current workspace and operation; pending preview/execute locks
the plan controls, and stale execute callbacks do not clear a newer Reader
selection. Split payloads, server validation, confirmed writes, generated links
and Reader contracts are unchanged. Only diff whitespace was checked; browser,
service, tests, build, CI and production acceptance remain pending.

## Project mutation error copy — 2026-10-14

`execution/ux-audit-project-mutation-error-copy-2026-10-14.md` records the
source-only repair that localizes project creation, settings save, conversation
move and project reorder failures. Name conflicts, access/not-found, concurrent
changes, rejected input and transient failures now use stable localized copy;
draft retention, optimistic rollback and refresh/retry behavior are unchanged.
No local validation, CI or deployment was run.

## Reader offline error copy — 2026-10-14

`execution/ux-audit-reader-offline-error-copy-2026-10-14.md` records the
source-only repair for canonical Reader conversation and initial-window failures.
Offline branches no longer expose local-copy, IndexedDB or adapter `Error.message`
values directly; they use stable localized recovery copy and preserve the existing
offline action policy, permissions, reading position and resource behavior. No
local validation, CI or deployment was run.

## Source editor error recovery — 2026-10-14

`execution/ux-audit-source-editor-error-recovery-2026-10-14.md` records the
source-only repair that keeps raw API, upload and cleanup exceptions out of the
Markdown editor's user-facing error panel. Save, close-attachment and latest-state
reload failures use stable localized recovery copy while preserving drafts and
conflict recovery. No API, database, migration, request, retry or resource policy
changed. No local validation, CI or deployment was run.

## Attachment viewer locale consistency — 2026-10-14

`execution/ux-audit-attachment-viewer-locale-2026-10-14.md` records the
source-only follow-up that localizes the viewer shell, common image/text/JSON/
media states and complex document/spreadsheet/presentation/archive states.
Retry, download and navigation names follow the current interface locale;
worker parse details are not exposed directly. Read, render, permission and
resource policies are unchanged. No local validation, CI or deployment was run.

## PDF viewer locale consistency — 2026-10-14

`execution/ux-audit-pdf-locale-2026-10-14.md` records the source-only repair for
PDF toolbar, page, zoom, thumbnail and local recovery labels. The repair only
branches presentation and accessibility copy by the current interface locale;
PDF.js rendering, virtualization, queueing and resource budgets are unchanged.
No local validation, CI or deployment was run per user direction.

## Personal archive callback ownership — 2026-10-14

`execution/ux-audit-personal-archive-scope-2026-10-14.md` and its evidence directory
own STATE-01/ERR-01/FBK-01 for retired personal-archive callbacks, delayed confirmation
guards and truthful upload-limit recovery. The 11-case baseline has ten failures;
the final 36 focused and full 926 script checks pass. The additional intermediate
retry-control failure is retained. Lint/nonincremental types pass; three browser
files discover 19, execute zero. Current flows describe metadata-only recovery and
unchanged accepted-task behavior. Its additive ledger preserves the task-status
predecessor; this batch changes no API/worker/schema, CI or production deployment.

## Task status recovery — 2026-10-14

`execution/ux-audit-task-status-recovery-2026-10-14.md` and its evidence directory
own ERR-TASK-01/FBK-TASK-01: query-array mutation after a failed final GET,
independent final-read Retry, and stale/unknown status feedback. The pre-edit
9-case probe failed eight; the final 22 checks and full 890-case suite pass.
Lint/nonincremental types pass; three browser files discover 24, execute zero.
Raw intermediate failure logs remain alongside the final checkpoint. This batch
does not change API/worker/schema or polling budgets and has no new CI/deployment.

## Offline resource inspection and sharing closeout — 2026-10-14

`execution/ux-audit-offline-resource-check-2026-10-13.md` and its adjacent evidence
directory own the pre-edit 5-failure baseline, scoped inspection/retry repair,
868 passing Node checks, lint/types and 26 discovered/unexecuted browser cases.
The share report below now records the corrected transient-error policy and
truthful terminal feedback, with actual QueryObserver coverage. The user asked
to continue without login; local browser connection refusal remains explicit.
These local changes have no new CI or deployment. Earlier ledgers are unchanged.

## Offline files and Reader share-panel retries — 2026-10-14

`execution/ux-audit-offline-files-retry-2026-10-14.md` records the offline
conversation-files panel's local read retry. The sibling
`execution/ux-audit-share-panel-read-recovery-2026-10-14.md` records the
Reader share-list error message and cache-preserving local retry. The share
finding is separate from Settings → My shares. Per user direction, neither
change has local runtime/test/build, CI or deployment verification.

`execution/ux-audit-shared-reader-initial-recovery-2026-10-14.md` additionally
owns the public Share reader's missing initial-window error state, safe retry
copy, and position preservation across transient or password-gated reads.
This source-only repair is also unverified and unpublished.

`execution/ux-audit-share-recovery-locale-2026-10-14.md` records the follow-up
that makes public Share loading and recovery copy follow the Share locale, with
the visitor locale used before the Share payload is available. It also covers
localized password gating and stable unlock-failure feedback. No local checks,
CI or deployment were run.

## My shares transient reads — 2026-10-13

`execution/ux-audit-share-transient-read-2026-10-13.md` owns the source-backed
ordinary-user recovery review for the settings share list. It records the
bounded two-retry read repair, retained-list status, updated share E2E contract,
and the unavailable local-browser boundary; local scripts/lint/typecheck pass but
the batch has not entered CI or deployment.

## Context package upload recovery — 2026-10-13

`execution/ux-audit-context-upload-recovery-2026-10-13.md` owns the read-only
production diagnosis and local repair for large `.context.zip` updates: the
package was accepted and committed while transient Docker DNS `EAI_AGAIN`
failures affected Web-to-API status reads. It records bounded React Query
retries, stale-data preservation, the transient-502 browser regression and the
boundary that this local repair has not entered CI or deployment.

## Notebook draft queue — 2026-10-13

`execution/ux-audit-notebook-draft-write-queue-2026-10-13.md` and its adjacent
pre-edit hashes/baseline result own PERF-NOTE-01: redundant serial draft writes
while storage is busy. The local repair retains one active plus one latest pending
snapshot and preserves version/error/save ordering. Its additive checkpoint binds
the three changed source/test files on top of the immutable predecessor; 848 Node
checks (78 focused), lint/types/bounded build pass, and 54 browser cases are discovered
but not executed. State, flows, testing and known issues separate this local batch
from accepted production 84988a2. The transient ENOSPC and later available-space
observations remain explicit; no cleanup or new CI/deployment is implied.

## Current release reconciliation — 2026-10-13

`execution/ATTACHMENT_DEPLOYMENT_2026-10-12.md` and
`evidence/attachment-release-2026-10-12.json` own accepted 84988a2/0050, exact
CI/image/screenshot identity, no-migration all-column data comparison and final
84988a2/30a0d32 current/rollback pointers. Two backups remain: 20261008T134403Z
and 20261012T143850Z. Entry, testing and deployment documents now point here.
The user-returned CI result ended the requested pause; the release cycle is
complete. Further local optimization is authorized, additional CI/deployment is not.

`execution/ux-audit-followup-2026-10-13.md` and its adjacent probe/evidence bind
the five annotations/table findings to accepted 84988a2 before product edits,
including closed-panel highlights, draft persistence and authentication ownership
constraints. They do not claim rendered or device-memory verification.
The same report now owns the five scoped local repairs and their additive
`local-verification.json` checkpoint; previous source/evidence ledgers stay intact.
`system/USER_FLOWS.md` describes the new local read/selection/table behavior;
`testing.md` separates 806 passing Node checks and 40 discovered browser cases
from the accepted production release. `system/KNOWN_ISSUES_AND_UNCERTAINTIES.md`
now points to that pending browser/visual boundary instead of an obsolete failed CI.

`execution/ux-audit-annotation-writes-2026-10-13.md` owns the next five write-recovery
findings and their pre-edit probe. Its `comment-checkpoint.json` is explicitly
intermediate: comment preservation and saved-notebook draft cleanup pass 46 focused
and 816 total Node checks plus lint/types; three write findings and browser/build
acceptance were still open at that intermediate checkpoint. The additive
`local-verification.json` now owns the complete local five-finding repair: 828
Node checks including 58 focused, lint/types/bounded build, and 48 discovered
browser cases with zero execution. The preceding 806/816-case ledgers remain
immutable. `system/USER_FLOWS.md`, `testing.md`, current state and known issues
describe this newer local behavior without extending production acceptance.

`execution/ux-audit-annotation-composition-2026-10-13.md` owns the next three
pre-edit findings and local creation/addition repairs. Its adjacent probe,
result, cleanup and temporary-evidence-loss records distinguish actual callbacks,
explicit doubles, resource failures and missing raw logs. New generated Node,
lint, types, discovery and build logs are retained in that repository evidence
directory. The additive checkpoint binds 137 sources: 136 inherited (two changed)
and one new browser file. It records 844 Node passes including 74 focused and
52 discovered/zero executed browser cases; old 806/816/828 ledgers remain intact.
Current flows, testing, state and known issues reflect these local-only behaviors
without extending production acceptance or authorizing another release.

`execution/ux-audit-notebook-editing-2026-10-13.md` audits the title field's
localized accessible name. Its pre-edit callback probe records two unconfirmed
race candidates rather than turning simulated-only paths into findings. The
English/Chinese component contract and affected browser locators now agree with
the field name. Its additive checkpoint inherits 137 source bindings, changes
five and preserves 132, with 845 Node passes, lint/types/build and 52 discovered/
zero executed browser cases. Screen-reader voice and browser behavior remain
unverified; no release authorization is implied.

## Entry reconciliation — 2026-10-08

| Path | Action / responsibility |
| --- | --- |
| `PROJECT_STATE.md` | Compressed to current source/production state, contracts, evidence limits and next action; no dated batch narration. |
| `docs/index.md` | Compact navigation to current references and release evidence; historical per-batch status is no longer repeated here. |
| `docs/archive/PROJECT_STATE-before-release-2026-10-08.md` | Preserves all 647 earlier entry lines as dated checkpoints, with rebased links; never a current instruction source. |
| `README.md` | Clarifies isolated user accounts versus an unimplemented collaborative workspace. |
| `docs/testing.md` / `docs/deployment.md` | Exact-source CI status and local/CI distinction; production instructions forbid King image builds and reflect built-in authentication. |
| `docs/system/KNOWN_ISSUES_AND_UNCERTAINTIES.md` | Current limitations above explicitly historical risk snapshots; old zero-debt claims do not substitute for current verification. |
| `docs/system/DEPLOYMENT_AND_ENVIRONMENT.md` / `docs/deployment.md` | Accepted 30a0d32/0050 production, loaded b45f049 rollback, two verified backups and Compose 2.27 compatibility; dated older inventories are historical. |
| `docs/evidence/optimization-release-2026-10-08.json` | Sanitized acceptance aggregate: exact CI/image identity, stopped-writer migration comparison, bounded live checks, HTTP smoke and finalized retention; not browser interaction evidence. |

The chronology below describes the ownership of dated records. Statements about
uncommitted work, pending tests or no release apply to their original checkpoint;
current acceptance belongs to Project State and the accumulated release record.
The 30a0d32 release is now accepted. Documentation-only closeout commits do not
replace its runtime source identity. Post-deployment audit work is a new phase.

## Record ownership chronology

`execution/ux-audit-context-drop-2026-10-12.md` owns eleventh-CI failure diagnosis,
the pre-edit 4/12 callback baseline, synchronous draft protection and 16 passing
scoped regressions. Adjacent evidence owns final CI facts and the additive source
checkpoint. It distinguishes the reproduced guard gap from the unknown original
browser scheduling sequence. No API/schema, rendering budget or deployment
change is implied. The attachment release record owns the next full CI; per the
user's 2026-10-12 instruction, pause after dispatch until they return the result.

`execution/CI_REGISTRY_SOURCE_2026-10-10.md` owns the tenth CI's pre-checkout
Docker Hub rate limit, its original job-log identities and verified official
ECR/Hub index/platform/config evidence. Adjacent evidence retains metadata and
the additive checkpoint without relabelling the previous run's product passes.
`testing.md`, `deployment.md` and `system/RELEASE_SAFETY_BASELINE.md` describe
immutable CI sources, unchanged defaults, all retained gates and the boundary
between metadata/static checks and exact-source container acceptance. The
attachment release record still owns final CI, screenshot, image and production
acceptance; no new deployment or migration is implied by this configuration fix.

`execution/ux-audit-archive-contract-2026-10-10.md` owns the ninth complete CI's
obsolete archived-project refresh assertion and its pre-edit source-only
reproduction. Adjacent evidence retains original ZIP provenance, all Web gate
counts and the additive local ledger. This test-only repair preserves five
deletion safety assertions, checks non-blocking refresh with four added callback/
QueryObserver cases and changes no product code. Source-only Playwright passes
18 cases and repository Node checks pass 730; neither is browser acceptance.
The attachment release record continues to own final CI, image and deployment
acceptance; the prior production source remains distinct.

`execution/ux-audit-upload-cleanup-2026-10-10.md` owns the eighth complete CI's
lost fixture-DELETE response, sanitized trace, inspected synthetic frame and
frozen helper probes. It distinguishes a successful intermediate poll/final
business assertion from terminal cleanup failure; PDF was not reached. No
socket-reset cause, production acceptance or subsequent product edit is inferred.
Its pre-edit evidence precedes the scoped test-helper repair. The additive local
ledger owns the 21/30 failing baseline, 30/30 repair and 726-case complete Node
run; it preserves previous checkpoints and product assertions. The connection
reset's cause remains unverified, and no readback result is invented for CI eight.

`execution/ux-audit-pdf-session-2026-10-10.md` owns the seventh complete CI's
pre-edit session-disposal and stale-geometry findings, frozen actual-source
probe, two inspected synthetic frames and exact run/artifact evidence. Its
additive ledger inherits all 115 source bindings with three expected changes.
The 48-case baseline has 41 passes/seven failures; expanded coverage passes
53 cases and all 25 repository-script suites pass 699 checks. It preserves the
intermediate numerical-assertion and private-library-API typecheck failures,
then records public-API/native alignment, successful lint/types/build and 149
discovered/zero locally executed browser cases. Contracts describe implementation;
the attachment release owner tracks complete CI and deployment, not this ledger.

`execution/ux-audit-pdf-release-2026-10-10.md` owns the sixth complete CI's
pre-edit page-indicator/retry-evidence findings, four inspected synthetic
screenshots, actual-source/Virtualizer probe and sanitized run/trace extract.
It explicitly separates seven PDF passes/six assertion failures from timeouts,
and the one-shot test-outage defect from a demonstrated product defect.
Its adjacent `local-verification.json` inherits 115 bindings (112 unchanged /
three expected source/test changes), preserving older ledgers and buildinfo.
The 37-pass/four-fail baseline becomes 41 passing focused cases; complete local
Node is 666 passing, lint/nonincremental types/one-worker build pass and 149
browser cases are discovered but not locally run. `testing.md` and the attachment/
PDF contracts document the numerical tolerance and evidence limits; the release
owner tracks the seventh complete run within the same authorized cycle.

`execution/ux-audit-followup-annotations-tables-2026-10-09.md` owns the next-batch,
pre-edit audit of partial/overlapping annotation reads, filtered bulk scope and
CSV fidelity/rendering budgets. Its adjacent exact-f4719c9 probe and JSON execute
committed callbacks/parsers with synthetic inputs and count React elements, not
browser DOM/CPU/RSS. Candidate product source stays frozen; no further release
authorization or implementation acceptance is implied.

`execution/ux-audit-attachment-release-2026-10-09.md` owns the fourth complete
CI's pre-edit mobile modal, Blob-CSP and ZIP-backed Office findings, separately
identified Worker-injection/teardown issues, and scoped repair acceptance plan.
Its adjacent `fourth-ci.json` retains original run/artifact identity and exact
failed/timed-out/unverified counts. Four actually reviewed synthetic screenshots
are adjacent; no CPU/RSS, accessibility or full visual acceptance is implied.
The attachment release record owns final API/settings totals and subsequent
same-cycle repair, not a new independent release authorization.
`system/CSP_ENFORCEMENT_CONTRACT.md` now separates current source policy from
historical Release H acceptance, documenting local Blob fetch without external
network/worker relaxation. `system/ATTACHMENT_RENDERER_CONTRACT.md` owns nested
mobile input/scroll/focus suspension, ZIP-backed Office refinement and diagnostic
Worker identity; their browser acceptance remains a separate release gate.
The adjacent `local-verification.json` binds 115 source/test files, comparing
105 unchanged / five expected changed files with the 110-file parent and adding
five bindings. It retains the 54-pass/17-fail baseline, 71-case repair, 659 complete
Node passes, lint/types/bounded build and 149 discovered/zero locally executed
browser cases. Prior checkpoints and unrelated buildinfo remain unchanged.

The same attachment audit's fifth-run section owns the newly observed transparent
returned-scrim defect. Adjacent `fifth-ci.json`, `fifth-mobile-return-trace.json`
and four inspected frames retain exact failed-run evidence. The additive
`return-layer-verification.json` owns the 36-pass/1-fail baseline, 37-case repair,
660 complete Node passes, lint/types/bounded build and unchanged 149-case
discovery with zero local browser executions. It inherits all 115 bindings,
accepting only three expected changes; the earlier ledger is not rewritten.
`testing.md` and the attachment contract distinguish this layer fix from actual
browser acceptance. The release owner tracks the sixth same-cycle complete CI.

`execution/ux-audit-mobile-release-2026-10-09.md` owns the second complete CI's
observed mobile header obstruction and pending-focus failure, the inferred
second-pointer cause, and the separately corrected archive test path. Its
adjacent `second-ci.json` remains the pre-edit checkpoint; the new local ledger
owns the 68-pass/13-fail baseline, 81-case repair, 622 integrated Node passes and
144 discovered/zero locally executed browser cases, bound to 110 source hashes.
`system/USER_FLOWS.md` owns the actual-header sizing and pending-pointer contract.
The release owner records final second-run API/settings totals and the next
same-cycle complete CI, without treating a local pass as image/deploy acceptance.
The same mobile audit now appends the third-run pre-edit checkpoint and explicitly
inferred gesture/readiness race. `third-ci.json` retains 99-pass/1-fail Web and
then-running settings state; `readiness-verification.json` owns final totals,
the E2E-only correction and its 110-file hash comparison. Three actually reviewed
same-source synthetic screenshots remain adjacent; they do not imply full visual
or mobile-placement acceptance. Older local/pre-edit ledgers are unchanged.

`execution/ux-audit-release-interaction-2026-10-09.md` owns the first complete
attachment-release CI's pending-placement dismissal finding and separately
identified test-path/setup corrections. Its adjacent evidence summary preserves
the failed run and original artifact identities, not a replacement passing ledger.
The attachment release record continues to own repair commits and deployment.

`execution/ux-audit-manual-markdown-2026-10-09.md` owns the source-fidelity finding,
26-case Node and 12-case API failure baselines, repair and block-projection limit.
`execution/ux-audit-attachment-reading-2026-10-09.md` owns the PDF/gallery/JSON/
unsupported and later Blob/worker/short-last-page findings, three distinct
baselines and the integrated local ledger. That ledger inherits the previous
72-file checkpoint without changing its hashes and records 601 Node, 103 SQLite
API, lint/types/build/head and 125 discovered/zero executed browser cases.
`system/ATTACHMENT_RENDERER_CONTRACT.md` owns current bounded-rendering and
recovery behavior, correcting old blanket Office/ZIP and 8 MiB text-read claims;
`system/PDFJS_MIGRATION_CONTRACT.md` distinguishes the unchanged engine from this
follow-up. `api-reference.md` owns exact-source validation; `testing.md` owns gate
placement and evidence limits. `execution/ATTACHMENT_READING_RELEASE_2026-10-09.md`
owns the one newly authorized exact-source CI/deployment cycle. Old dated records
are not rewritten as acceptance of these changes.

`execution/ux-audit-reader-navigation-readiness-2026-10-09.md` owns three pre-edit
findings, including the user's routine-autosave feedback request. Adjacent separate
baselines retain 10-pass/19-fail autosave and 11-pass/18-fail readiness results;
the new ledger owns 31/29 focused and 527 combined passes, 72 source/test hashes,
lint/typecheck/bounded build and 79 discovered, unexecuted browser cases.
`system/USER_FLOWS.md` owns quiet routine feedback, preserved exceptional recovery,
accepted-window readiness and explicit-navigation restore ownership. No saving
payload, database, API or migration change is implied. Prior ledgers remain
unchanged; browser/visual acceptance, new commits, CI and deployment remain excluded.

`execution/ux-audit-reader-initial-window-2026-10-09.md` owns two initial complete-
turn recovery findings, the 5-pass/19-fail baseline and separate extractor correction.
Its adjacent ledger owns 32 focused / 467 combined passing Node checks, 64 bound
source/test hashes, lint/typecheck/bounded build and 75 discovered, unexecuted browser
cases. `system/USER_FLOWS.md` owns same-query retry and current-window error scope.
Original turn/anchor and navigation/position algorithms remain unchanged. First-paint
readiness after alternate navigation was an unaccepted candidate at that checkpoint.
Prior ledgers remain historical; no API rerun, CI, commit or deployment is implied.

`execution/ux-audit-reader-detail-recovery-2026-10-09.md` owns the two pre-edit
detail-read findings, 5-pass/17-fail baseline, retained/error/access branches and
scoped retry/focus decisions. Its adjacent ledger binds 61 source/test hashes,
27 focused and 435 combined passing Node checks, lint/typecheck/bounded build and
69 discovered, unexecuted browser cases. `system/USER_FLOWS.md` owns current behavior;
current entries advance without rewriting earlier ledgers. API sources/tests are
unchanged and not rerun. No real DOM/scroll/focus, visual, CI or production acceptance
is implied; commits and deployment still require a new explicit user request.

`execution/ux-audit-reader-recent-2026-10-09.md` owns the four pre-edit recent-open
findings, 7-pass/17-fail baseline, full-detail/time-ordering decisions and owner/auth
boundaries. Its adjacent ledger owns 37 focused and 408 combined passing Node checks,
11 passing SQLite recent/position/sync contracts, final source hashes and 65 discovered,
unexecuted browser cases. `system/USER_FLOWS.md` owns mounted-visit behavior;
`api-reference.md` clarifies unchanged count/revision/summary contracts. Current
entries advanced to that checkpoint without rewriting placement or older evidence.
No browser, PostgreSQL concurrency, CI or production acceptance is implied.

`execution/ux-audit-conversation-placement-2026-10-09.md` owns five pre-edit
placement findings plus the later, separately recorded lost-focus finding.
Its adjacent evidence preserves the 3-pass/19-fail, 38-pass/6-fail and 58-pass/2-fail
baselines, harness corrections, 371-pass combined Node checkpoint, 18-pass SQLite
placement/project contract batch and exact checkpoint source hashes. The browser
file discovers 61 cases; none executed locally. `system/USER_FLOWS.md` owns the
list/sidebar request owner, explicit current-state check/retry, acknowledgement
publication and local lifecycle/focus boundaries. `api-reference.md` clarifies
the unchanged placement endpoint and ambiguous null GET summary. No historical
hash is rewritten, no prior API counts are added, and no CI/deployment is authorized.

`execution/ux-audit-conversation-metadata-2026-10-09.md` owns the five scoped
metadata findings delivered before edits, the 5-pass/15-fail baseline, separately
identified harness failure and local editor repair. Its adjacent ledger owns the
311-pass Node checkpoint, the separate 58-pass/5-fail recovery-edge baseline,
19-pass SQLite metadata/management batch, 45 source hashes at that checkpoint and 53 discovered,
unexecuted browser cases. `system/USER_FLOWS.md` owns the editor/current-value-check
behavior and its instance/concurrency limits; `api-reference.md` records unchanged
server clearing/Unicode/PATCH semantics. Current entries link this checkpoint
without rewriting previous source hashes or granting further CI/deployment.

`execution/ux-audit-project-archive-feedback-2026-10-09.md` owns the next scoped
project-archive feedback/admission review, delivered before application edits.
Its source findings distinguish slow invalidation from ordinary non-throwing GET
failures. Adjacent evidence preserves the 4-pass/16-fail baseline, 20-pass initial
repair and 43-pass expanded controller/menu checks. The final combined checkpoint
is 248 Node passes and 43 discovered, unexecuted browser cases. `system/USER_FLOWS.md`
owns sidebar-instance recovery, active/archive cache separation and explicit
result-check/retry behavior. This does not change older source hashes or authorize
additional CI/deployment.

`execution/ux-audit-sidebar-read-recovery-2026-10-09.md` owns three local-only
sidebar read/recovery findings, its separately identified test-harness setup
failure, 8-pass/33-fail baseline and 41-case repair. Its final evidence owns the
205-pass combined checkpoint and 37 discovered, unexecuted browser cases.
`system/USER_FLOWS.md` owns scoped read-only Retry, retained links, error/empty
distinctions and unchanged placement boundaries. The preceding archived-project
audit adds backend counter-evidence: active-project deletion was already rejected,
so its callback reproduction demonstrates a stale request, not successful deletion.
Its new `fixture-cleanup-baseline.json` records a distinct 1-pass/2-fail browser
helper check before correction. Historical source hashes and discovery-only
checkpoints remain intact. No new CI or deployment is authorized.

`execution/ux-audit-archived-project-recovery-2026-10-09.md` owns the local-only
archived-project read/restore/result audit and later current-selection guard.
Its adjacent evidence preserves 9-pass/21-fail, 33-pass/3-fail and 36-pass/4-fail
baselines, plus a separate 161-pass final Node checkpoint. It records 29 discovered,
unexecuted browser cases and unchanged earlier API hashes; 54/93/121-case snapshots
are not rewritten when shared files change. `system/USER_FLOWS.md` owns retained
rows, acknowledged results, explicit unknown-result checks and the post-confirmation
rendered-scope recheck. No browser, PostgreSQL, CI or deployment acceptance is implied.

`execution/ux-audit-conversation-list-recovery-2026-10-09.md` owns the local-only
active/archive list audit, its pre-edit 11-pass/17-fail baseline, the recorded
test-harness corrections and separate 121-case `local-verification.json`.
It does not rewrite the older 54/93-case merge evidence when shared source hashes
change. Browser discovery is 19 cases, none executed in this batch; seven backend
hashes still match the earlier 41-pass SQLite checkpoint. Current entries and
`system/USER_FLOWS.md` own retained-list/read-only retry and truthful empty-state
behavior. `system/PAGE_AND_ROUTE_MAP.md` corrects root scope to all active rows.
No CI or deployment authority is implied by this documentation update.

`execution/ux-audit-merge-admission-2026-10-09.md` owns the local-only merge
admission/recovery audit, exact-source failed baselines, later confirmed-close
inference correction, selection-independent re-entry and render-time callback
fencing. Its separate `reentry-verification.json` preserves the prior 54-case
checkpoint and records 93 Node passes at its own checkpoint, unchanged 41-case SQLite API
evidence, two skipped PostgreSQL cases and 13 discovered—but unexecuted in this
batch—browser cases. This is not browser or deployment acceptance. `api-reference.md`
owns owner/key/payload replay and read-only lookup; `system/USER_FLOWS.md` owns
explicit checking/retry, independent re-entry and permission/focus boundaries; `system/RETENTION_CONTRACT.md`
distinguishes receipt retention from Task Center visibility. Current entries
separate passing a12ce9e CI from accepted 30a0d32 production and local follow-ups.

`execution/ux-audit-project-recovery-2026-10-09.md` owns the next local-only
project settings/read recovery audit. It was written before application edits
and distinguishes source observations, synthetic/API reproductions and pending
browser acceptance. It is outside CI 37812290017 and carries no release authority.
Its local verification records 21 Node checks and a 20-case combined API batch;
`api-reference.md` owns explicit-null PATCH semantics and `system/USER_FLOWS.md`
owns dirty-field saves, confirmed acknowledgement and same-project read recovery.

`execution/ux-audit-post-release-recovery-2026-10-08.md` is the pre-fix follow-on
audit of six recovery/navigation defects, plus the later CI-observed optional
shell repair and singular-copy findings, recorded before those edits. Its
adjacent evidence retains the three-case synthetic baseline pinned to 30a0d32,
computed token contrast, eight reviewed 56930fe screenshots and sanitized failed
CI/trace facts. Synthetic checks are not browser acceptance.
`system/USER_FLOWS.md` owns shared Undo, identity-based selection and cached-read
recovery behavior; `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` owns same-revision
missing-only shell repair and canonical URL inventory; `testing.md` owns nine
passing new cases, nine synthetic shell regressions and the optional-only negative case. Current
state separates passing a12ce9e follow-up CI from accepted production and
records the user's boundary: this CI cycle has passed, with no further CI submission or
deployment without a new explicit request.

`execution/ux-audit-search-filter-race-2026-10-08.md` records the CI-observed
rapid-filter input-loss defect before repair, with the minimal synthetic page
snapshot in its adjacent evidence directory. It owns the scoped finding and
browser-history acceptance; the release record owns complete CI/deployment status.

`execution/OPTIMIZATION_RELEASE_2026-10-08.md` owns the recovered goal's newly
authorized commit/CI/deployment, exact-source release evidence and remaining
verification. PROJECT_STATE, index, deployment and testing distinguish this
authorization from historical local-only checkpoints, and the continuing local
Web-start rejection from isolated CI browser acceptance.

The release record also owns the failed first CI's dependency-audit evidence and
API result (1,181 passed / 3 skipped). `system/RELEASE_SAFETY_BASELINE.md` records
the current Next 16.3.8 / sharp 0.35.5 prerequisite; the existing audit exception
policy is unchanged. Current state distinguishes local patch verification from
the still-required exact-source release gates.

The same record and `testing.md` document settings CI's isolated port 65438 and
the corrected nested-review test navigation, preserving the failed-run counts,
authentication limits and synthetic-owner seed guards. No application change is
inferred from this test-infrastructure correction.

`execution/local-execution-policy-diagnosis-2026-10-08.md` records the read-only
policy/configuration/log investigation and corrects the unproven auto-review
attribution. Current state and testing link the verified scope: effective full
access / Never, 40 allow rules, no matching local rule or detailed rejection cause.
It records supported client troubleshooting without claiming a fix or test pass,
and the third resumed-turn revalidation that marked the goal blocked, not complete.
Its follow-up records the user's client restart, one unchanged-command rejection,
unchanged effective permissions and absence of detailed denial evidence. Current
state/testing reflect the newly resumed goal without claiming browser acceptance.

`execution/specified-chromium-preflight-2026-10-08.md` records explicit renewed
local-start authorization, the specified Chromium's actual launch/close, exact
16-case discovery and the continuing pre-process Web rejection. Its evidence
keeps executable preflight separate from zero executed application cases. Current
state/testing entries follow the user's specified executable, superseding the
earlier in-app-browser-only direction; all tests remain local only.

`execution/local-browser-acceptance-block-2026-10-08.md` records the latest
local-only direction, available in-app browser, renewed pre-process Web rejection
and blocked goal without a completion claim. PROJECT_STATE and testing link the
actual prerequisite; earlier missing-exact-confirmation descriptions are historical.

`execution/offline-task-recovery-2026-10-08.md` and its aggregate evidence record
the server-retry/device-download gap, existing-panel entry and 33 passing API
checks. Browser cases now target real device persistence but remain unexecuted.
PWA_OFFLINE_RESILIENCE_CONTRACT owns the flow; API reference/BACKEND_AND_API own
nullable target projection and authorization; deployment records compatibility
without a new migration or release. Testing and current-state entries distinguish
these focused checks from earlier full gates.
USER_FLOWS links the shared recovery entry; RETENTION_CONTRACT keeps historical
server task visibility separate from a recovered browser copy.

`execution/offline-error-guidance-2026-10-08.md` records the shared localized
failure contract, scoped retained-copy correction, backend/static checks and
explicitly pending browser scenarios. Its evidence JSON separates 16 discovered
cases from zero executions, the renewed startup rejection and stopped fixtures.

`execution/postgres-integration-2026-10-08.md` records 149 previously skipped cases
covered on real PostgreSQL, the initial migration-test setup failure and its
two-case rerun. Aggregate evidence separates runs and avoids double-counting.

`execution/api-integration-2026-10-08.md` records the completed API gate (1,020
passed, 153 skipped, zero failures/errors), skip boundaries, corrected task paths
and interrupted first run. Its evidence JSON lists every skipped case without
captured test bodies or host details; PostgreSQL/browser completion is not claimed.

`execution/offline-asset-integrity-2026-10-08.md` owns batch 31's worker corruption
baseline, 17 distinct passing tests, repaired-file recovery and chunk cancellation.
The PWA contract describes the new actual-byte verification during package copying.

`execution/offline-snapshot-consistency-2026-10-08.md` records batch 30's mixed
source baseline and final 19 API / 5 PostgreSQL passes, with aggregate evidence.
The PWA contract owns the current read-snapshot/publication-session distinction.

`execution/offline-revision-concurrency-2026-10-08.md` records batch 29's failed
lost-increment/deadlock reproductions and final 49 API / 12 PostgreSQL passes.
Its evidence JSON contains only aggregate test counts and case names. Browser
acceptance remains pending; the PWA contract describes the local repair.

`execution/cleanup-validation-work-2026-10-08.md` owns batch 28's repeated-work
baseline, local synthetic timings, final 85 distinct API / 11 PostgreSQL passes
and outstanding browser acceptance. Its evidence JSON retains measurements and
failed baselines separately. CONTENT_CLEANUP_CONTRACT defines operation-local
source/rule reuse and unchanged safety checks; testing and entry docs link here.
No migration or release claim; local head stays 0050 and production stays 0048.

`execution/cleanup-source-safety-2026-10-08.md` owns batch 27's reproduced
same-ID replacement and PostgreSQL overwrite defects, migration/initial-message
corrections and scoped API/PG evidence. CONTENT_CLEANUP_CONTRACT defines exact
source binding; backend/API references define 409 behavior. Deployment describes
new local head 0050, one-body-at-a-time backfill and rollback, separately from
production 0048. Browser acceptance remains pending; no release claim.

`execution/ux-audit-noise-selection-recovery-2026-10-08.md` owns batch 26's
source-backed selection-response findings, pending browser acceptance and the
automatic approval rejection of local Web startup. CONTENT_CLEANUP_CONTRACT
records the local unconfirmed-choice behavior with its pending-verification
status. Eight browser cases are added, not counted as passes. No release claim.

`execution/ux-audit-noise-scan-lifecycle-2026-10-08.md` owns batch 25's pre-edit
findings, cancellation/worker-failure baseline, fixture corrections, actual focus
race, disk interruptions and final 55 browser / 79 distinct API / 9 PostgreSQL
passes. Seven browser aggregate reports, the preparation interruption record,
API/PG summary and screenshot sets retain successful and failed evidence separately;
the final 79 images were reviewed. CONTENT_CLEANUP_CONTRACT owns cancellation and
execution-state projection; RETENTION_CONTRACT owns recent cancelled visibility.
API/backend/frontend/testing/design-system/entry documents are synchronized.
No new migration, commit, CI or deployment; all isolated test services stopped.

`execution/ux-audit-noise-dismissal-2026-10-07.md` owns batch 24's pre-edit
findings, two API baseline failures, first-run keyboard failures, browser auth/
screenshot environment corrections, and final 59 authenticated browser / 31 API /
7 PostgreSQL passes. Three browser aggregates, one API/PG summary and 15 initial /
89 final synthetic images retain evidence. CONTENT_CLEANUP_CONTRACT owns dismissal
and zero-result behavior; RETENTION_CONTRACT owns its recent-result visibility.
API/backend/frontend/testing/design-system/entry docs are synchronized. Completed
October 8 locally, no migration or release; production remains unchanged.

`execution/ux-audit-rescan-recovery-2026-10-07.md` owns batch 23's pre-edit source
findings, ENOSPC/rejected cleanup, mistaken API tests, OOM builds and the observed
browser cache failure. Final 35 browser / 24 API / 5 PostgreSQL checks passed;
two aggregate browser reports, an API/PG summary and 19 intermediate / 53 final
synthetic images retain evidence. CONTENT_CLEANUP_CONTRACT owns durable admission,
fresh revisit and old-choice navigation semantics. API/backend/frontend/testing/
deployment references cover new single local head 0049 and compatible rollback;
Project State distinguishes unchanged production 0048. No release claim.

`execution/ux-audit-rule-publication-2026-10-07.md` owns batch 22's pre-edit
audit, two API/two browser baseline failures, fixture/assertion corrections,
35 distinct passing browser cases (final affected 24 rerun), 27 API and 7 real
PostgreSQL passes. Four browser gate reports, one API/PG aggregate and 98 reviewed
synthetic images retain the evidence. Current publication/base/legacy semantics
belong to CONTENT_CLEANUP_CONTRACT; administration/API/frontend/testing references
link to it. No migration or release claim.

`execution/ux-audit-rule-edit-concurrency-2026-10-07.md` owns the twenty-first
pre-edit audit, name-overwrite/disabled-edit failure reproductions, final
51 browser / 18 API / 8 PostgreSQL passes, one targeted rerun and two reviewed
but unattributed proxy resets. Its directory keeps two browser reports, an API/PG
summary and 60 reviewed synthetic images. The cleanup contract owns personal
base-token/signature/lock semantics and legacy boundaries; API/frontend/testing
references follow it. No migration, release or full-suite completion claim.

`execution/ux-audit-noise-selection-scope-2026-10-07.md` owns the twentieth
pre-edit source audit, three first-run test-navigation failures/two unrun cases,
and final 45 browser / 40 API / 6 PostgreSQL passes. Its evidence directory keeps
two browser reports, one API/PG summary and 73 reviewed synthetic images. The
cleanup contract owns the optional read-only selection summary; API/frontend/
testing and the design system describe its use. No migration or release claim.

`execution/ux-audit-rule-actions-2026-10-07.md` owns the nineteenth pre-edit
audit, two confirmed-action baseline failures, history freshness failure,
TypeScript/OOM preparation failures and final 78 browser / 11 API / 6 PostgreSQL
passes. Its directory keeps three browser reports, one API/PG summary, two baseline
and 96 reviewed final synthetic images. The cleanup contract owns current-state
recovery and unchanged revision semantics; frontend/API/testing references and the
design system cover presentation. No backend/schema/release changes are implied.

`execution/ux-audit-global-scan-recovery-2026-10-07.md` owns the eighteenth
pre-edit audit, admission baseline failures, caught modal-focus defect, interrupted
environment run, stream-close diagnostic and final 67 browser / 9 API / 5 PostgreSQL
passes. Two single-case reruns are not extra distinct cases. Its evidence directory
keeps seven browser reports (the interrupted report retains its original running
status with the termination explained in the audit/summary), one API/PG summary,
one baseline and 74 reviewed final synthetic images. The cleanup contract owns
admission/receipt semantics; frontend/API/testing references and the design system
document UI recovery and modal focus. No new schema or release authority.

`execution/ux-audit-exception-recovery-2026-10-07.md` owns the seventeenth
pre-edit audit, scope/revocation baseline failures, disk/fixture/command preparation
errors, caught rule-return focus failure and final verification: 60 distinct
browser, 39 API and 6 PostgreSQL cases. Browser evidence is 59/60 followed by a
green affected 35-case rerun, not a single 60-pass gate. Seven browser summaries,
one API/PG summary, two baseline and 72 reviewed final synthetic images are kept
beside it. The cleanup contract owns additive response fields and recovery
semantics; frontend/API/testing references follow it. No schema or release change.

`execution/ux-audit-rule-learning-recovery-2026-10-07.md` owns the sixteenth
pre-edit audit, slow post-save read/stale comparison reproductions, fixture
failures and final 49 browser / 11 API / 6 PostgreSQL passes. Its directory keeps
four browser summaries, one API/PG summary, two baseline and 57 reviewed final
synthetic images. `system/CONTENT_CLEANUP_CONTRACT.md` owns acknowledged saves,
read-only result checks, comparison freshness and focus recovery; frontend/API/
testing references describe the same behavior. No schema, full API/PWA or release
claim. Owned services are stopped; all local changes remain uncommitted.

`execution/ux-audit-noise-diff-2026-10-07.md` owns the fifteenth pre-edit audit,
expected long-preview failure, 40 API / 6 PostgreSQL / 43 distinct browser passes,
and explicit final-rerun limits. Its directory retains four browser gate summaries,
one API/PG summary, one baseline and 64 reviewed final synthetic images.
`system/CONTENT_CLEANUP_CONTRACT.md` owns exact removal metadata, safe plain-text
fallback and local pane positioning; API/frontend/backend/testing references match.
No schema, whole API/PWA, release or production verification is implied. Owned
services are stopped; this and the earlier local changes remain uncommitted.

`execution/ux-audit-noise-navigation-2026-10-07.md` owns the fourteenth pre-edit
audit and import/global-navigation evidence: 70 API-suite, 6 PostgreSQL and 44
distinct browser checks, with intermediate failures/skips kept separate. Its
directory retains ten browser summaries, one API/PG summary, three baseline and
65 reviewed final synthetic images. `system/CONTENT_CLEANUP_CONTRACT.md` owns
import binding, group search, scope and preview-return behavior; API, frontend,
backend and testing references point there. No migration, full API/PWA claim,
commit, CI or release. Task-owned temporary logs remain on C; services are stopped.

`execution/ux-audit-registration-recovery-2026-10-07.md` owns the thirteenth audit,
actual approval overwrite and unknown-save reproductions, fixture/collection
failures and final 62 distinct API / 3 PostgreSQL / 22 Playwright checks. The last
group explicitly separates 19 integration flows, 2 UI mocks and 1 source check.
Its directory retains four browser summaries, one API/PG summary, two baseline
and 19 reviewed final synthetic images. `system/AUTHENTICATION_CONTRACT.md` owns
policy concurrency, admission and SMTP rules; administration, API, frontend and
testing references link that contract. No schema, full PWA/API gate, commit, CI
or production release is claimed. Existing evidence and local residues remain.

`execution/ux-audit-feature-policy-recovery-2026-10-07.md` owns the twelfth pre-edit
audit, real stale-policy overwrite/lost-response reproductions, SQLite timestamp
fixture errors, and final 58 API / 3 PostgreSQL / 40 browser-gate cases (one of
the latter is a serializer check). Its evidence directory keeps four browser gate
summaries, one API/PG summary, two baseline and 46 reviewed final synthetic images.
`system/ADMINISTRATION_CONTRACT.md` owns optional revision checks and recovery;
API/backend/frontend references and `testing.md` describe the same scoped behavior.
No migration, new full API/PWA pass, commit, CI or production release is included.

`execution/ux-audit-skill-replacement-recovery-2026-10-07.md` owns the eleventh
pre-edit audit, acknowledged replacement and conflict reproductions, revision-0
implementation gap, and final 23 browser / 34 API checks. Its evidence directory
keeps six browser gate summaries, one API summary, four baseline and 30 final
synthetic screenshots. `system/CONTEXT_SKILL_MIGRATION.md` owns replacement recovery;
frontend reference and `testing.md` own cache/focus and fixture behavior. Default
ZIPs, backend and schema remain unchanged; no commit, CI or release is included.

`execution/ux-audit-account-security-recovery-2026-10-07.md` owns the tenth pre-edit
audit, three valid browser reproductions, the initial device-label fixture failure
and final 25-browser-case evidence. Its directory keeps four gate JSONs, three
baseline and 31 final synthetic screenshots, all visually reviewed individually
or in contact sheets. `system/AUTHENTICATION_CONTRACT.md` owns client read/write
recovery boundaries; `system/FRONTEND_ARCHITECTURE.md` owns draft/feedback behavior,
and `testing.md` owns the independent fixture and scoped regression instructions.
No backend/schema change, new full API/PWA claim, commit, CI or release is included.

`execution/ux-audit-cleanup-layout-2026-10-07.md` owns the ninth pre-edit audit,
density/completion baseline, corrected highlight/source identity and final
33-browser-case evidence. Its directory retains three gate summaries, four
baseline and 45 final synthetic screenshots. The Cleanup contract and frontend
reference own disclosure/result behavior; `testing.md` owns the mixed-source,
keyboard and 360px-height checks. `.interface-design/system.md` now reflects
recoverable completion and actual mark/warning tokens. No backend/schema change,
new API/PWA acceptance, commit, CI or deployment is included.

`execution/ux-audit-cleanup-completion-2026-10-07.md` owns the eighth pre-edit
audit, completed-result and mobile-focus reproductions, intermediate fixture
failures, 101 API / 8 PostgreSQL / 35 browser passes and visual-review limits.
Its evidence directory keeps five gate summaries, two baseline and 35 final
synthetic screenshots. `system/CONTENT_CLEANUP_CONTRACT.md` owns atomic completion,
owner outcomes and replay; `system/RETENTION_CONTRACT.md` owns the terminal view
boundary. API/backend/frontend references and `testing.md` describe the interface
and fixture guard. No schema change, commit, CI or release is included.

`execution/ux-audit-cleanup-recovery-2026-10-07.md` owns the pre-edit noise-review
audit, three reproduced failures, fixture/throttle interruptions and final 69 API,
6 PostgreSQL and 18 browser passes. Its evidence directory preserves five gate
summaries, three baseline screenshots and 17 inspected final screenshots.
`system/CONTENT_CLEANUP_CONTRACT.md` owns committed decision snapshots, list/focus
and preview recovery; API/backend references and `testing.md` own response and
fixture details. This is the seventh uncommitted batch; no production/migration
change or new complete API/PWA claim. Apply-receipt and post-apply editor recovery
are covered by the eighth batch above.

`execution/ux-audit-admin-account-recovery-2026-10-07.md` owns the pre-edit account
audit, reproduced acknowledgement delay, page/focus recovery, unavailable detail,
and deletion-result reattachment evidence. `system/ADMINISTRATION_CONTRACT.md`
owns the additive account snapshot response and frontend recovery boundary;
`api-reference.md`/`system/BACKEND_AND_API.md` describe the compatible interface
extension, and `testing.md` owns real fixtures and negative injection. No migration
or production release is included. This is the sixth local improvement batch.

`execution/ux-audit-archive-replacement-2026-10-07.md` records the invalid-upload
reproduction, replacement/reupload recovery, intermediate failures and final 26
browser passes. Its evidence directory retains four sanitized gate summaries and
15 reviewed synthetic screenshots. `system/DATA_ARCHIVE_CONTRACT.md` owns recovery
classification and unchanged restore boundaries; `testing.md` owns the negative
fixture guard and authenticated PostgreSQL startup requirements. No API/schema or
release change; this is the fifth uncommitted local improvement batch.

`execution/ux-audit-support-navigation-2026-10-07.md` records the pre-edit support
navigation audit, list/focus/page recovery, inaccessible snapshot invalidation,
offscreen error reproduction, intermediate failures and final 21 browser passes.
Its evidence directory contains five sanitized gate summaries and fifteen synthetic
screenshots. `system/SUPPORT_REQUEST_CONTRACT.md` owns the current navigation and
read-memory boundaries; `testing.md` owns fixtures, genuine persistence assertions
and the limits of the replayed cross-account 404. No API/schema/release change.

`execution/ux-audit-archive-recovery-2026-10-07.md` records the reproduced stale
backup task state, bounded request/refresh fixes, initial build/lint corrections,
29 API + 8 PostgreSQL passes and 15 independent browser cases. Its evidence
directory contains the failing baseline, final gates and synthetic screenshots.
`system/DATA_ARCHIVE_CONTRACT.md` owns local recovery behavior and distinguishes
it from the deployed archive baseline. `api-reference.md` owns task preflight
availability; `testing.md` owns the delayed-read fixture and required suites.

`execution/ux-audit-share-recovery-2026-10-07.md` owns the pre-edit Share audit,
revision/partial-PATCH fixes, failed fixture/locator runs, 19 API checks and 13
distinct passing browser scenarios. Its evidence directory contains sanitized
gate summaries and synthetic three-width screenshots. `api-reference.md` owns
the owner GET and optional base-revision conflict contract;
`system/FRONTEND_ARCHITECTURE.md` owns draft comparison, recovery and pagination,
with a concise backend cross-reference in `system/BACKEND_AND_API.md`.
`testing.md` distinguishes authenticated settings from anonymous drawer fixtures.
These local changes are not deployed; public Share URL semantics are unchanged.

`execution/ux-audit-offline-recovery-2026-10-06.md` records the pre-edit Offline
Library recovery audit, code evidence, worktree fixes, initial failures and passing
recovery/authentication/sync reruns. Its evidence directory preserves initial,
intermediate and final gates plus synthetic screenshots; six recovery tests,
authentication/sync, baseline PWA and all 17 negative PWA cases have passing evidence.
It is not production acceptance. `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`
distinguishes the new worktree behavior from deployed b45f049. Improvements are now
batched; deployment waits for an explicit user request. `testing.md` records the
recovery suite's fixture requirements and password-rotation isolation between gates.

`execution/TASK_CENTER_CLARITY_2026-10-06.md` tracks deployed source 25c7f6a/0048,
CI 37453812341, the failed initial CI and verified follow-up race fixes, format/time
hierarchy, grouping/focus, production acceptance and cleanup.
`system/RETENTION_CONTRACT.md` and `api-reference.md` own the additive contract;
retention boundaries are unchanged. Earlier release checkpoints below are historical.

`execution/ATTACHMENT_EXPORT_INTEGRITY_2026-10-06.md` records reproduced attachment
bundle defects, snapshot/checksum/lifecycle fixes, actual PostgreSQL and browser
evidence, and successful CI/deployment/cleanup. Current implementation contract belongs to
`system/ARTIFACT_LIFECYCLE_CONTRACT.md`; that previous release used f0e355a/0048
and CI 37439899921. Its backup/image inventory is historical.

Previous release: `execution/BATCH_EXPORT_RECOVERY_2026-10-06.md` owns aee64ff/0048,
the reproduced batch failure, durable replacement, exact-source CI 37429071820,
production acceptance and cleanup. Current contracts also include the later
attachment-integrity release above. Local, CI and production
HTTP evidence are separate. Direct-export snapshot behavior from the previous
`execution/DIRECT_EXPORT_SNAPSHOT_2026-10-06.md` release remains; its backup/image
inventory is historical.

The previous `execution/DEPLOYMENT_SOURCE_MAP_2026-10-06.md` owns the bdfb725
security release and immutable-artifact consumer retry; its old backup/image and
free-space inventory is historical. The security fix remains in the new source.

`execution/SOURCE_MAP_SECURITY_2026-10-06.md` records the source-map-js advisory,
upstream fix, lock metadata, bounded regressions, initial correction and completed
CI/deployment. `execution/CI_ARTIFACT_RETRY_2026-10-06.md` records the successful
real consumer-only rerun and GitHub's carried-forward job records;
`system/RELEASE_SAFETY_BASELINE.md` owns the current producer-reference contract.

The earlier `execution/DEPLOYMENT_EXPORT_RETENTION_2026-10-06.md` owns the 6b4ee0a
export-policy release and its original cleanup. Its historical free-space and
backup inventory do not override the current release. Below entries are dated
historical checkpoints, not current deployment facts.

2026-10-06 local export lifecycle: `execution/EXPORT_RETENTION_2026-10-06.md`
tracks migration 0048, leases/reclamation/regeneration, policy inputs, actual
file/HTTP/PostgreSQL tests and remaining client/backup/release work. The Artifact
Lifecycle contract and Project State separate this local code from deployed 0047.

2026-10-06 deployment: `execution/DEPLOYMENT_SUPPORT_2026-10-06.md` owns the
5d48b68/0047 release, mixed-newline helper failure/retry, retained two backups,
old-image cleanup and production HTTP evidence. Project State/index/deployment,
API/support/environment contracts now point to this live release. Earlier entries
below remain historical; automatic export/backup policy work is still pending.

2026-10-06 retention decisions: `planning/EXPORT_RETENTION_AND_BACKUP_2026-10-06.md`
owns the user-authorized two-backup policy, completed eight-backup cleanup evidence,
and proposed administrator-controlled short-lived export UX/lifecycle. Application
changes and automatic retention remain pending. Project State, index and deployment
now distinguish reclaimed capacity from a completed release.

2026-10-05 backup storage: `execution/BACKUP_STORAGE_REVIEW_2026-10-05.md`
records aggregate backup contents, verified duplicate-file hashes, expiry versus
artifact retention and the host Python report failure. Proposed retention changes
are not implemented; no deletion or restore-success claim is made.

2026-10-05 server storage: `execution/SERVER_STORAGE_REVIEW_2026-10-05.md`
records read-only server measurements, exact old-artifact/editor candidates,
optional log retention and preserved data/rollback resources. It is a historical
review, not approval or proof of deletion. Project State and deployment retain
the capacity block and CI-only image provenance.

2026-10-05 Skill copy recovery: `execution/SKILL_COPY_RECOVERY_2026-10-05.md`
records the missing-Clipboard recovery, shared text-bound feedback and real
Clipboard/export browser acceptance. The Context Skill contract, frontend
architecture and interface patterns own copying and visible mobile snap height;
this follow-up is not in `daf759d` images.
Application source `5d48b68` passed CI `37323431809`; the execution record now
includes bilingual fixture repairs, final local baseline, image verification and
stopped test services. Project State, docs index and deployment identify this
pending release separately from production and older image batches.
The same record now includes the user's server-data preservation boundary,
read-only capacity recheck and blocked local cleanup. No cleanup/deployment
success is claimed; the local file list is outside the repository.

2026-10-05 Normalizer discovery: `execution/NORMALIZER_DISCOVERY_2026-10-05.md`
tracks FLOW-03, actual import/Bundle tests and retained fixture failures. Context
Skill inventory and interface patterns describe the shared guide. Final source
`daf759d` passed all five jobs in CI `37307115329` and local artifact inspection;
the first settings readiness failure and ten local repeats remain recorded.
Project State, docs index and deployment point to this latest pending release;
production is unchanged while capacity recovery authorization remains pending.

2026-10-05 support backend/UI: `execution/SUPPORT_REQUESTS_2026-10-05.md` records
implementation, failures/reruns, PostgreSQL/SMTP/restore evidence, committed source
`ad82cf4` and successful exact-source CI `37295004053`. `system/SUPPORT_REQUEST_CONTRACT.md`
owns identity, limits, mail and archive behavior. This source is not deployed;
migration head `0047` is distinct from production/staged `0046`. API, deployment,
environment and data/storage entry points link to this contract. Final local
lint/typecheck/build, 901/4 API, 134/279 PWA and 16 focused browser results are
recorded separately from the initial 135/1 settings result. Subsequent CI passed
902/3 API, 136 settings plus 1 restore, all Web gates and both image gates.
Capacity-gated deployment remains; skipped cases are not passes.

2026-10-05 Skill unification: `execution/SKILL_UNIFICATION_2026-10-05.md` owns the
implementation `2863a00`, concurrent-write correction, real Bundle/restore/browser
evidence, successful CI `37269234174` and deployment awaiting capacity authorization.
Context, API and data-archive contracts own
locale compatibility and preference semantics; development documents bounded
ordinary Web builds. This is separate from the live guidance release and pending
administrator support/quota requests.

2026-10-05 guidance deployment: `execution/DEPLOYMENT_GUIDANCE_2026-10-05.md`
owns source `3f1d539`, successful CI `37259074167` attempt 2, retained failures,
capacity preflight/cleanup, verified backup, live acceptance and archive-based
rollback after exact old-image removal. PROJECT_STATE, index, deployment, API
and Context contracts now reflect the deployed guidance. Local residues remain
for the user; pending Skill/help requests are not claimed as implemented.

2026-10-05 guidance implementation: `execution/CORE_GUIDANCE_2026-10-05.md`
records option B, first-use explanations, uncovered Index-range counts and local
test evidence. The deployment record above adds complete CI and live checks.
Earlier UX requests remain tracked
separately; this does not claim their implementation.

2026-10-05 guidance options: `planning/CORE_GUIDANCE_OPTIONS_2026-10-05.md`
preserves the original options and records the user's selection of B with
uncovered-Index-range reminders. Current implementation and verification belong
to the execution record and Context contract linked above.

2026-10-05 Skill/help usability review: `evidence/ux-audit-skills-help-2026-10-05.md`
records five user-supplied screenshots plus source evidence, twelve prioritized
findings, three-Skill discovery, locale migration and administrator request/limit
proposals. It is analysis only; it does not change deployed contracts or claim
implementation, tests or email delivery.

2026-10-04 Context goal closure: `execution/CONTEXT_GOAL_COMPLETION_2026-10-04.md`
maps the seven stages and later user overrides to implementation/CI/deployment
evidence. `system/CONTEXT_PACKAGE_CONTRACT.md` now reflects the deployed state;
independent model trials and optional skipped fixtures remain explicitly unverified.

2026-10-04 UX deployment: `execution/DEPLOYMENT_UX_2026-10-04.md` owns source/CI
provenance, live checks, gateway correction and exact old-image cleanup. Current
state/index/deployment contracts now record live `5ef984a`, verified backup and
archive-based rollback after removal of old tags. Earlier entries are historical.

2026-10-04 whole-site UX closeout: `evidence/ux-audit-whole-site-2026-10-04.md`
owns the 18 ranked findings and reviewed synthetic visual evidence;
`execution/WHOLE_SITE_UX_2026-10-04.md` owns implementation, attempted checks and
release limits. Frontend, user-flow and testing contracts own ongoing behavior.
`.interface-design/system.md` reflects current import/Context locations and recovery
patterns. PROJECT_STATE and index are condensed current entry points; the replaced
checkpoint text is preserved under `archive/PROJECT_STATE-history-2026-10-04.md`.
This UX round remains separate from the verified `0219fd5` deployment.


2026-10-04 Context deployment: `execution/DEPLOYMENT_CONTEXT_2026-10-04.md` owns
source/CI/artifact provenance, backup/migration, scoped production acceptance,
failed attempts and rollback evidence. PROJECT_STATE, index and deployment
contracts now record live source `0219fd5` and migration 0046. The subsequent
whole-site UX audit is separate from this completed release.

2026-10-04 offline cleanup: `system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` records
bounded idle-lock handoff and unchanged active-download/pending-edit guards.
The settings execution log preserves the CI-discovered race and browser evidence.

2026-10-04 Context/Skill gateway follow-up: deployment docs and
`system/DEPLOYMENT_AND_ENVIRONMENT.md` own exact upload routing/size boundaries;
`testing.md` owns the real isolated Nginx transport gate. The existing dated
settings execution record preserves CI failures and corrected draft tests.

2026-10-03 release follow-up: the local braces nesting patch, exact advisory
accounting and removal deadline are owned by `docs/system/RELEASE_SAFETY_BASELINE.md`.
Its regression is listed in `docs/testing.md`; first-run CI failures and replacement
verification belong to `docs/execution/SETTINGS_REAUDIT_2026-10-03.md`.

2026-10-03 设置复查：`execution/SETTINGS_REAUDIT_2026-10-03.md` 记录本批用户/管理员/
离线设置对照、界面变更及真实验收，属于发布前历史证据。当前入口和交互合同在
`system/FRONTEND_ARCHITECTURE.md`；部署后的至少十五项全站改进另行记录。

2026-10-03 closeout: PROJECT_STATE's Context preface is consolidated into current
decisions, verification and next steps; previous notes are preserved in the dated
execution log. `evidence/CONTEXT_SEMANTIC_WALKTHROUGH_2026-10-03.md` owns the synthetic
agent review and its limits. Context/Skill contracts and testing distinguish this
review from deterministic preservation tests and unverified external model trials.

2026-10-03 authenticated draft recovery: PROJECT_STATE, Context/Offline contracts,
testing and index now distinguish the eight-pass browser gate from the later
account-transaction fence and disk-full interrupted API run. The dated execution
record owns failures, incomplete reruns and the rejected scoped cleanup; no new
documentation entry point or production claim is introduced.

Subsequent E: test exception: focused API/browser/PostgreSQL reruns now supersede
the interrupted gates. The full API rerun retained one allocation setup error;
the corrected PWA baseline passed its enabled cases with opt-in skips. Product,
USER_FLOWS, FRONTEND_ARCHITECTURE, BACKEND_AND_API, API reference and offline/testing
sections now point to current Bundle delivery/direct Context workflows instead of
the former Markdown viewer, text mutation or attachment-dependent Context export.
CI now includes both opt-in personal/Root Bundle browser suites. Historical release
entries retain their dates; legacy asset URLs remain readable, not current defaults.

2026-10-03 external maintenance and ecosystem audit: Context contract, testing and
index distinguish reviewed dual-source materialization from unchanged pinned
default ZIPs. `system/CONTEXT_SKILL_MIGRATION.md` owns the actual Skill input/output
matrix, legacy Rescue/acquisition duplicates and standalone-state migration guide.
The external `package-update-workflow.md` owns inventory bindings, semantic-review
responsibility and out-of-place transaction rules; maintenance runtime reference
links that optional CLI mode. The dated execution record owns evidence and gaps.

2026-10-03 actual-ingestion parity: PROJECT_STATE, Context/Offline contracts,
API reference, docs/index and testing now describe owner-scoped annotation history,
project-context snapshots/revision invalidation, explicit legacy degradation and
real worker-download/browser-export evidence. Execution history distinguishes
the failing baseline, overlapping runs and remaining migration/release work.

2026-10-03 Reader continuation tools: Context/Offline contracts and docs/index
now cover file Find, complete Index search, scoped online/offline navigation,
single-member history restoration and durable account-scoped editor drafts.
API reference replaces obsolete candidate/validation/adoption instructions with
current direct-file routes and retirement tombstones. The dated execution record
owns failed/skipped runs and current browser evidence; release gates remain open.

2026-10-03 canonical Context interoperability: Context contract reconciled against
direct-file code, removing superseded candidate/adoption descriptions from current
instructions. PROJECT_STATE, API reference and Offline contract now document v2 Raw,
allowlisted source metadata and actual default-reader compatibility; the execution
record owns focused evidence, skipped symlink coverage and remaining release work.

Latest input update (2026-10-03): Skill upload/replacement accepts ZIP and Markdown.
Markdown is automatically stored as a compatibility Bundle, preserving original
instructions and the Skill display name; downloads use that name with `.zip`.
System defaults remain the three supplied ZIPs. No Skill viewer is added.
This supersedes earlier ZIP-only input statements below.

2026-10-03：同步 ZIP-only Skill 写入、三个固定默认 Bundle 与 migration 0046；涉及 PROJECT_STATE、Context 合同、API、部署和当日执行记录。

2026-10-03: `docs/execution/CONTEXT_MIGRATION_2026-10-03.md` records external
Maintainer package-comparison evidence and the incomplete dual-input writer.

2026-10-02 offline export checkpoint: PROJECT_STATE, PWA_OFFLINE_RESILIENCE_CONTRACT
and Context execution history now describe attachment-independent Context ZIPs,
cached Pair inclusion and actual downloaded-ZIP evidence.

2026-10-02 offline Context checkpoint: PWA_OFFLINE_RESILIENCE_CONTRACT,
PROJECT_STATE and the Context execution record document optional v3 member
caching and read-only viewing, with incomplete cold-start/export gates explicit.

2026-10-02 Context archive update: DATA_ARCHIVE_CONTRACT and
CONTEXT_PACKAGE_CONTRACT describe context_files_version=1; PROJECT_STATE and
the dated Context execution record track SQLite/PostgreSQL restore evidence
and remaining offline/maintenance integration.

2026-10-02 production rollout: `PROJECT_STATE.md`, `deployment.md` and
`system/DEPLOYMENT_AND_ENVIRONMENT.md` own deployed source `ad223cd`, migration
0042, exact archive gateway routes and the unchanged environment/database
container boundary. New historical execution record
`execution/DEPLOYMENT_SETTINGS_2026-10-02.md` owns backup/image/runtime evidence,
SMTP unavailability and the distinction between HTTP and browser acceptance.
Earlier "not deployed" checkpoint statements below retain their historical meaning.

2026-10-02 final settings closeout: `PROJECT_STATE.md` identifies verified source
`ad223cd` and successful Actions `36955004824`; the existing execution record
owns final local/CI counts, explicit skips and earlier failures. Stages 1–4 and
6–8 are complete, stage five remains paused, and production is unchanged.

2026-10-02 cold-start search correction: the PWA contract owns compiled worker
inventory, `/library/_next/static/` scope-preserving rewrites and recoverable
search failure. The settings execution log records ordinary-HTTP-cache-free
cold-start validation and the separate local and GitHub outcomes. No Dexie,
offline package, migration or deployment change.
`docs/testing.md` also owns the pinned full Chromium/new-headless runner choice
and the HTTP-cache-free search gate; native headless-shell failures remain in
the dated execution record.

2026-10-02 stage-eight integration: `ADAPTIVE_IMPORT_CONTRACT.md` owns localized
import controls and mapping draft/busy/error behavior. The dated settings log
records full-suite outcomes, PostgreSQL default-project concurrency recovery,
failed/cancelled browser runs and their follow-up verification.

2026-10-02 invitation/audit and deletion boundaries: the existing
`ADMINISTRATION_CONTRACT.md` now owns durable post-commit cleanup, authenticated
subject-write fencing, invitation single-use/pagination and audit query contracts.
API reference, user-flow/backend and authentication docs link those facts.
The settings execution log records PostgreSQL/browser passes and failed setup or
selector runs separately. No migration, new documentation category or deployment.

2026-10-02 administrator account/content slice: new current contract
`docs/system/ADMINISTRATION_CONTRACT.md` owns bounded directory queries, deletion
confirmation/worker/transaction boundaries and audited complete-turn viewing.
API/user-flow/backend documents link this contract. The settings execution log
owns local evidence and current integration/push/CI outcomes. No migration or
production deployment was added.

2026-10-02 system restore tasks: `DATA_ARCHIVE_CONTRACT.md` owns persisted
ownership, worker/receipt/cancellation and lock ordering. API, user flow,
backend/storage and deployment docs own their matching boundaries. `testing.md`
owns the fresh-instance browser gate and synthetic fixture builder. The existing
execution log keeps test results and remaining work; no new document category.

2026-10-02 system configuration and archive capacity: `DATA_ARCHIVE_CONTRACT.md`
owns the optional v5 configuration extension, bootstrap replacement, target
credential/SMTP boundaries and export/restore capacity parity. `DATA_AND_STORAGE.md`,
`BACKEND_AND_API.md`, deployment and API references link this current contract.
The dated settings execution log owns test outcomes and remaining integration work.

2026-10-02 personal archive flow: `DATA_ARCHIVE_CONTRACT.md` owns preview,
additive restore/receipts, configuration reuse, missing files and source expiry.
`api-reference.md` owns private archive/task endpoints; deployment documentation
owns receipt migration `20261001_0041`, ownership migration `20261002_0042`
and both exact large-upload gateway routes.
`USER_FLOWS.md` owns the grouped personal panel and Task Center re-entry.
Current status is in `PROJECT_STATE.md`; counts and remaining integration
belong to the dated settings execution log. Stage five remains paused.

2026-10-01 archive foundation: `docs/system/DATA_ARCHIVE_CONTRACT.md` owns
system v5 account mapping, v4 compatibility, bounded serialization, checksums,
restore transaction/file cleanup and the personal archive serializer.
The settings execution log owns test counts and failure/re-entry evidence.
Current stage status is maintained in PROJECT_STATE.md.

2026-10-01 stage-six email change: `AUTHENTICATION_CONTRACT.md` owns
password verification, purpose-bound grants, credential/session atomicity and
offline ownership preservation. `docs/api-reference.md` owns the five private
endpoints; `USER_FLOWS.md` owns request/preview/confirmation/recovery behavior.
Current stage status is in `PROJECT_STATE.md`, with real PostgreSQL,
SMTP/browser and failure evidence in the dated settings execution log.

2026-10-01 stage-six My shares: `docs/api-reference.md` owns the account-scoped
list, bounded batch results and content-scope update contract;
`docs/system/USER_FLOWS.md` owns settings navigation, opt-in batch selection,
the secondary action menu, progressive editing sections and failure recovery.
Current stage status is in `PROJECT_STATE.md`; local
test evidence remains in the existing dated settings execution log. Personal
archives and email changes are implemented; stage five remains paused.

2026-10-01 CI repair: current patched Next/DOMPurify versions and provenance are
owned by the Next LTS and release safety contracts; authentication owns public
device appearance and retained-lock recovery on transport failure. Failed and
replacement CI runs belong to the dated settings execution record.
The successful code checkpoint `7d24ce2` / Actions `36844395975` and separate
local/CI counts are recorded there and summarized in `PROJECT_STATE.md`;
production remains unchanged. Later integration is recorded in the same log; stage five remains paused.

2026-10-01 stage-four CI closeout: `docs/testing.md` owns the new required
authenticated settings/SMTP/browser job and explicit PostgreSQL integration
opt-in. `AGENTS.md` now matches the existing Dexie v2/package v3 code, preserving
v1/v2/v3 package readers. Cold-start search requery belongs to the PWA contract.
Final run/commit status is maintained in the dated execution record.

2026-09-30 settings completion (active working tree, not deployed): approved
scope and order in `docs/planning/SETTINGS_COMPLETION_2026-09-30.md`; dated
progress and evidence in `docs/execution/SETTINGS_COMPLETION_2026-09-30.md`.
These are historical task records, not contract authorities. Current stage-one
registration/permission changes and stage-two learned format grants/publication
(format grants `20260930_0035`; conservative noise review `20260930_0036`;
personal exceptions `20260930_0037`; `20261001_0038` adds rule
grants/publication and personal version selection, alongside trial/learning
and revision-edit workflows) are maintained in
`PROJECT_STATE.md`, `docs/system/AUTHENTICATION_CONTRACT.md`,
`docs/system/CONTENT_CLEANUP_CONTRACT.md`, `docs/api-reference.md` and
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md` and
`docs/system/ADAPTIVE_IMPORT_CONTRACT.md`. Current delivery status is in PROJECT_STATE.md.

2026-10-01 continuation: the existing cleanup contract, API/deployment references
and dated execution record own exception/learning, rule promotion and full-family
format health behavior and evidence.
No duplicate design document or new documentation hierarchy was introduced.

2026-10-01 account preferences: migration `20261001_0039` adds per-field
versions and durable sync receipts. Its offline/legacy-owner/Reader boundaries
are in `docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md`; HTTP and migration
contracts are in `docs/api-reference.md`, `docs/system/BACKEND_AND_API.md` and
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md`. Evidence remains in the existing
execution record. Stage five remains paused by the user.

2026-10-01 reading sync: migration `20261001_0040` adds reading revisions
and receipts. The same API/backend/deployment contracts own schema and HTTP;
the PWA contract and frontend architecture own immutable submitted positions,
explicit conflicts, package preservation, true-scroll intent and recovery export.
The existing execution record tracks the new browser/API/PostgreSQL evidence.
The authentication and PWA contracts now also own explicit signout cleanup
recovery, bounded deletion waits, same-account reopening gates, stale-tab
completion tokens and confirmed discard when storage is unreadable.

2026-10-01 stage-four continuation: account-local lock retention, runtime access
fences, atomic outbox writes and acknowledgment/snapshot behavior are owned by
`docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md` and
`docs/system/AUTHENTICATION_CONTRACT.md`. `PROJECT_STATE.md` remains the short
checkpoint; tests and unfinished stage-four features are recorded in the existing
dated execution record. No storage format or migration change in this batch.

The same offline contract now owns the shared Offline & sync center, persisted
browser download/job association, attachment-tier completeness, cancellation and
explicit cache clearing. Offline admission's idempotency enforcement is also
recorded in `docs/api-reference.md`; evidence remains in the dated settings
execution log. The same contract/API reference also own explicit conflict
comparison and resolution, local merge drafts, durable resolution receipts and
concurrent-edit preservation. Notebook-panel draft persistence and unified conflict
entry, pending-change export, reviewed copy cleanup and guarded logout/password
change are now owned by those same offline/auth contracts. Browser evidence and
remaining cross-device/negative acceptance are in the dated execution record.
Dexie/package version numbers and migration head are unchanged. The 2026-10-01
user adjustment pauses stage five and moves directly from stage four to six;
the original plan and current Project State both record this scope change.

2026-09-30 release dependency prerequisite: patched `brace-expansion` versions
and the unchanged audit gate are recorded in `docs/system/RELEASE_SAFETY_BASELINE.md`.

2026-09-30 authentication recovery: login/session deadlines, browser-storage
failure handling, offline expiry/cross-tab locking, cookie revocation and the
repaired CI email/password fixture are current in
`docs/system/AUTHENTICATION_CONTRACT.md` and `PROJECT_STATE.md`.
Source `5877558`, Actions run `36669226287`, backup `chat-reader-20260930T053642Z`,
runtime checks, operator-confirmed login/library recovery and exact image
cleanup are recorded in `docs/deployment.md` and
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md`. No new migration was required.
The automated tests use synthetic accounts and isolated storage; the full
authenticated production checklist remains separate from the operator's
confirmed login result.

2026-09-27 merge-capacity and Source Preview synchronization: bounded final
RenderBlock validation, the root-admin `maximum_merge_message_count` policy,
migration `20260927_0033`, and mdast-offset CodeMirror-to-preview scroll
alignment are current in `PROJECT_STATE.md`, `docs/system/BACKEND_AND_API.md`,
`docs/system/FRONTEND_ARCHITECTURE.md` and `docs/api-reference.md`. Source
`97146a6`, Actions run `36299691874` and migration `20260927_0033` are active.
The verified backup is `chat-reader-20260927T064519Z`; direct image rollback is
intentionally not retained, while backups and business volumes remain. No user
content, IDs or production error payloads are persisted in documentation.

2026-09-26 local source-editor and locator update: the contextual command
surfaces, first-line selection rendering and shared front-end locator-target
registry are synchronized in `PROJECT_STATE.md` and
`docs/system/FRONTEND_ARCHITECTURE.md`. This working-tree update does not add a
route, dependency, migration or deployment and does not change Share/Offline
permission boundaries.

2026-09-26 Markdown command-surface deployment closure: source
`027a148b509a4503a45e3d21036ad2edf72c5389` from CI run `36226227092` is
active. Selection formatting and caret-oriented insertion use separate
CodeMirror-owned surfaces. Runtime image identity, API/Web/PostgreSQL health,
worker heartbeat, HTTPS entry, Alembic `20260902_0032` and unchanged PostgreSQL
identity passed. Recovery retains the verified `20260926T102225Z`,
`20260926T055815Z` and `20260902T014223Z` five-component backups; superseded
images and redundant host artifacts were removed without touching production
volumes, user storage or `.env.production`.

2026-09-26 deployment closure: source `094abf43aca1195377053a717603a5d3099ba30e`
from CI run `36167970048` is active. Attachment uploads use the explicit 1 GiB
application limit and 1040 MiB exact attachment gateway; imports remain 500 MiB,
and preview remains capped at 50 MiB. The verified backup is
`/opt/chat-reader/backups/chat-reader-20260925T180542Z`.

2026-09-25 large-upload gateway correction: production source `b303930` from
CI run `36087943707` is active. Production's exact Import Preview,
Adaptive Import and attachment upload paths stream from Nginx to the
loopback-only FastAPI port, bypassing Next.js's 10 MiB proxy request clone.
The current contract is synchronized in `PROJECT_STATE.md`,
`docker-compose.production.yml`, `deploy/nginx-chat-reader.conf`,
`.env.production.example`, `docs/system/BACKEND_AND_API.md`,
`docs/system/FRONTEND_ARCHITECTURE.md`,
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md` and `docs/deployment.md`.

2026-09-24 upload follow-up: all user upload entry points use a 500 MiB limit,
with independent nonblocking attachment staging admission and exact 520 MiB proxy routes,
documented in `PROJECT_STATE.md`, `.env.production.example`,
`docker-compose.production.yml`, `docs/system/DEPLOYMENT_AND_ENVIRONMENT.md`,
`docs/system/ADAPTIVE_IMPORT_CONTRACT.md`, `docs/api-reference.md`,
`docs/development.md` and `docs/deployment.md`.

2026-09-24 attachment upload diagnosis, staging fix and production deployment
are synchronized in
`PROJECT_STATE.md`, `docs/system/BACKEND_AND_API.md`,
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md`, `.env.production.example` and
`docker-compose.production.yml`. Immutable source `c3926f4` is deployed;
the server cleanup retained the current and direct rollback images and did not
touch database, named volumes or import storage.

2026-09-22 tablet navigation, asynchronous version-derived rebuilds, 100 MiB
user-upload admission protection, post-import noise review visibility and
merge cache recovery are synchronized in `PROJECT_STATE.md`,
`docs/system/BACKEND_AND_API.md`, `docs/system/ADAPTIVE_IMPORT_CONTRACT.md`,
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md`, `docs/api-reference.md`,
`docs/development.md` and `docs/deployment.md`. No migration, dependency or
new persistent task/history entity was introduced; deployment is not
performed in this implementation cycle.

2026-09-02：Root Admin 账户边界、`.env.production` 管理员配置、管理入口、
跨用户审计和系统归档限制已同步到 `PROJECT_STATE.md` 与 `docs/deployment.md`。

## 当前文档真值（2026-09-02）

本轮收尾同步了多账户认证、owner 隔离、管理员边界和设置可见性。当前源码与
生产 migration head 是 `20260902_0032`；`PROJECT_STATE.md` 是部署版本、差异和
验证等级的唯一入口。历史发布段落不删除，继续作为带日期证据，但不得覆盖当前
代码或运行态。

持续维护的当前文档包括 `docs/system/` 合同、`docs/development.md`、
`docs/deployment.md`、`docs/testing.md`、`docs/api-reference.md` 和
`docs/architecture.md`。本轮没有新增文档类别，也没有把用户正文、账号密码、
token、cookie 或环境变量值写入文档。

2026-08-31 deployment synchronization: production source `7d86166`, release
run/artifact provenance, the retained verified five-component recovery point,
runtime health and the corrected PostgreSQL stdin verification command are
current in `PROJECT_STATE.md` and `docs/deployment.md`. The backup command fix
changes operator tooling only; authenticated production UI remains explicitly
`NOT VERIFIED`.

2026-08-31 sidebar interaction synchronization: fixed custom Project order,
append-at-bottom creation, source-sized non-native drag previews, delayed list
description previews, non-modal upward Settings region and short-lived Reader
locate feedback are current in `PROJECT_STATE.md`,
`docs/system/USER_FLOWS.md`, `docs/system/FEATURE_INVENTORY.md` and
`docs/system/FRONTEND_ARCHITECTURE.md`. Legacy project-sort preferences remain
compatibility data; no migration, dependency or documentation category was
introduced.

2026-08-25 Adaptive Import handling classes and Conversation Rescue are
current in `PROJECT_STATE.md` and `system/ADAPTIVE_IMPORT_CONTRACT.md`.
Static bilingual Rescue Skill assets are runtime resources under
`apps/web/public/import-rescue/`; they are not documentation authority or
database data.

2026-08-24 knowledge closeout: the repository remains on the single `master`
branch and the current follow-up is documentation-only. Production runtime
remains the verified `7ff2f92` image generation from Actions run `32698108862`.
The temporary pre-deploy backup was deleted
after health acceptance at the operator's request; the current and direct
rollback image generations remain. Authenticated production UI is explicitly
`NOT VERIFIED` in the current deployment record.

2026-08-24 content-cleanup synchronization: Source Editor selection authority,
central review and embedded rule management are current in `PROJECT_STATE.md`,
`docs/system/CONTENT_CLEANUP_CONTRACT.md`, `docs/api-reference.md` and
`.interface-design/system.md`. Deterministic built-in and literal
rule revisions, layered structural/normalized/bounded matching,
current/selected/all-active scan scopes, occurrence-only evidence persistence,
low-priority post-import review and MessageVersion-based explicit apply are
current in `PROJECT_STATE.md` and `docs/system/CONTENT_CLEANUP_CONTRACT.md`.
Alembic head is `20260823_0028`.

The current cleanup contract also includes an explicit rule-library action for a
low-priority `BATCH / ALL_ACTIVE` review of project and unclassified active
conversations. Archived conversations are excluded, rule revisions are
snapshotted per scan. Actionable detected occurrences default to `DELETE`
(selected) for review; protected or stale occurrences remain unselected. The
owner can deselect any candidate to keep it.

2026-08-22 Adaptive Import synchronization: the two-entry import surface,
session/group/family model, Built-in and Learned Profile revisions, canonical
draft boundary, full-family validation, direct commit and retired `.crbundle`
product contract are recorded in `PROJECT_STATE.md`,
`docs/system/ADAPTIVE_IMPORT_CONTRACT.md`, `docs/product.md`,
`docs/architecture.md`, `docs/api-reference.md`,
`docs/system/BACKEND_AND_API.md`, `docs/system/FEATURE_INVENTORY.md` and
`docs/testing.md`. Migration `20260822_0025` adds adaptive-import persistence;
`20260822_0026` adds content-cleanup review persistence and `20260823_0027`
adds versioned detection and match-evidence fields. The current
operational/profile state; existing Conversation and `.cr` schema remains
unchanged.

2026-08-22 Adaptive Import recovery synchronization: item-level `INVALID`
semantics, continued Mapping beside malformed siblings, in-place source
replacement, Group exclusion/regrouping, legacy reanalysis, commit-before-file
cleanup and responsive recovery UX are current in `PROJECT_STATE.md`,
`docs/system/ADAPTIVE_IMPORT_CONTRACT.md`, `docs/api-reference.md`,
`docs/system/BACKEND_AND_API.md` and `docs/testing.md`. No migration,
dependency or new documentation category was introduced.

2026-08-22 current-project movement synchronization: the right-hand Project
workspace drop target, stable optimistic `project_relation`, URL-preserving
success behavior and multi-cache failure rollback are recorded in
`PROJECT_STATE.md` and `docs/system/USER_FLOWS.md`. No API, migration,
dependency or new documentation category was introduced.

2026-08-21 large paired-import and Reader-copy synchronization: the current
linear unique-identity pairing rule, 100 MiB per-file/two-file Preview boundary,
route-specific proxy allowance and shared Owner/Share/Offline semantic Markdown
copy contract are recorded in `PROJECT_STATE.md`,
`docs/system/BACKEND_AND_API.md`,
`docs/system/FRONTEND_ARCHITECTURE.md`,
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md`, `docs/deployment.md` and
`docs/testing.md`. No migration, dependency or new documentation category was
introduced.

2026-08-24 public Share/search enhancement synchronization: the current
public-by-link Share contract, independent optional Share password and
reference-style exact occurrence navigation are recorded in
`PROJECT_STATE.md`, `docs/system/AUTHENTICATION_CONTRACT.md`,
`docs/api-reference.md`, `docs/product.md`, `docs/architecture.md` and
`docs/testing.md`. Production acceptance covered passwordless and protected
Share access, revocation and exact search occurrence navigation; disposable QA
data was removed through the product UI.

2026-08-17 Release N synchronization is complete. The current auth
contract, configuration, single-owner/session schema and tests are recorded in
`docs/system/AUTHENTICATION_CONTRACT.md`, `PROJECT_STATE.md`, `TASKS.md`,
`docs/testing.md`, `docs/development.md`, `docs/api-reference.md` and
`docs/deployment.md`. Exact CI, a verified pre-deploy backup, owner-password
provisioning and production acceptance are complete.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/api/app/services/auth.py` | Current runtime | Single-owner Argon2id verification, opaque-token digest, session expiry/touch and bounded login throttle. |
| `apps/api/app/core/auth_middleware.py` | Current runtime | Default-deny business API boundary, origin checks and no-store behavior. |
| `apps/api/alembic/versions/20260817_0023_single_owner_auth.py` | Historical migration | Owner principal, per-device session and throttle persistence. |
| `apps/api/alembic/versions/20260817_0024_public_share_password.py` | Current migration | Independent optional Share-password and scoped unlock-session persistence. |
| `apps/web/components/auth-boundary.tsx` | Current runtime | Online session verification and conservative offline cache lock. |
| `apps/web/e2e/auth-gate.spec.ts` | Current test | New device, Share, logout/PWA and global password-change session invalidation. |
| `docs/system/RELEASE_EVIDENCE_INDEX.md` | Current release documentation | Maps required quality/deployment commands to source-bound evidence and verification levels. |
| `apps/web/e2e/feature-test-inventory.spec.ts` | Current test | Ensures every Web feature directory has a named test owner or explicit shared-contract reason. |

2026-08-16 Release L synchronization: independent single-worker heartbeat,
idle/busy/stale/unavailable derivation, loopback-only internal diagnostics,
public Nginx concealment, no-store/privacy rules and Alembic `20260816_0022`
are current in `PROJECT_STATE.md`, `docs/system/OBSERVABILITY_CONTRACT.md`,
`docs/api-reference.md`, `docs/development.md`, `docs/testing.md`,
`docs/deployment.md` and `results.md`. Production closure is PASS: exact-SHA
run `31948357231`, immutable artifact `9264075894`, protected public denial,
operator loopback access and idle/busy worker evidence are recorded there.

2026-08-16 Release M synchronization: the five-part verified backup,
production-target rejection preflight, aggregate/physical recovery integrity
audit, two fresh isolated restore targets, measured recovery characterization and
the executable restore procedure are recorded in
`docs/system/DISASTER_RECOVERY_RUNBOOK.md`, `deploy/recovery_preflight.py`,
`deploy/recovery_integrity.py`, `PROJECT_STATE.md`, `results.md` and `TASKS.md`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/api/app/services/worker_liveness.py` | Current runtime | Worker-owned periodic liveness and separately committed active-task refresh. |
| `apps/api/app/models/worker_runtime_state.py` | Current runtime | Payload-free singleton worker process state. |
| `apps/api/alembic/versions/20260816_0022_worker_runtime_state.py` | Current migration | Backward-safe operational heartbeat table. |
| `deploy/nginx-internal-diagnostics.location.conf` | Current deployment config | Public diagnostics concealment and non-cacheability. |
| `apps/api/tests/test_worker_liveness.py` | Current test | Idle/busy/stale/recovery, fencing, failure isolation and long-task coverage. |
| `apps/api/tests/test_diagnostics.py` | Current test | Protected access, aggregates, privacy, headers and query/storage bounds. |

2026-08-16 Release J final synchronization: the first bounded production
cleanup apply, exact candidate authority, 24-hour grace, per-object recheck,
idempotency, canonical zero-deletion evidence and protected post-publication QA
artifact are recorded in `docs/system/CLEANUP_CONTRACT.md`,
`docs/system/ARTIFACT_LIFECYCLE_CONTRACT.md`, `PROJECT_STATE.md`, `results.md`,
`docs/testing.md`, `docs/deployment.md` and `TASKS.md`. Runtime source and
production images remain Release I; automatic cleanup and AssetObject GC remain
disabled/out of scope. `RELEASE_J = PASS`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/CLEANUP_CONTRACT.md` | Current contract | Managed roots, categories, grace, opaque identity, explicit apply, final recheck, first-apply evidence and future-approval boundary. |
| `docs/system/ARTIFACT_LIFECYCLE_CONTRACT.md` | Current contract | Publish/commit ordering, orphan semantics, download integrity and production publish-versus-cleanup evidence. |
| `docs/system/RETENTION_CONTRACT.md` | Current contract | Terminal Task Center visibility, canonical Offline Package replacement, cleanup grace and browser Offline Library lifetime. |
| `apps/api/scripts/artifact_cleanup.py` | Current operator CLI | Dry-run by default and exact category/token apply; no apply-all or automatic schedule. |
| `apps/api/tests/test_cleanup_execution.py` | Current test | Cleanup matrix, wrong-category protection, race recheck, partial failure, path escape and idempotency. |
| `TASKS.md` | Current release ledger | Release J approved candidate set, apply/post-apply aggregates, recovery notes and final status. |

2026-08-16 Release I final synchronization: the Source Editor transient
URI grammar, authoritative CodeMirror document, network-versus-editor-ready
state machine, three-layer save defense, retry/history/selection behavior and
immutable production acceptance are recorded in
`docs/system/SOURCE_EDITOR_UPLOAD_ATOMICITY_CONTRACT.md`, `PROJECT_STATE.md`,
`results.md`, `docs/testing.md` and `docs/deployment.md`. Final evidence is API
`15/15`, browser `18/18`, isolated and production Alembic head/current
`20260806_0021`, exact-SHA Actions run `31934088629`, verified immutable image
identity and three production real chooser/save/reload flows. The post-deploy
aggregate transient-reference count is zero; `RELEASE_I = PASS`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/SOURCE_EDITOR_UPLOAD_ATOMICITY_CONTRACT.md` | Current contract | Transient/canonical URI classes, editor authority, upload state machine, save/API defenses, concurrency, retry, history, data audit, release and rollback. |
| `apps/web/e2e/source-editor-upload-atomicity.spec.ts` | Current test | Deterministic Release I race matrix, canonical payload/readback, editor stability and save-failure retention. |
| `apps/api/app/services/editing/transient_upload_references.py` | Current runtime | Source-aware active transient Markdown reference classifier used at persistence boundaries. |

2026-08-16 Release H final synchronization: the evidence-derived enforced
CSP, single authority, resource graph, inline/Wasm decisions, browser violation
harness, PWA synthetic-response policy and immutable deployment gate are
recorded in `docs/system/CSP_ENFORCEMENT_CONTRACT.md`, `PROJECT_STATE.md`,
`results.md`, `docs/testing.md` and `docs/deployment.md`. Source `da160a9`,
Actions run `31906595581`, verified artifact/backup, immutable running image
identity, public enforced headers, isolated production Chrome and retained
Release G rollback are recorded. `RELEASE_H = PASS`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/CSP_ENFORCEMENT_CONTRACT.md` | Current contract | Application policy authority, actual resource allowlist, strictness limits, isolated response policies, test privacy, release and rollback. |
| `apps/web/next.config.mjs` | Current runtime | One production application CSP generator and development-only eval boundary. |
| `apps/web/e2e/csp-enforcement.spec.ts` | Current test | Production-build enforcing header, blocked forbidden resources, allowed legitimate resources and frame-ancestor proof. |
| `apps/web/public/library-sw.js` | Current runtime | Offline shell lifecycle and independently locked-down synthetic incomplete response. |

2026-08-16 Release G final synchronization: the official stable
`pdfjs-dist 6.2.108` target, modern ESM/local-worker strategy, Range/offline
and security boundaries, Node `22.13.1` engine requirement, verification gate
and immutable deployment/rollback procedure are recorded in
`docs/system/PDFJS_MIGRATION_CONTRACT.md`, `PROJECT_STATE.md`, `results.md`,
`docs/testing.md` and `docs/deployment.md`. Source `1b752b7`, Actions run
`31896564657`, the verified archive and complete backup, immutable running
image identity, production Chrome PDF/Range/offline/Viewer evidence and
retained Release F rollback are recorded. `RELEASE_G = PASS`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/PDFJS_MIGRATION_CONTRACT.md` | Current contract | PDF.js target/provenance, ESM and real-worker boundary, authenticated Range, cached-only offline behavior, scripting/security, bundle, CI, production identity and rollback evidence. |
| `apps/web/features/attachments/pdfjs-runtime.ts` | Current runtime | Single browser-only PDF.js load and same-package local worker configuration. |
| `apps/web/e2e/pdfjs-migration.spec.ts` | Current test | Synthetic real-worker/canvas, Range, Viewer lifecycle, malformed and malicious PDF browser assertions. |
| `security/dependency-exceptions.json` | Current policy | Removes obsolete PDF.js 3 and legacy canvas/node-pre-gyp/tar exceptions; the official-registry policy gate reports 0 blocked and 0 unapproved findings. |

2026-08-15 Release F final synchronization: Next `16.3.1`, React
`19.2.8`, async request APIs, explicit Webpack build, dependency exception
removal, current-worktree focused browser evidence and the immutable-image
deployment contract are recorded in `PROJECT_STATE.md`, `results.md`,
`docs/testing.md`, `docs/deployment.md` and
`docs/system/NEXT_LTS_MIGRATION_CONTRACT.md`. Final Actions run
`31887198941`, artifact SHA-256
`739435634b6a4ebe52597d9db6887c3599c10a6fb5441f1032b01981923e5b84`, verified
backup `/opt/chat-reader/backups/release-f-final-20260815T134803Z-c9ddae1`,
immutable running-image identity and production Chromium acceptance are now
recorded. `RELEASE_F = PASS`; Release E rollback images remain retained.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/NEXT_LTS_MIGRATION_CONTRACT.md` | Current | Next 14 -> 15 -> 16 checkpoints, React 19, async request APIs, cache semantics, Webpack preservation, PWA impact, provenance and rollback. |
| `apps/web/package.json` | Current runtime contract | Pins Next/React candidate versions and makes `next build --webpack` explicit. |

2026-09-22 maintenance synchronization: the current Web baseline is Next
`16.3.3`; pnpm overrides pin `sharp 0.35.4` and `js-yaml 4.3.2`. The official
npm audit policy reports zero advisories without exceptions. Release F/G
references to Next `16.3.1` remain historical evidence.
| `apps/web/e2e/release-security-baseline.spec.ts` | Current test | Release A header/CSP, production fault-bridge absence and quality-before-artifact checks. |
| `docker-compose.production.yml` | Current deployment contract | Allows explicit immutable API/Web image binding without changing production env contents. |

2026-08-15 Release E synchronization: scoped Offline/PWA negative-path
resilience is current in docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md,
PROJECT_STATE.md, docs/testing.md and results.md. The contract preserves
offline package/Dexie formats and documents critical versus optional shell
resources, cache-miss behavior, quota/interruption/restart semantics, retry
ownership and false-ready prevention.

2026-08-15 Release E production closure: runtime `1591fd9`, Actions run
`31874712687`, archive/image provenance, verified five-part backup, explicit
production-compose deployment, production health, isolated PWA/Reader/Share
browser evidence and the final PASS matrix are recorded in `PROJECT_STATE.md`,
`results.md`, `docs/testing.md` and `docs/deployment.md`. No migration or
business-data cleanup was performed; unrelated PWA skips remain skips.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| docs/system/PWA_OFFLINE_RESILIENCE_CONTRACT.md | Current | /library shell readiness, conversation package current-state preservation, offline Viewer misses, quota/interruption/restart handling and Release E negative browser matrix. |
| apps/web/e2e/pwa-negative.spec.ts | Current test | Production-build browser negative matrix using real Cache Storage, Service Worker, IndexedDB, offline network and isolated persistent profile. |
| apps/web/public/library-sw.js | Current runtime | Critical shell-resource verification and standalone offline-incomplete fallback. |
| apps/web/lib/offline-db.ts | Current runtime | Offline package import, immutable attachment cache writes and verified cached-attachment reads. |

2026-08-15 Release D final synchronization: deterministic Reader/import/export/.cr
capacity characterization, real Attachment identity fixtures, constrained-run
methodology, query-plan evidence and the no-unnecessary-optimization decision
are current in `docs/system/PERFORMANCE_CAPACITY_CONTRACT.md`,
`docs/evidence/PERFORMANCE_CHARACTERIZATION_REPORT_2026-08-14.md`,
`docs/testing.md`, `PROJECT_STATE.md` and `results.md`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/PERFORMANCE_CAPACITY_CONTRACT.md` | Current | Fixture tiers, budgets, measurement privacy, capacity classes and evidence-driven optimization/index gates. |
| `docs/evidence/PERFORMANCE_CHARACTERIZATION_REPORT_2026-08-14.md` | Dated evidence | Release D environment, raw aggregate results, regression status and remaining capacity debt. |
| `.github/workflows/performance-characterization.yml` | Current workflow | Separate API/Web quality gates followed by external Linux Reader/API/.cr characterization and A/B/C regression. |
| `apps/web/e2e/reader-capacity.spec.ts` | Current test | Three cold runs, warm revisit, bounded virtual working set, scroll and browser budget assertions. |
| `scripts/performance/run_backend_benchmark.py` | Current harness | Deterministic import/export, real attachment identity, RSS/temp-disk and `.cr` archive measurements. |
| `scripts/performance/measure-attachment-ranges.mjs` | Current harness | Aggregate-only attachment Range timing/retry characterization by media type; synthetic/local by default. |

2026-08-14 Release C synchronization: request correlation, production-emitted redacted structured logging, aggregate diagnostics, storage visibility and explicit safe cleanup are current in `PROJECT_STATE.md`, `docs/system/OBSERVABILITY_CONTRACT.md`, `docs/system/CLEANUP_CONTRACT.md`, `docs/system/ARTIFACT_LIFECYCLE_CONTRACT.md`, `docs/api-reference.md`, `docs/testing.md`, `docs/deployment.md` and `results.md`. Final source `8d0ad66` is deployed; no migration or business-data cleanup is introduced.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/OBSERVABILITY_CONTRACT.md` | Current | Request ID, log schema/redaction, lifecycle events, aggregate metrics and diagnostics security. |
| `docs/system/CLEANUP_CONTRACT.md` | Current | Grace, categories, dry-run default, explicit apply, final recheck, idempotency and protected data. |
| `apps/api/app/core/observability.py` | Current runtime | Server-owned request correlation and sanitized completion logging. |
| `apps/api/app/services/diagnostics.py` | Current runtime | Bounded database/storage aggregate collection without user content. |
| `apps/api/scripts/artifact_cleanup.py` | Current operator CLI | Dry-run by default; explicit category/token manual apply. |
| `apps/api/tests/test_observability.py` | Current test | Request/header/error correlation and log privacy/failure isolation. |
| `apps/api/tests/test_diagnostics.py` | Current test | Disabled-by-default, aggregate privacy and query/storage budget. |
| `apps/api/tests/test_cleanup_execution.py` | Current test | Protected predicates, race recheck, partial failure and idempotency. |

2026-08-13 synchronization: manual Owner TOC refresh, canonical dialogue-index semantics, current/all section rebuild scope, background progress, UI focus/error behavior and regression evidence are current in `PROJECT_STATE.md`, `docs/api-reference.md`, `docs/system/USER_FLOWS.md`, `docs/testing.md` and `results.md`. No migration or new document category was added.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/api/app/services/toc/toc_refresh.py` | Current | Canonical dialogue-index validation plus current/all section TOC rebuild orchestration. |
| `apps/api/app/api/routes/toc.py` | Current API | Queues idempotent manual TOC refresh jobs. |
| `apps/web/features/toc/toc-refresh-dialog.tsx` | Current UI | Selectable dialogue/section targets, current/all section scope and accessible submission dialog. |
| `apps/api/tests/test_toc_api.py` | Current test | Target, scope, idempotency, revision and rebuild regression. |
| `apps/web/e2e/toc-refresh-contract.spec.ts` | Current test | Reader entry, defaults, worker polling and cache invalidation contract. |

2026-08-12 synchronization: archived-project deletion lifecycle, retained-conversation semantics, API/UI regression coverage and image-archive cleanup are current in `PROJECT_STATE.md`, `docs/system/USER_FLOWS.md`, `docs/api-reference.md`, `docs/testing.md` and `results.md`. No migration or new document category was added.

2026-08-12 synchronization: AI Rich Markdown canonical source, parser-level math compatibility v4 (including consumed inline parentheses, scientific standalone brackets, bounded conceptual display labels and heading KaTeX-tree preservation), shared consumers, security, accessibility, overflow, performance, offline KaTeX assets, final production evidence and targeted image cleanup are current in `PROJECT_STATE.md`, `docs/system/AI_RICH_MARKDOWN_CONTRACT.md`, `docs/system/FRONTEND_ARCHITECTURE.md`, `docs/testing.md`, `docs/deployment.md` and `results.md`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/AI_RICH_MARKDOWN_CONTRACT.md` | Current | Canonical Markdown, Math/GFM/footnote/code semantics, safety, accessibility, overflow, performance and PWA asset policy. |
| `apps/web/features/rich-markdown/rich-markdown-config.ts` | Current | Shared remark/rehype/KaTeX policy and renderer version. |
| `apps/web/features/rich-markdown/remark-ai-math-compatibility.ts` | Current | Parser-level ChatGPT escaped/bare delimiter compatibility, bounded math-token grammar and conservative currency demotion. |
| `apps/web/e2e/ai-rich-markdown*.spec.ts` | Current test | Parser, Reader, Editor, attachment, security, stress and reflow regression. |
| `apps/web/e2e/production-rich-markdown-copy.spec.ts` | Current test | Ephemeral full-source compatibility count using QA-only data and product-API cleanup. |
| `apps/web/e2e/production-rich-markdown-scientific-copy.spec.ts` | Current test | Ephemeral scientific-source compatibility, common command coverage, canonical-source equality and cleanup. |

2026-08-11 synchronization: Offline shell availability/background update, offline read-only attachment files, local snapshot export and bilingual Context Acquisition Skill delivery are current in `PROJECT_STATE.md`, `docs/system/FRONTEND_ARCHITECTURE.md`, `docs/system/USER_FLOWS.md`, `docs/system/ATTACHMENT_RENDERER_CONTRACT.md`, `docs/testing.md` and `docs/deployment.md`.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/web/lib/offline-shell.ts` | Current | Immediate active-shell availability, deterministic asset inventory and non-blocking background reconciliation. |
| `apps/web/features/attachments/offline-conversation-files-panel.tsx` | Current | Read-only offline current-conversation attachments and cached/unavailable states. |
| `apps/web/lib/offline-export.ts` | Current | Bounded browser-local CanJSON/Markdown/context package projection from the downloaded snapshot. |
| `apps/web/features/exporting/offline-export-panel.tsx` | Current | Offline export controls and local result delivery. |
| `apps/web/public/skills/chat-reader-conversation-context-acquisition-skill.v1.md` | Legacy compatibility asset | Chinese text remains at its stable URL; current UI downloads the pinned Acquisition ZIP. |
| `apps/web/public/skills/chat-reader-conversation-context-acquisition-skill.v1-en.md` | Legacy compatibility asset | English text remains at its stable URL; current UI downloads the pinned Acquisition ZIP. |

2026-08-10 synchronization: Reader scrollbar-jump coordinate recovery and pointer-held edge-loading rules are current in `PROJECT_STATE.md`, `docs/system/FRONTEND_ARCHITECTURE.md`, `docs/testing.md`, and `results.md`.

## 2026-08-10 Reader wheel performance ownership additions

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/web/features/conversations/reader-block-layout.ts` | Current | Stable metric-aware virtual block estimates and Reader layout signatures. |
| `apps/web/features/conversations/reader-active-position.ts` | Current | Bounded reading-line target resolution shared by Owner and Share readers. |
| `apps/web/features/conversations/conversation-reader.tsx` | Current | Single Owner scroll coordinator, idle position persistence and sentinel-authoritative window loading. |
| `apps/web/features/sharing/share-readonly-reader.tsx` | Current | Share reuse of the same bounded active-position and wheel behavior. |
| `apps/web/features/toc/conversation-toc.tsx` | Current | Memoized TOC with derived heading activity and bounded asynchronous follow. |
| `apps/web/e2e/reader-block-layout.spec.ts` | Current test | Paragraph/CJK/heading/code/empty estimator regression. |
| `apps/web/e2e/reader-restoration.spec.ts` | Current test | Heavy Owner/Share navigation, restoration, wheel monotonicity, edge-load, persistence and performance regression. |

No new documentation category, public API, migration or persisted Reader contract was introduced.

## 2026-08-07 attachment workflow performance and DnD additions

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/api/alembic/versions/20260805_0020_conversation_attachments_and_uploads.py` | Current | Conversation-owned Attachment, occurrence identity, upload staging, system export scope migration. |
| `apps/api/alembic/versions/20260806_0021_attachment_workflow_performance.py` | Current | Batch ownership/version lookup indexes for the separated message save path. |
| `apps/api/app/api/routes/attachments.py` | Current | Upload sessions, conversation files, metadata, Range content, derivatives and Share attachment access. |
| `apps/api/app/services/assets/asset_store.py` | Current | Local and optional S3-compatible storage providers with controlled keys. |
| `apps/api/app/services/assets/scanner.py` | Current | Disabled, ClamAV and remote scanner providers; deployment-policy status. |
| `apps/api/app/services/exporting/system_archive.py` | Current | System `.cr v5` export, v4/v5 empty-instance restore and shared bounded serialization/validation. |
| `apps/api/app/services/exporting/system_archive_preflight.py` | Current | Read-only system graph, identity, reference and configuration preflight shared with restore/export. |
| `apps/api/app/services/exporting/system_archive_configuration.py` | Current | V5 configuration schema 1, policy defaults, bootstrap target checks and account-aware transactional restore. |
| `docs/system/DATA_ARCHIVE_CONTRACT.md` | Current contract | Personal/system archive scope, account mapping, worker preflight, additive restore receipts and rollback. |
| `docs/system/ADMINISTRATION_CONTRACT.md` | Current contract | Account/invitation/audit pagination, background deletion, shared-resource retention and audited complete-turn Reader. |
| `.github/workflows/build-release-images.yml` | Current | API/Web quality ownership split, then manual external Linux image build for low-memory production deployment. |
| `apps/web/features/attachments/conversation-files-panel.tsx` | Current | Current conversation file drawer, upload and occurrence actions. |
| `apps/web/e2e/attachment-upload-flow.spec.ts` | Current | Ordinary upload, insertion, version switching and file reuse acceptance. |
| `apps/web/e2e/project-sidebar-dnd.spec.ts` | Current | Explicit project/conversation drop-target and placement regression. |
| `apps/api/tests/background_job_test_utils.py` | Test support | Deterministic post-commit derived-job processing for API tests. |
| `results.md` | Current | Exact local/production acceptance status for the 2026-08-06 release. |

最后审计：2026-08-07

## 2026-08-04 implementation ownership additions

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/api/app/services/editing/conversation_merge_service.py` | Current | Bounded canonical merge graph copy and ID remapping. |
| `apps/api/tests/test_merge_history_and_cancellation.py` | Current | Version/block/annotation copy, rollback, cancellation and retry regressions. |
| `apps/web/components/floating-workspace-panel.tsx` | Current | Shared geometry plus source-editor left-overlay placement and direct resize updates. |
| `apps/web/features/editing/edit-message-form.tsx` | Current | CodeMirror source editor with light/dark theme compartment. |
| `apps/web/features/editing/source-attachment-drop.ts` | Current | CodeMirror file drop/paste detection, safe insertion-position resolution and draft marker commands. |

最后审计：2026-08-04

## 2026-08-05 attachment and sidebar ownership additions

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/api/app/services/exporting/context_package.py` | Current | Current-state `.context.zip` manifest/CanJSONL/content-addressed asset projection. |
| `apps/api/app/services/exporting/attachment_bundle.py` | Current | Markdown/CanJSON attachment bundle export with content-addressed objects and sensitive-file exclusion. |
| `apps/api/app/services/assets/derivatives.py` | Current | Bounded text extraction derivative job and attachment search refresh. |
| `apps/web/features/attachments/preview-adapter-registry.ts` | Current | MIME-to-preview adapter selection and independently hosted complex-preview gate. |
| `apps/api/app/services/assets/lifecycle.py` | Current | Expired import release and dry-run/execute asset GC. |
| `apps/api/scripts/gc_assets.py` | Current | Explicitly invoked attachment GC operation; dry-run by default. |
| `apps/web/features/attachments/attachment-block.tsx` | Current | Owner/Share/Offline attachment card, media/text/PDF preview and download fallback. |
| `apps/web/features/projects/project-action-menu.tsx` | Current | Project-only actions and project settings entry. |
| `apps/web/features/conversations/conversation-action-menu.tsx` | Current | Conversation lifecycle, placement, pin, export and dangerous actions. |

最后审计：2026-08-05

## 2026-08-08 attachment rendering and task ownership additions

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `apps/web/features/attachments/attachment-block.tsx` | Current | Four attachment presentation modes, bounded type-specific body-level Viewer, media failure fallback, metadata and download actions. |
| `apps/web/features/attachments/preview-adapter-registry.ts` | Current | Extension/MIME policy for Markdown, table, code, media, image and download-only formats. |
| `apps/web/features/conversations/markdown-renderer.tsx` | Current | Stable task-key extraction and owner-only interactive GFM task controls. |
| `apps/api/app/services/canonical/block_builder.py` | Current | Canonical task metadata and stable key generation outside code fences. |
| `apps/api/app/api/routes/messages.py` | Current | Base-version-aware task toggle endpoint and bounded message edit transaction. |

最后审计：2026-08-08

## 2026-08-09 attachment renderer contract additions

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/ATTACHMENT_RENDERER_CONTRACT.md` | Current | Four-layer state, Registry, six group-owned inline lanes, Gallery, unified adaptive Viewer presentations, Range/search/batch/offline and permission contract. |
| `apps/web/features/attachments/attachment-viewer.tsx` | Current | Single provider/shell portal, image/document/media Viewer kernels and runtime retry state. |
| `apps/web/features/attachments/complex-attachment-viewer.tsx` | Current | Lazy read-only document, spreadsheet, presentation and ZIP Viewer surface. |
| `apps/web/features/attachments/complex-attachment-worker.ts` | Current | Bounded browser Worker parsing using the existing `fflate` dependency. |
| `apps/web/features/conversations/new-conversation-dialog.tsx` | Current | Atomic User + Assistant conversation creation UI. |
| `apps/web/features/conversations/message-insert-dialog.tsx` | Current | Before/after single or User + Assistant message insertion UI. |
| `docs/testing.md` | Current | Addendum-specific local, fixture and production verification status. |
| `apps/api/app/services/assets/text_search.py` | Current | Bounded text search and checksum/query-bound signed continuation cursor. |
| `apps/api/app/services/exporting/attachment_download.py` | Current | Owner batch ZIP validation, stable names, streaming worker artifact and TTL. |
| `apps/api/tests/test_attachment_renderer_contract.py` | Current | Capability privacy, cursor staleness and business-identity ZIP regression. |

最后审计：2026-08-09

## 2026-08-10 release stabilization additions

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/MUTATION_REVISION_CONTRACT.md` | Current | Canonical mutation revision handoff, attachment lifecycle invariants, delete/undo idempotency, dialog focus and Scanner wording. |
| `apps/web/components/use-dialog-focus.ts` | Current | Shared synchronous initial focus, focus trap, Escape and post-pointer logical focus restoration for managed dialogs. |
| `docs/evidence/UX_RELEASE_READINESS_AUDIT_2026-08-10.md` | Evidence | Redacted release audit findings and remediation result; historical failures are retained. |

最后审计：2026-08-10

## 项目画像与规则

- 项目画像：Monorepo、前端应用、Web/后端服务。
- 当前事实来源优先级：代码/配置/migration/测试 > `PROJECT_STATE.md` > `docs/system/` > 带日期的历史记录。
- 生命周期：`现行` 持续维护；`入口` 只做导航；`历史封存` 保留原时间点；`数据资产` 不参与文档整理。
- 本次不物理移动规划/证据文件，避免破坏内部链接和正在进行的工作树；通过目录 README 明确封存语义。
- 2026-08-04 浮动源码工作区、CodeMirror 明暗主题和 JSON 辅助 Markdown 分段已同步到 `PROJECT_STATE.md`、`docs/product.md`、`docs/api-reference.md`、`docs/system/BACKEND_AND_API.md`、`docs/system/USER_FLOWS.md` 与 `docs/system/FRONTEND_ARCHITECTURE.md`；未新增文档类别。
- 2026-08-06 全页附件预览、正文轻量展示、导出二级选项、扫描关闭策略与 King 原机构建 OOM 边界已同步到当前事实、产品、API、前端、部署、风险和结果文档；本次收尾补充 SVG `<img>` DOM 合同、弹窗焦点管理以及用户确认的 Chrome 上传、Share、`.cr v4` 恢复生产证据；未新增文档类别。
- 2026-08-11 移除设置中的重复系统归档恢复入口；`.cr` 文件继续从“导入数据”选择。桌面“当前对话文件”最终采用批注式右侧可拖动工作区，移动端行为不变；Markdown 源码逐键编辑稳定性、生产部署和旧镜像精确清理同步到当前状态、前端架构、用户流程、测试和部署文档。

## 根目录与现行专题

| 路径 | 分类 | 长期职责 |
| --- | --- | --- |
| `README.md` | 压缩并更新 / 入口 | 人类入口、快速开始、常用命令 |
| `AGENTS.md` | 新建 / 现行 | 最小开发和智能体约束；本机临时目录使用 `C:\Users\86182\Desktop\wkkk` 或2026-11-11明确批准的 `E:\chat-reader-temp`，按任务分隔 |
| `PROJECT_STATE.md` | 更新 / 现行 | 当前 AI 可读项目快照 |
| `docs/index.md` | 更新 / 入口 | 文档导航和生命周期说明 |
| `docs/documentation-inventory.md` | 新建 / 现行 | 全部 Markdown 所有权与分类 |
| `docs/product.md` | 更新 / 现行 | 产品能力、工作流、边界 |
| `docs/architecture.md` | 更新 / 现行 | 系统架构和关键数据流 |
| `docs/api-reference.md` | 更新 / 现行 | 手写业务 API 参考 |
| `docs/development.md` | 更新 / 现行 | 本地环境、命令和测试 |
| `docs/deployment.md` | 更新 / 现行 | 生产部署、备份和回退 |
| `docs/troubleshooting.md` | 更新 / 现行 | 可复用故障诊断 |

## 当前系统事实

| 路径 | 分类 | 长期职责 |
| --- | --- | --- |
| `docs/system/README.md` | 更新 / 入口 | 详细事实目录与阅读顺序 |
| `docs/system/SYSTEM_OVERVIEW.md` | 压缩并更新 / 现行 | 产品、模块和部署总览 |
| `docs/system/FEATURE_INVENTORY.md` | 压缩并更新 / 现行 | 当前能力矩阵 |
| `docs/system/PAGE_AND_ROUTE_MAP.md` | 更新 / 现行 | 页面、覆盖层与跳转关系 |
| `docs/system/USER_ROLES_AND_PERMISSIONS.md` | 更新 / 现行 | 身份与权限边界 |
| `docs/system/USER_FLOWS.md` | 压缩并更新 / 现行 | 主要端到端用户流程 |
| `docs/system/FRONTEND_ARCHITECTURE.md` | 压缩并更新 / 现行 | 前端模块、状态和持久化 |
| `docs/system/BACKEND_AND_API.md` | 压缩并更新 / 现行 | 后端边界和数据流 |
| `docs/system/DATA_AND_STORAGE.md` | 更新 / 现行 | PostgreSQL、文件和浏览器存储 |
| `docs/system/DEPLOYMENT_AND_ENVIRONMENT.md` | 压缩并更新 / 现行 | 环境变量、运行拓扑、备份验证与只读保留盘点边界 |
| `docs/system/EXTERNAL_DEPENDENCIES.md` | 更新 / 现行 | 外部运行依赖 |
| `docs/system/KNOWN_ISSUES_AND_UNCERTAINTIES.md` | 压缩并更新 / 现行 | 当前风险与待验证事项 |
| `docs/system/CONTINUOUS_IMPROVEMENT_BACKLOG.md` | 新建 / 现行 | 按证据维护的持续改进候选队列；每项实施前必须复核 |
| `docs/system/DOCUMENT_MAINTENANCE.md` | 更新 / 现行 | 文档事实治理和更新触发 |

## 智能体上下文

| 路径 | 分类 | 长期职责 |
| --- | --- | --- |
| `docs/agent-context/SYSTEM_CONTEXT_FOR_AGENTS.md` | 合并/压缩 | 兼容旧入口；指向 `AGENTS.md` 与 `PROJECT_STATE.md` |
| `docs/agent-context/UX_AUDIT_HANDOFF.md` | 历史封存 | 2026-07-26 UX 调研范围和证据边界 |

## 规划档案

以下文件均为 `历史封存`：记录 2026-07-27 的决策与执行基线，后续完整轮次 Reader、单层侧栏、桌面隐藏最近、离线增量、批注展开阅读、Markdown 间距与字号等决策已部分覆盖它们。

| 路径 | 原始用途 |
| --- | --- |
| `docs/planning/README.md` | 历史规划索引与覆盖说明 |
| `docs/planning/ACCEPTANCE_AND_TEST_PLAN.md` | 页面与语义验收 |
| `docs/planning/ANNOTATION_AND_NOTES_PLAN.md` | 批注和精选笔记规划 |
| `docs/planning/DECISION_LOG.md` | D-001 至 D-025 决策 |
| `docs/planning/DESIGN_SYSTEM_PLAN.md` | 设计 token 与组件规范 |
| `docs/planning/EXECUTION_LOCK.md` | 当时的执行约束 |
| `docs/planning/EXECUTION_MANIFEST.md` | 文件级任务清单 |
| `docs/planning/FACT_BASELINE_RECONCILIATION.md` | 当时的事实校准 |
| `docs/planning/FUNCTION_CHANGE_MATRIX.md` | 功能变更矩阵 |
| `docs/planning/IMPLEMENTATION_BACKLOG.md` | 实施依赖顺序 |
| `docs/planning/INFORMATION_ARCHITECTURE_PLAN.md` | 信息架构规划 |
| `docs/planning/MASTER_REDESIGN_PLAN.md` | 改造总计划 |
| `docs/planning/MOBILE_EXPERIENCE_PLAN.md` | 移动端规划 |
| `docs/planning/OFFLINE_AND_PWA_PLAN.md` | 离线与 PWA 规划 |
| `docs/planning/PAGE_REDESIGN_PLAN.md` | 页面级规划 |
| `docs/planning/PRODUCT_GOALS_AND_CONSTRAINTS.md` | 产品目标和边界 |
| `docs/planning/READER_REDESIGN_PLAN.md` | Reader 规划 |
| `docs/planning/SEARCH_AND_DISCOVERY_PLAN.md` | 搜索与发现规划 |
| `docs/planning/SHARE_AND_EXPORT_PLAN.md` | Share 与导出规划 |
| `docs/planning/TECHNICAL_CHANGE_PLAN.md` | 技术变更清单 |
| `docs/planning/TRACEABILITY_MATRIX.md` | 决策、任务、验收追踪 |
| `docs/planning/USER_TASK_MODEL.md` | 角色与任务模型 |

## 执行与证据档案

| 路径 | 分类 | 时间点/用途 |
| --- | --- | --- |
| `docs/execution/README.md` | 更新 / 历史索引 | 2026-07-27 至 2026-07-30 发布档案入口 |
| `docs/execution/IMPLEMENTATION_LOG.md` | 历史封存 | 实施条目与补充审计 |
| `docs/execution/TEST_RESULTS.md` | 历史封存 | 命令、E2E 与 Chrome 结果 |
| `docs/execution/DEVIATIONS.md` | 历史封存 | 实施偏差与环境事件 |
| `docs/execution/DEPLOYMENT_CHECKLIST.md` | 历史封存 | 发布、备份、镜像和回退证据 |
| `docs/evidence/README.md` | 更新 / 历史索引 | 2026-07-26 基线证据入口 |
| `docs/evidence/request-records/README.md` | 更新 / 历史索引 | 请求记录目录 |
| `docs/evidence/request-records/LOCAL_OPENAPI_2026-07-26.md` | 历史封存 | 当日本地 OpenAPI 快照 |
| `docs/evidence/request-records/PRODUCTION_HTTP_2026-07-26.md` | 历史封存 | 当日生产 HTTP 只读快照 |
| `docs/evidence/request-records/PRODUCTION_RUNTIME_2026-07-26.md` | 历史封存 | 当日生产运行快照 |
| `docs/evidence/screenshots/README.md` | 更新 / 历史索引 | 当日 21 张脱敏截图说明 |

## Markdown 数据资产

| 路径 | 分类 | 处理规则 |
| --- | --- | --- |
| `apps/api/storage/imports/**/*.md` | 数据资产 | 已跟踪的导入正文；可能包含用户内容，不整理、不引用、不自动删除 |
| `examples/example1/ChatGPT-社交训练.md` | 数据资产 | 解析/展示示例；由相关测试或产品样例维护，不按文档风格改写 |

新增 import 目录中的 Markdown 自动继承“数据资产”分类，即使尚未写入本表。若未来需要删除或匿名化，必须先确认测试依赖和用户数据保留要求。

2026-08-09 文档同步：Attachment Renderer 最终合同、生产镜像 run、备份、部署与真实 Chrome 证据已写入 `PROJECT_STATE.md`、`results.md`、`docs/system/ATTACHMENT_RENDERER_CONTRACT.md`、部署文档和执行记录。没有新增文档类别；条件跳过和 `NOT_IMPLEMENTED` 项未提升为 PASS。

2026-08-09 文档同步：Attachment Inline Layout System 的六条语义轨道、组级对齐、Gallery/AudioList/FileList、统一 spacing/radius 和本地测试状态已写入现有当前事实文档；未新增文档类别，生产视觉验收在部署前保持 `NOT_PRODUCTION_VERIFIED`。

2026-08-09 Adaptive Viewer 文档同步：同一 Viewer Shell 的 compact/reading/document/media/workspace presentation、移动端全屏退化、CSS 最大化状态机、PDF Fit Page/Fit Width 单滚动所有权和五档视口验收要求已同步到当前合同、前端架构、项目状态与测试结果。未增加新的文档类别、数据模型或 migration。

2026-08-10 Reader Scroll Stabilization 文档同步：稳定 block estimator、单一滚动协调器、TOC 派生更新、生产构建性能预算、King 增量部署与真实 Chrome 滚轮证据已同步到 `PROJECT_STATE.md`、`results.md`、`docs/testing.md`、`docs/system/FRONTEND_ARCHITECTURE.md` 和 `docs/deployment.md`。360px/zoom/offline-negative 等未执行项保持 `NOT_PRODUCTION_VERIFIED`。
| `docs/evidence/UX_RELEASE_READINESS_AUDIT_2026-08-10.md` | historical evidence | 2026-08-10 release-readiness audit, redacted QA evidence and verification limits |

2026-08-11 Final Release Closure 文档同步：最终生产生命周期、mutation revision、Attachment 对账、精确窄屏、Share expiry、`.cr v4`、部署与 QA 清理证据已追加到当前事实和历史审计。真实浏览器 Zoom 与完整 Offline 负向矩阵保持 `NOT_PRODUCTION_VERIFIED/PARTIAL_PASS`，没有被默认 PWA 条件跳过覆盖。
2026-08-13 synchronization: Release A dependency policy, production secret guard, Alembic percent handling, security headers, CSP Report-Only, quality-to-image gate, image inspection and artifact provenance are current in `PROJECT_STATE.md`, `docs/system/RELEASE_SAFETY_BASELINE.md`, `docs/testing.md`, `docs/deployment.md` and `results.md`.

2026-08-14 synchronization: Release B artifact publication, outer-transaction safety, bounded Import stale recovery, Share Drawer focus restoration and dry-run cleanup classification are current in `PROJECT_STATE.md`, `docs/system/ARTIFACT_LIFECYCLE_CONTRACT.md`, `docs/testing.md` and `docs/deployment.md`.

2026-08-14 final synchronization: PostgreSQL `.cr` attachment enumeration, final Actions/artifact/backup/deployment evidence, production Offline/Export/Import QA and dry-run counts are recorded without removing Release A history. The operator subsequently closed the Share focus debt through manual production Chrome verification. Automatic cleanup remains disabled.

| Path | Lifecycle | Responsibility |
| --- | --- | --- |
| `docs/system/RELEASE_SAFETY_BASELINE.md` | Current contract | Dependency/security policy, release gate, HTTP baseline, image provenance and deployment boundary. |
| `security/dependency-exceptions.json` | Current policy data | Exact, expiring critical/high advisory dispositions. |
| `scripts/check-dependency-audit.mjs` | Current release check | Fails unapproved, expired, mismatched, duplicate or unused exceptions. |
| `scripts/inspect-release-images.sh` | Current release check | OCI revision/architecture/entrypoint and forbidden-path inspection. |

2026-08-16 Release K synchronization: `PROJECT_STATE.md`, `results.md`,
`TASKS.md`, `docs/testing.md`, `docs/index.md`, and
`docs/system/KNOWN_ISSUES_AND_UNCERTAINTIES.md` distinguish current production
verification debt from superseded historical rows, deferred design work, and
conditional future tracks. No new document category was created. The dated
`docs/execution/TEST_RESULTS.md` remains historical and the absent root
`TEST_RESULTS.md` was not recreated as a duplicate authority.

2026-09-01 deployment-state synchronization: operator-owned release pointers
and bounded transfer cleanup are current in
`docs/system/DEPLOYMENT_AND_ENVIRONMENT.md`, `deploy/verify_release_state.sh`
and `deploy/cleanup_release_transfer.py`. The helpers are local/operator
tools only; no production host state or application data was changed.

2026-09-01 CI synchronization: `scripts/ci/changed-area-selector.mjs` and
its Node built-in test provide local changed-area feedback while preserving the
full release gate. The command is documented by the package scripts and the
backlog; it does not replace release quality jobs.

2026-09-02 knowledge closeout: README, documentation index, user-role contract,
release-safety contract, deployment record and improvement backlog now point to
the deployed multi-account source `7101f6a`. Authentication production UI
acceptance remains `NOT_VERIFIED` pending operator-run browser verification.
2026-10-02 帮助与运行状态扩展：当前合同归 `system/OBSERVABILITY_CONTRACT.md`；
接口入口归 `api-reference.md`，构建参数/不可变版本和独立镜像检查归
`system/DEPLOYMENT_AND_ENVIRONMENT.md`（`deployment.md`链接），专项入口归`testing.md`。
阶段验收、失败与未执行项仅记录于 `execution/SETTINGS_COMPLETION_2026-09-30.md`，
不将工作树结果当作生产或GitHub CI事实。新增功能没有新migration/包版本。
# Context migration additions (2026-10-02)

- `docs/system/CONTEXT_PACKAGE_CONTRACT.md`: current Context exporter/runtime contract, resource/integrity boundaries, private Continuation draft persistence/API, temporary canonical snapshots, validation worker, source binding, explicit adoption and private whole-package return lifecycle and dedicated online prefix reuse and implementation limits.
- `docs/execution/CONTEXT_MIGRATION_2026-10-02.md`: dated accepted scope, stage sequence, verification evidence and resume checkpoint.
- Bundle distribution follow-up: Context contract, API reference and deployment
  checkpoint now describe maintenance category, Root member inspection, default
  safety and source/distribution CI checks. Archive integration and browser/PG
  acceptance remain explicitly pending in the execution record and Project State.

- Bundle archive follow-up: `system/DATA_ARCHIVE_CONTRACT.md` owns the optional
  Skill archive extension, graph validation, complete-Bundle deduplication and
  transactional history restore; Context contract and deployment checkpoint link
  its scope and retain pending PostgreSQL/cleanup acceptance.

- Skill cleanup follow-up: Context contract and API reference now describe
  transactional history removal, private cleanup tasks, replay-safe physical
  deletion and account-deletion transfer; execution log records tested scope.

- Personal Bundle UI follow-up: Context contract records guarded replacement and
  post-write refetch; execution checkpoint owns the seven real-browser scenarios,
  screenshot review and explicit authenticated/PostgreSQL verification limits.

- Authenticated Bundle follow-up: Context contract and deployment checkpoint own
  the API-packaged fixed runtime and three-copy distribution check; execution
  record captures six real authenticated administrator/personal-preference flows.


- Context export options follow-up: Context contract and API reference own
  attachment/continuation policy semantics and validation freshness. Project State
  and the dated Context execution record distinguish focused browser/backend
  evidence from unfinished Reader, PostgreSQL and seven-stage acceptance.

- Direct-file correction: Project State and Context contract record the latest user
  decision superseding candidates/validation/adoption with three saved snapshots;
  API reference documents direct PUT; dated execution record separates obsolete
  browser evidence from acceptance of the revised workflow.

- Reader workspace/direct-return follow-up: Context contract owns the separate
  annotation-adjacent entry and member-only direct return; API reference records
  new task result semantics. Execution record separates passing scoped browser
  evidence from pending readable/editable views and full integration acceptance.

- Reader-first redesign: Context contract owns reading/source/edit behavior and
  in-memory conflict protection; execution record captures the user layout
  correction, design rationale and focused browser evidence with limitations.

- `planning/CONTEXT_MAINTENANCE_GUIDANCE_2026-10-03.md`: proposed threshold, nonblocking maintenance handoff and responsive/offline state contract; user review pending, not current implementation.

2026-10-03: Adaptive Import Contract now documents Normalizer Profile v1 recognition, private provenance retention and the unchanged JSON-required legacy preview boundary; 86-pass/1-skip evidence in the dated Context execution record.

2026-10-03: Context export direct-file alignment and partial-member read errors synchronized in PROJECT_STATE, Context Package contract and API reference; see the dated execution record for acceptance.

- `planning/SETTINGS_AND_SITE_UX_FOLLOWUP_2026-10-03.md`: user-approved settings cleanup scope, ordered deployment authorization and subsequent whole-site audit/fix requirements; pending implementation, not current product behavior.

2026-10-03: candidate API retirement/current supported endpoints and old-job retry behavior updated in PROJECT_STATE, Context contract, API reference and index; dated execution record includes service-test migration and PostgreSQL direct-save race evidence.

2026-10-06: Export lifecycle client closure, real browser/ZIP/file evidence and backup
component reuse/two-point retention documented in ARTIFACT_LIFECYCLE_CONTRACT,
deployment.md, PROJECT_STATE and EXPORT_RETENTION execution; production remains
5d48b68/0047 until a separately verified release. Off-site copies remain deferred.

`evidence/task-center-2026-10-06/` contains synthetic intermediate screenshots from
CI 37448984796/artifact 11406718713; the counter correction is not yet shown.

`evidence/task-center-2026-10-06/final/` contains the inspected final synthetic
375/768/1440 screenshots from CI 37453812341/artifact 11408998920.

`evidence/task-center-2026-10-06/release-provenance.json` records exact CI/source,
artifact ID, archive digest and image IDs. `production-acceptance.json` records
redacted real export/task checks, unchanged canonical data, healthy services,
retained backups and authorized old-image cleanup. The release is complete;
these are historical evidence, not permission to replay the operations.

2026-10-06: `execution/CONTEXT_EXPORT_INTEGRITY_2026-10-06.md` tracks the current
Context integrity/streaming stage separately from deployed Task Center code.
`execution/ux-audit-context-export-2026-10-06.md` and its evidence directory retain
the pre-fix synthetic reproduction and scoped test outputs. Current behavior belongs
to the Context Package and Artifact Lifecycle contracts; no protocol/migration or
semantic Current/Index policy change is introduced.

Context stage closure: `PROJECT_STATE.md` / `docs/index.md` now identify deployed
**b45f049** and CI **37470769275**. The dated execution record distinguishes the
failed first fixture run, final passing gates and actual production acceptance.
`ux-audit-context-export-2026-10-06-evidence/final/` holds six inspected synthetic
screenshots; `release-provenance.json` and `production-acceptance.json` retain
aggregate release/cleanup evidence, including the reviewed malformed-request
rejection and corrected post-cleanup source label. These completed operations must
not be replayed as instructions for a future release.
