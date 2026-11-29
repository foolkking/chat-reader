# 生产部署

<a id="fixed-target-append"></a>
**2026-11-30：固定目标追加的网关与升级。** v0.1.14 实际使用 `20261125_0065`；本候选将 `imports.total_bytes` 从 PostgreSQL INTEGER 扩到 BIGINT，须先完成带镜像和数据回滚点的完整维护。确认签名版本、API 与 worker 使用新代码且数据库已到 `20261130_0066` 后，才将 `deploy/nginx-fixed-append.location.conf` 安装为示例 vhost 引用的同名 snippet。保留现场其他路由及配置，先备份现有单条规则，`nginx -t` 后 reload。只对精确的 UUID 追加路径直连回环 API 并流式接收，不对整个站点关闭体积限制。检验未登录请求被拒、其他上传限制不变；隔离合成传输可用 `python3 scripts/verify-fixed-append-proxy.py`（Linux + Nginx）。不能以 HTTP 连接成功代替最终追加回执。回滚须恢复匹配的旧配置和一致的数据库备份，勿在已有超过 32 位范围的记录时强制缩窄字段。

[浏览器插件与设备登记](system/BROWSER_EXTENSION.md)对未登记实例默认关闭。从 `v0.1.5` 升级至当前 `v0.1.10` 涉及 `0062 → 0063 → 0064 → 0065`，必须走完整维护；只设置扩展 ID 不能升级旧服务。

可选的[网页升级与恢复](system/ONLINE_UPDATES.md)复用本手册的生产镜像、五组件备份与健康边界；首次接入是单独的维护操作。未接入实例继续使用下文原有流程。准备更新与确认重启分开，发布标签不触发部署。

**2026-11-26 20:22:30（北京时间）候选只读预检，未切换。** `king` 仍为 v0.1.10 / `0065`，未启用只读程序 profile。用实际 PG 大小、四业务卷及生产脚本的 262,144 KiB 余量计算，单是新备份至少需要 **6,807,368 KiB**，同盘仅余 **3,144,108 KiB**；尚未计入候选镜像、传输及其余量。两套旧备份保留，未停写或删除数据。须补足空间并按正式签名制品重新预检；不得沿用此下界作放行依据。候选使用[向后兼容的追加决策存储](system/BROWSER_EXTENSION.md#core-remediation-candidate)。

<a id="v0110-production"></a>
## 当前生产：v0.1.10 — 2026-11-26（北京时间）

`king` 已从 `v0.1.7` 升至 `7c4574b005d663a79e99698a2fa7d9eabf3e4cc4`，
数据库 `20261123_0064 → 20261125_0065`。运维通过已登记 API 身份调用宿主更新器，
完成网页更新所用的同一准备／确认流程；未重置管理员或替换实例配置。

| 核对项 | 结果 |
| --- | --- |
| 精确发布 | 分支 `45665830564/1`、标签 `45671364525/1` 均19/19；发布 `45671333305/1` 4/4。两次命令等待至少25分钟。API7415通过、原3跳过；独立归档导航12项通过。Release `458520473` 的7产物、签名、归档与GHCR一致。 |
| 清理及容量 | 逐项移除6个未使用且非恢复集的旧镜像、14标签，实际释放881.53 MiB。未删除业务卷、备份、日志或配置。正式包178,260,494 B；传包前可用8,188,224 KiB，完整预算7,645,684 KiB，通过后才继续。 |
| 准备与维护 | 下载验哈希6.448秒；全部在线准备54.560秒，24次登录页采样均200。此次迁移走完整维护：备份302.672秒；运维提交至观测成功375.126秒，宿主受理至观测成功358.265秒。是2秒间隔同源探测，不是浏览器点击录像，也不是精确停服时长。 |
| 上线复核 | 03:14:40观测成功；03:20:43再独立核对登录/健康200、匿名管理401、无票据进度404、目标镜像及worker心跳。PG容器、四卷身份、其他容器和配置摘要保持不变。没有宣称逐条检查线上全部正文。 |
| 插件 | 服务端API和worker已在只读事务中确认短码schema、名称搜索、续传、末尾追加及Context能力；两处未授权扩展入口401。桌面实际加载目录原位换为同ID的0.3.0，54文件逐一匹配；AppData的0.2.0/0.3.0重复交付目录清理，浏览器存储未动。用户仍需重新加载扩展、刷新来源页面。 |

**恢复与当前容量：** 本次新备份 `chat-reader-20261125T190912Z` 属于
`v0.1.7 / 0064`，五组件约3.87 GiB，已完整校验摘要、压缩流、归档和PG目录。
**尚未做新备份的隔离实际恢复**，因此保留原来已验证的
`chat-reader-20261125T023127Z`（`v0.1.5 / 0062`）及其程序、配置。
本机不能确认明文内存不落入未加密分页文件；没有据此强行恢复或转移生产数据。
当前共两套备份，最后观察可用3.66 GiB。不要为凑单份保留而删除唯一已经实际恢复过的集合。
后续先证明新集合可恢复，再做精确保留；下一次更新仍须重新预算。

0065不可直接切回0064程序，网页热回滚被禁止；故障时保留新写入，
由运维在隔离卷恢复旧备份及配套程序，不能覆盖在用数据库或卷。
原失败合并任务未自动重试。旧失败标签、测试及分发网络失败证据均保留。
两仓仍使用原分支，没有移动master、创建新分支或改保护规则。

[完整脱敏交付回执](evidence/merge-html-2026-11-25/v0.1.10-production.json) ·
[合并根因及验收](evidence/merge-html-2026-11-25/README.md) ·
[插件连接与重新加载](system/BROWSER_EXTENSION.md#安装连接撤销)。

<a id="v017-production"></a>
## 历史生产：v0.1.7 — 2026-11-25（北京时间）

`king` 从 `v0.1.5` 升至 `6da435a70f0485a116c84525da899bfd8f234434`。本次包含两步数据迁移和首次登记插件，运维经 SSH 执行**完整维护**，不是网页点击或 15 秒程序快换。受保护 PR #10 的合并树与 Reader 候选 `13efce9` 一致，未改规则或重写失败的 `v0.1.6` 标签。

| 核对项 | 结果 |
| --- | --- |
| 分发 | Reader 分支 `45439413814/1`、Fork `45364758606/1`；标签资格 `45526592309/1` **19/19**（API 7113 通过、原 3 项私有夹具跳过），签名发布 `45526548169/1` **4/4**。独立核验 Release `457574000` 的 7 个文件、两份 Ed25519 签名、四角色归档和两个 GHCR digest。 |
| 准备与维护 | 正式包 178,091,730 B，宿主机匿名下载并验哈希 **6.603 秒**，旧站在线。完整备份阶段 310.817 秒；运维开始协调至第一次公开验证新版 376.453 秒。从首次 503 到新版登录页与 API 的成功观测 **345.023 秒**（4 秒采样，不是浏览器点击计时）。不以隔离快路径成绩代替。 |
| 配置与数据 | 保留实例配置；仅将两个扩展选项接入原 Compose 的共享环境，并登记私有包的固定 ID。替换 Web/API/worker，数据库 `20261117_0062 → 20261123_0064`；PG 容器、四个业务卷、其他容器和代理不变，停写期间业务行数核对一致，worker 仍是 640 MiB。 |
| 对外可用 | **10:37:13** 读到新版 Web、API 的构建标识。独立复核：登录页及健康接口 200，未登录管理与设备接口 401，未持本次票据的进度请求 404。协调器用真实已运行的新签名版本重新登记；保留原 journal，不伪造网页更新历史。在生产未替用户授权设备或导入对话。 |
| 恢复 | 保留 **`chat-reader-20261125T023127Z`**（约 3.81 GiB）、对应 `v0.1.5` 角色镜像、已验签发行清单和原实例配置。无网络、临时 PostgreSQL 实际恢复到 `0062`（93 张表、154 个已验证外键）。四卷完整读回；相同组件沿用已恢复内容证明，不同组件逐条对照并隔离解出、读回新增或变化部分。确认后仅清理上一份更旧的数据备份；未删除生产卷或镜像。 |

**故障恢复：** `v0.1.5` 不直接接管已迁至 `0064` 的数据；没有网页热回滚。保留生产数据与新写入，先用此次停写备份和旧镜像在隔离卷恢复、与既有来源核对，再由运维决定何时切流。不得直接覆盖在用数据库或文件卷，也不要用最初登记的 `v0.1.1` 清单当作这次的回退版本。下次按实际容量和制品重新预检。

[本次脱敏生产回执（精确作业、镜像、恢复与时间）](evidence/reader-extension-append-2026-11-24/v0.1.7-production.json) · [安装、登录和设备撤销](system/BROWSER_EXTENSION.md) · [未成功的早期标签演练](evidence/reader-extension-append-2026-11-24/delivery-check.md#release-repair)。

<a id="v015-production"></a>
## 历史生产：v0.1.5 — 2026-11-22（北京时间）

`king` 在 **01:48:57** 经宿主机更新器从 `v0.1.4` 切到 `v0.1.5` / `b824ee949f03ec403e7e60beb677731c2fcff9c4`。导入可以在同一任务内按消息处理；生产 worker 仍为 **640 MiB**。在实际 API 和 worker 内分别核对了七个改动文件，不在生产写入合成数据。

| 环节 | 实际结果 |
| --- | --- |
| 发布 | 按单独授权通过 PR #7 合并，文件树与通过完整 CI 的 `160bff27` 相同，未改规则。受保护标签自己的资格 `44925538355/1` **19/19**（API 7086 通过、原 3 跳过）；签名发布 `44925521786/1` **4/4**。独立核验 Release `453859808` 的 7 个文件、两份签名、归档四角色与 GHCR 两个按 digest 固定的镜像。 |
| 在线准备 | 运维只替换签名工具包的必要文件，保留上一工具，不改环境文件、Compose、Nginx 或 journal。正式包 177,760,094 B，传包前需 7,458,243 KiB、可用 7,619,436 KiB。下载 **6.725 秒**，准备总计 **237.019 秒**；采样期间原登录页均为 200。 |
| 完整维护 | 本版修改 worker 和导入持久化，未签发仅换程序凭证。01:41:24 确认，至第一次通过同源入口读到新版登录页 **452.871 秒**；从首次观测到 503 至重新开放 **348.728 秒**。宿主阶段：准入 99.662 秒，收尾 11.081 秒，五组件备份 308.497 秒，切换 4.202 秒，健康 22.054 秒。时间来自生产同源探测，非浏览器点击录像。 |
| 独立复核 | 新版 Web/API 构建标识正确，匿名管理接口 401，无票据进度 404；worker 心跳正常，schema 仍为 `20261117_0062`。PostgreSQL 和另七个容器未重启，配置、挂载、七张业务表行数及四卷文件数和字节数不变。不等同于逐条核对每条线上消息。 |
| 恢复与保留 | 唯一数据备份为 `chat-reader-20261121T174318Z`（配套 `v0.1.4` 镜像）。在同一 PG 镜像配置和层的无网络实例中重新恢复，93 张表、154 个已验证外键。imports／offline 压缩包与已恢复版本完全同摘要；exports／assets 各成员内容和元数据均比对，变化目录另在本机恢复。本次不声称从头提取了所有未变文件。旧数据备份的 8 个文件仅在上述验证后删除，释放 **3.77 GiB**；未删 Docker 镜像、业务卷或用户数据。 |
| 快路径边界 | GitHub 隔离机 30 对签名程序切换／回滚全部通过，最慢确认 **9.560／9.406 秒**，可见终态 **12.753 秒**。`king` 已装兼容工具，但**没有启用只读程序 profile**，不以此承诺生产下次 15 秒。见[另行接入条件](system/ONLINE_UPDATES.md#首次启用仅换程序独立维护窗口)。 |

01:59:37 的只读容量复查：可用 **7,334,508 KiB**，已留镜像的完整操作预算 **7,110,160 KiB**。若下次包及展开大小与这次相同，完整路径传包前仍约差 **121 MiB**。这是假设，不是下一版的准入或要求删除唯一备份。

[本次脱敏回执：精确 CI、分发、生产升级及备份](evidence/import-units-2026-11-21/v0.1.5-production.json)。

<a id="v014-production"></a>
## 历史部署：v0.1.4 — 2026-11-21（北京时间）

`king` 从 `v0.1.1` 切换至 `8d093ef59a488b3c4820b6a26575f79120c1b8de`，数据库保持 `20261117_0062`。正式 Release `452957063` 的签名包与资格制品字节一致，并独立核验 GHCR。首次标签资格失败；新的完整资格 `44772266798/1` 19/19 及发布 `44765766532/2` 3/3 通过。[含两次资格、签名、镜像及逐阶段时间的回执](evidence/search-reading-2026-11-20/v0.1.4-production.json)。

| `king` 实际操作 | 结果 |
| --- | --- |
| 在线准备 | 只用独立验签工具包更新宿主机的 Docker 扫描适配器；不重启服务、不改配置。只移除已过期、未部署、无容器引用的 `v0.1.2` 四个镜像标签。177,728,609 字节下载验哈希 **6.497 秒**；含准入、验包、预装共 **309.229 秒**，旧服务在线。 |
| 确认到开放 | 02:14:08.689 通过已安装的 API 桥发起；02:23:18.428 首次重新观测到登录页 200。**549.739 秒，未达到 15 秒目标**。其中准入 115.730 秒（仍在线），停写备份和验证 392.150 秒，镜像切换阶段 4.129 秒。首个维护 503 到重新开放实测约 431.539 秒；不能把镜像切换或 `/api/health` 提早返回 200 当成整站恢复。 |
| 独立复核 | 02:26:53 验证 API／登录／资料库 200、匿名管理路由 401、无授权进度 404；worker 新心跳、镜像、受保护配置和挂载正确。7 张业务表行数、四卷 4,339 个文件的数量及总字节与升级前一致。PostgreSQL 和其余 7 个容器未重启。不等于在生产用真实账号或手机验证阅读体验。 |
| 恢复与空间 | 新停写备份 `chat-reader-20261120T181619Z`（与 `v0.1.1` 程序配套的五组件）已独立校验，尚未在隔离环境完整恢复。曾实际恢复的旧备份和配套镜像仍保留。02:28:29 只读预检下次操作：`--retained-images` 需要 **7,110,916 KiB**，可用 **3,290,120 KiB**，拒绝；这不是本次升级失败。下次先扩容，或隔离恢复新备份后单独整理旧恢复点，再按实际制品复查。 |

对照而非生产承诺：同次 CI 的隔离浏览器演练从点击到升级健康 **7.267 秒**、回滚健康 **7.558 秒**；没有在生产演练回滚或还原数据库。

**后续保留更新，2026-11-21 21:53 +08:00：** 上表是部署当时的状态。
新的五组件恢复证明已核对，随后按授权删除旧 `chat-reader-20261119T182358Z`；
当前只保留 `chat-reader-20261120T181619Z` 及配套 v0.1.1 回滚镜像。
未删除用户数据或镜像，服务和配置未变；独立 SSH 重新校验八文件、镜像和健康通过。
可用约 6.96 GiB，现存镜像参考预算通过，**新归档的传输及展开仍须重新准入**。
[恢复方法、清理守卫和精确容量](evidence/import-units-2026-11-21/backup-retention.json)；
重复下载未完成的部分没有算作恢复成功。
22:23 又完成两份过期程序备份归档清理（非 Docker 镜像），启动前按 `54d6764`
精确候选包重算：可用 7,640,012 KiB，需 7,458,246 KiB。余量不足以保证未来
数据变化或新制品，正式准备/确认必须再检查。

<a id="v011-production"></a>
## 上一生产版本：v0.1.1 — 2026-11-20（北京时间）

| 项目 | 已核验结果 |
| --- | --- |
| 发布 | 精确提交 `1d1a3c759e11c82f02865bd0c3359c9fbeaa2eba`。首轮 `44568680941/1` 在 GHCR 推送失败；完整重跑的资格 `44576778073/1`（19/19）和发布 `44568680941/2`（3/3）成功。01:57:41 公布正式 Release，6 个资产；没有移动失败标签。 |
| 制品 | 对独立取得的发行方公钥验证两份 Ed25519 签名；正式镜像包 177,685,219 bytes，与资格制品相同，SHA-256 `f53f1c36f6e2017904df0dd07a27928bb02d408d3d6fafb6c62a9a11449d0bdd`。GHCR 的 API、Web 标签和不可变 digest 均已匿名回读，比对了配置和所有 RootFS 层标识。 |
| 上线 | `king` 传包前可用 8,224,480 KiB，实际预算 7,448,625 KiB；保留全部余量。先验包、预装镜像，停写前再核容量。停写备份后核对 91 张业务表、四卷 4,289 个文件；只读审核 3,237 个附件对象、零问题。只替换 API、worker、Web；无迁移、管理员重置或配置覆盖。 |
| 健康 | 02:34:30 切换指针，02:36:50 备份后独立复查通过。API/Web 健康，新 worker 心跳有效；TLS 健康接口 200、未登录管理接口 401、内部诊断 404。PostgreSQL 和另外 7 个容器未重启。 |
| 保留 | `king` 只留部署前停写备份 `chat-reader-20261119T182358Z` 和对应 `26b35501/0062` 的回滚镜像。实际隔离恢复通过：93 张表、91 张业务表全列指纹、四类归档的 4,289 个文件。随后按授权删除 11 月 18 日的服务器旧备份，释放 3.60 GiB；03:48:16 独立复核通过。见[恢复与清理回执](evidence/online-update-2026-11-18/king-backup-retention-2026-11-20.json)。 |

**实测分开看：** 隔离浏览器演练下载 0.670 秒，确认到健康 11.756 秒，回滚到健康 12.240 秒。生产是首次手动接入版本：
SSH 传输和落盘 326.94 秒，开始替换到三服务核验健康 127.11 秒，含停写备份与数据比较的维护窗口约 12 分 32 秒。**生产未达到 30 秒/15 秒目标。**
这三个时段不是用户可用性连续探针的测量，不把首次手动部署当作网页升级的 SLA。

**后续网页更新接入已完成。** 02:36 的签名包手动部署未改 Nginx 或接入特权更新器。随后用独立 root 私有目录接入，03:17:15 复核：管理员更新桥可检查签名稳定源，未发现高于 `v0.1.1` 的版本。没有发布新标签或再次升级。
**下次维护 `king` 时不要从旧可写工作树运行 Compose。** 查看[有效配置、手动入口与当前磁盘余量](system/ONLINE_UPDATES.md#king-enrollment)。[原版本发布回执](evidence/reader-media-motion-2026-11-19/v0.1.1-production.json)与[后续更新器接入回执](evidence/online-update-2026-11-18/king-enrollment-2026-11-20.json)分别记录；以下均为历史记录。

## 最新保留状态：本机隔离恢复与单份服务器备份 — 2026-11-19

23:05:51 +08:00，按用户明确授权，仅删除服务器的 `chat-reader-20261116T124202Z`
八个备份文件，释放 3,807,744,000 bytes。完整旧数据及配套镜像先在本机 EFS 加密、
私有 ACL 目录收存并逐字节核对；未传到 `fool`。服务器只留 `chat-reader-20261118T075837Z`。
保留点在本机独立 PostgreSQL 16.15（原转储工具 16.14）真实恢复：93 表、91 业务表指纹、
外键和偏好一致；四个独立 Linux 目录的 4,155 文件、4,063,395,697 bytes 解包、逐文件
SHA-256 和归档元数据一致。镜像 config 和实际解压 layer diff_id 也已验证。
这不是对真实账号的整应用／worker／HTTPS 恢复验收，亦不是在 `king` 演练。

23:15:03 +08:00 独立复查：仍为 `26b35501/0062`，三服务及 PostgreSQL 正常、worker 心跳有效；
可用 8,465,829,888 bytes。没有停服、迁移、部署、覆盖配置或删除业务卷。
此余量不是下一制品的容量准入。现役 schema0062 不能直接搭配保留点的7134/schema0061镜像回退。
原镜像和加密历史副本保留到新部署健康、恢复与保留条件重新确认后再处置；
不得将下方历史的“两份服务器备份”描述重放为当前状态。
[脱敏恢复、校验、清理与独立复核证据](evidence/reader-media-motion-2026-11-19/local-recovery-and-retention.json)。

最新候选 `a3512d7` 的普通完整CI `44551142239/1` 19项全绿，实际包独立核验通过。
23:36:39 +08:00按当前数据库和四卷、原三个headroom加预上传字节预算：需7,416,571KiB，
可用8,267,060KiB，余850,489KiB。仅只读预览，没有传包、加载或停写。
PR #2仍被`br`的更新限制阻挡；未创建正式签名Release，保留`v0.1.0`历史失败标签不动。
放行PR以后，正式标签仍需独立完整资格、更新器演练和签名发布；不能将普通CI当作发布成功。

## 历史生产：26b35501 / schema0062 — 2026-11-18

16:13:43 +08:00原子更新发布指针；16:17:38独立备份复核、16:18:42新鲜运行态／TLS复核通过。
精确制品绑定26b35501/44235842239/attempt1；CI成功来源为用户确认与本地精确制品证据，
Git SSH仅核验refs，没有浏览器CI查询、凭据输出或token替代。原容量余量未降低。
先停写排空、只读核验3,088附件对象，再创建独立7134/0061备份，执行精确0062迁移，
核对91表既有列摘要、预期偏好回填和四业务卷，最后启动匹配API／worker／Web。
PostgreSQL、七个其他容器、生产env／Compose／Nginx及保护文件保持不变。
worker仍640MiB内存／1280MiB内存加swap总上限／45秒stop timeout。

仅删除两份已批准的旧镜像传输包（分配空间338MiB），不删镜像标签或业务资料。
保留`chat-reader-20261118T075837Z`和原`chat-reader-20261116T124202Z`两份重验备份；
无直接旧worker回退指针，不自动downgrade或追加清理。最终可用3,151,036KiB。
[完整脱敏证据](evidence/navigation-search-import-2026-11-17/production-release-26b35501.json)
保留最初保护比较失败和无效容量预览；产品体验、真实设备和生产备份恢复演练仍未验收。
下方为历史操作记录，不是重放部署或继续清理的授权。

## 历史生产：71342129 / schema0061 已部署并独立核验 — 2026-11-16

生产指针已于2026-11-16 21:46 +08:00原子切换到71342129；21:49独立核验精确镜像、
API/worker/Web配置与健康、worker心跳、HTTPS/TLS/匿名边界、备份及八个保护文件通过。
未执行迁移，schema仍为20261112_0061；worker仍为640MiB memory/1280MiB swap/45秒停止。
部署和CI技术证据见[71342129发布回执](evidence/reliability-2026-11-16/ci-zip-markdown-production-release.json)。
用户产品验收尚未由Codex执行。接续工作是审查并实测CI调度优化，不重复本次发布或镜像加载。

## 部署前状态记录：ZIP完整CI通过、fresh发布曾等待容量（历史）— 2026-11-16

用户暂缓CI优化，先修任意辅助子目录Markdown附件默认误作对话的问题。
[源码合同](system/ADAPTIVE_IMPORT_ARCHIVE_CONTRACT.md#markdown-resource-selection--source-candidate-2026-11-16) /
[唯一台账](system/SMALL_HOST_IMPROVEMENT_STATUS.md)记录本候选及回归边界。
71342129已选择性提交/推送，空quality source的普通完整CI43820675687 attempt1
六job全绿，57分47秒；新真实55分钟双时钟等待及
[独立制品核验](evidence/reliability-2026-11-16/ci-zip-markdown-independent-release.json)
已完成，不重复派发或等待。schema仍0061，无新迁移。
2463的63/64/74/75已完成且绑定旧前态，不能重放给本候选；必须新容量、
先阻断新写入，再等活动任务自然完成/旧租约释放；fresh无active且真实idle后
才停worker。新独立五组件备份、完整零issue SHA审计、只读0061、精确镜像及独立
运行健康；不终止新导入、清队列/volume或覆盖env/dirty checkout。
[本轮清理、容量拒绝与现役恢复](evidence/reliability-2026-11-16/ci-zip-markdown-production-resumption.json)
记录两项具体清理获确认并完成、191条journal及完整保留备份独立复核。
7134暂存/hold通过，镜像加载一次且完整config/RootFS核验通过，但原容量门禁拒绝。
18:56三个原2463/0061容器恢复，任务屏障撤除；19:02独立健康/配置/八文件复核通过。
最新available6,808,376KiB对required6,840,568KiB，仍差约31.4MiB。仅提议删除本轮
已完整保留在本机且服务器镜像已加载的169.4MiB传输包，尚未获新单独授权。
唯一11月16日旧备份、全部镜像/数据/日志/八文件不动；没有新备份、候选clean
附件审计、migration或候选应用启动。该旧备份来源3564cbf/0060，不能代替
现役2463/0061的新独立停写备份。部署成功后才恢复隔离CI优化，产品验收归用户。
恢复后的启动时间已变；下一轮须新baseline/cycle和已加载镜像接续协议，
不重放原hold/load、再次docker load、伪造load成功或直接执行旧backup/rollout。
[清理前readiness](evidence/reliability-2026-11-16/ci-zip-markdown-production-readiness.json)
和所有失败原字节保留，不将其旧“待确认”改写成新的执行回执。
[受限清理候选](evidence/reliability-2026-11-16/ci-zip-markdown-cleanup-controls.json)
最终Linux74/0skip、实际Python3.6.8宿主20项重叠纯控制通过，旧失败保留。
宿主不支持dataclasses/fromisoformat/scandir(fd)，使用stdlib模型、严格UTC及
listdir(fd)，不安装backport。17:26清理前只读元数据预检仍容量拒绝；其确认false，
预测约89MiB余量不是实际清理或准入。获确认后仍需fresh计划/完整备份核验，
不重放旧预检或让本机fixture代验生产；实际后续结果以本轮新回执为准。
[最终专项615/6、ZIP98及PG36/0skip](evidence/reliability-2026-11-16/ci-zip-markdown-verification.json)
已通过，独立测试库停止且资料保留；这是完整CI之前的本地检查点，不继承
2463的CI/镜像、停写快照或发布阶段，也不替代新的制品和运行准入。

## 上一发布已完成（接续CI优化随后暂停）— 2026-11-16

最新指示覆盖下方历史“确认派发后暂停”：修复、验证、选择性提交/正常推送，
以空quality source派发普通完整CI，从新等待器起真实等55分钟后自行查看；
失败继续修复，全绿且独立核验新制品后部署，部署后再优化CI耗时。
用户负责产品验收；全部自动质量、320/640MiB无swap、制品及原生门禁保留。
部署前重新检查容量、停写备份、旧执行/租约释放、0061迁移与精确镜像，
部署后独立核对运行健康。不清理生产、不重放来源、不建自动安排。
2463f298/43737444629完整CI和独立制品通过，58分03秒；随后获单独批准的
63停写/可逆隔离/零issue SHA审计/新五组件备份、64精确0061迁移、74续跑及
75原子发布指针均已完成。84独立复查在11:50 +08:00通过，现役
**2463f298/20261112_0061**。65的Compose null继承误判和70的完整HostConfig
Mounts数组顺序误判已定点修正；真实配置/挂载选项不放宽，原失败回执保留。
74只启动剩余Web，没有重建已健康API/worker；不重放发布或重启旧worker。

保留原`chat-reader-20261110T155821Z`（source865b0a6）及独立
`chat-reader-20261116T024231Z`（停写source3564cbf/schema0060，关闭去重）；
后者五SHA、四gzip/tar及PG TOC已验证，没有与旧备份共享hardlink。
原8文件共3,359,426 bytes可逆保全，inode/元数据不变，保护目录不受自动清理。
生产worker仍640MiB memory/1280MiB swap，不能冒称生产无额外swap。
指针保留原三keys、uid/gid/mode、根软链接及旧字节，没有旧worker直接回退。

用户写入已恢复；79/80的停写全卷恒等假设失败不是当前发布失败。83完整验证
原871 imports/1,141,001,405 bytes仍在新备份；不恢复随后缺失文件或干预新任务。
[独立发布证据](evidence/reliability-2026-11-16/ci-cold-merge-production-release.json) /
[历史阻塞](evidence/reliability-2026-11-16/ci-cold-merge-production-held.json) /
[唯一台账](system/SMALL_HOST_IMPROVEMENT_STATUS.md)。
下一步是CI调度优化及新完整CI实测，不是再次部署本候选。用户产品验收不改标；
未来发布仍需新容量、停写备份、schema/job兼容与精确镜像/独立健康准入。

## 前一普通完整CI授权 — 2026-11-14（历史：确认派发后暂停）

用户在最新仅镜像取证失败后允许直接提交普通CI，由同一次运行完成构建。
选择性提交/正常推送并只派发一次原release工作流，quality source为空；
四项质量及全部内存/镜像/独立制品门禁重新执行，不复用旧结果或扩展来源链。
确认唯一新run身份后立即暂停，不等待/轮询/安排/取消/部署。随后独立
`ci-full-quality-dispatch.json`记录实际候选/run，存在后不得重复派发。
b84ac1d/43599055418未执行镜像/内存、制品0；本地GET容错/完整模式控制通过
不是CI或发布验收。生产/长期PG/配置/用户资料/volume及唯一备份未复查或操作。
[当前发布合同](system/RELEASE_SAFETY_BASELINE.md#ordinary-full-ci-after-image-only-failure--2026-11-14) /
[唯一台账](system/SMALL_HOST_IMPROVEMENT_STATUS.md)；后续仍需fresh发布准入。

## 前一精确selector修复（历史，唯一镜像CI已失败）— 2026-11-14

用户已单独批准精确测试夹具/固定来源链修复、选择性提交/正常推送和一次仅
镜像CI。固定4481→74f→单一直系候选与原质量来源43578495558不可替换；
原37控制/补丁、全部质量/资源/制品边界保留，仅追加34控制及两处depth3。
本地71策略/Node77与真实Git证明通过，不是CI镜像/内存或生产验收。
提交后须实际官方来源/已提交Git的CLI预检，再核对远端HEAD及去重派发。
确认唯一新run即暂停，不回查/等待器/安排/取消/部署；新独立
`ci-image-only-selector-dispatch.json`存在后不得重复提交/派发。
[当前发布合同](system/RELEASE_SAFETY_BASELINE.md#authorized-selector-fixture-repair--2026-11-14) /
[同一台账](system/SMALL_HOST_IMPROVEMENT_STATUS.md)。
生产、长期PostgreSQL、配置、用户资料和唯一备份未复查或操作；仍须后续
fresh发布准入，产品/实体设备/灾备剩余验收由用户完成。

## 前一镜像补跑失败（历史，当时未获准再次派发）

74f4636/CI43591310367在新增Node控制步骤失败，未构建镜像/运行内存门禁，
没有制品或部署。独立Git夹具修正仅本地验证；原一次派发授权已用，
当前来源策略未扩大，新的仅镜像提交/派发须单独审核和授权。
详见[唯一台账](system/SMALL_HOST_IMPROVEMENT_STATUS.md)；生产和唯一备份未动。

## 前一仅补跑镜像授权（历史）— 2026-11-14

最新用户批准：4481fa3/43578495558的四项质量成功可在严格源码等价下复用，
只修镜像控制平面的null状态脚本，不再重复完整质量矩阵。该次资源报告
不完整/false，没有可部署镜像；全部原内存/镜像/独立制品门禁必须新跑。
新候选OCI与原质量SHA/run/attempt分开证明，不将补跑伪称新完整CI。
默认完整六job与全部用例界限保留；一次性输入/源码边界和消费者验证见
[发布合同](system/RELEASE_SAFETY_BASELINE.md#authorized-image-only-control-plane-repair--2026-11-14)。
确认唯一派发后立即暂停，由用户反馈，不轮询/等待器/安排/取消/部署。
生产、唯一备份与schema不变；此授权不豁免后续fresh发布准入。

## 前一CI完成耗时观察（历史）— 2026-11-14

按用户最新指示，修复后选择性提交/推送，只派发一次完整精确源码CI，
确认派发即暂停，由用户反馈结果；本轮不等待、轮询、建立安排或部署。
发布及其复用的阅读比较workflow均不设自定义job/step总限时，仅受
GitHub托管runner每job六小时的平台上限约束，并非真正无限。
测试/worker/PG/内存/逐帧安全边界不变；新的耗时与退出码证据见
[测试合同](testing.md#platform-default-ci-completion-timing--2026-11-14)。
较早的11月13日发布授权保留，但不覆盖本轮“派发后暂停”的执行边界。
用户反馈后仍须核验全部新CI门禁/精确制品，以及届时的容量、停写备份、
旧租约释放、迁移和运行健康；不能继承失败run的局部成功。

## 11月12日本地可靠性候选（未部署）

0061新增单执行控制及附件字节清理完成回执。获授权并通过精确源码CI后，
停止旧worker/写入，核对租约释放，以候选镜像迁移，再启动匹配API/worker。
不混跑新旧worker、不在执行中降级；worker停止宽限45秒。监督及执行子进程
共同计入原320/640MiB无swap门禁，不提高预算。
详见[环境合同](system/DEPLOYMENT_AND_ENVIRONMENT.md)。
11月13日最新指示已授权提交/推送、完整CI及通过后的部署，用户负责剩余验收；
仍不得放宽自动门禁、停写备份和迁移检查，不包含生产清理或资料重放。
唯一好备份继续保护，没有宣称已完成宿主备份恢复演练。
执行进度只维护[同一台账](system/SMALL_HOST_IMPROVEMENT_STATUS.md)。

## 当前生产与单份备份 — 2026-11-11

现役 **3564cbf**，精确CI **42828329240**已核验并部署；schema0060未变。
维护：11月10日23:57:46至11月11日00:08:06 +08:00。
按用户在只读报告后确认的A–D及“只留一份”执行清理，最后保留
**chat-reader-20261110T155821Z**（11月10日23:58:21）的五组件停写备份。
00:25:28复核仅一份，SHA/tar/PG TOC通过；并非恢复演练或异地副本。
当前3564cbf镜像及唯一备份匹配的865b0a6恢复镜像/归档保留；
其他已批准的两代镜像、两包归档与三份旧备份已删，release审计材料保留。
恢复旧数据需隔离核验，不存在直接旧worker回退指针。

API/Web/PG健康、worker心跳正常，原配置/PG/其他服务保全；严格零错误复核
因随后一条无效静态Server Action请求日志失败，已单列警告，未伪报零异常。
末次清理空间快照9,160,016KiB可用（约8.74GiB），不是未来容量准入。
常规备份helper默认保留两份，**本次一份是明确授权的有界人工收尾**，
没有改为定时清理或自动降低未来保留数。下次发布仍需新容量预检，
先建立并验证新备份，成功后再按届时授权收敛数量。
[完整回执](execution/RECOVERABLE_OPERATIONS_RELEASE_2026-11-11.md)。
下方所有旧“当前”、备份数量与未清理记录均为历史快照，本节优先。

## 当前生产：阅读交互与缺附件 ZIP — 2026-11-09

精确 **865b0a6** / 完整CI **42594459199** 已独立核验并部署。
最终维护18:48:16–18:55:46 +08:00，18:56:43运行态、19:01:13保全复核通过；
schema **20261108_0060**只读核验不变。新备份 **chat-reader-20261109T104840Z**，
三份备份及三代12个role tag全部保留，原配置/PG不变，未清理。
首次停写因任务检查器的Mount数组顺序和JSON表示误报中止，安全恢复旧容器后
修正检查器并新预检/备份重试；没有忽略实际挂载差异。记录见
[回执](execution/READING_INTERACTION_ZIP_RELEASE_2026-11-09.md)。
挂载摘要必须先按完整对象稳定排序，JSON往返表示须一致，真实路径/权限变化仍拒绝。
最终7,819,320KiB可用/81%使用仅为快照；不授权清理或降低未来预算。
无直接回退：新缺失资源目录/附件可能已写入，旧worker兼容性不能假定。
以下部署/候选/授权状态为各自历史检查点，本节优先。


## 当前生产：有界 ZIP 与阅读工具 — 2026-11-09

精确 **d61b9c6**，完整CI **42522644855** 六项、五份制品与五例
真实内存门禁独立通过。维护 **05:55:56–06:03:02 +08:00**，
06:03:30独立运行态、06:06:22备份/保全复核通过。
新五组件备份 **chat-reader-20261108T215622Z** 验证后升级单一
head/current至 **20261108_0060**，仅替换三个应用，无生产构建。
原env/Compose/Nginx、PostgreSQL和其余七个容器不变。
两份备份及两代八个role tag保留，未清理；旧worker不识别v2草稿，
**没有直接回退指针，不能自动回退或downgrade**，失败先停写并前向恢复。
最后空间快照10,756,356 KiB可用（74%使用）；未来仍需新容量预检。
完整数字、镜像、迁移和未验收边界见
[回执](execution/BOUNDED_ZIP_IMPORT_RELEASE_2026-11-09.md)。
以下旧候选/生产/清理段落仅代表各自历史日期，不再代表当前发布授权。


现役发布只取本页顶部与 [Project State](../PROJECT_STATE.md) 的版本指针。
下方带日期的已部署/未部署/准备状态均为历史检查点，不是新的执行授权；
下一次发布仍需独立精确源码 CI、容量预检、停写备份及验收。

**2026-11-08导入候选发布前置（未授权部署）：** API/worker之前先升级
候选单一head `20261108_0060`（两个queue表nullable `next_run_at`和索引）。
`IMPORT_BOUNDED_ZIP_ENABLED`默认true，旧小ZIP/标准JSON保护保留。
须通过原320 MiB和新4例真实内存门禁，独立核验`bounded-zip-memory.json`
精确源码、无swap/OOM/restart、≤64 MiB增量、消息/附件计数及哈希。
这些门禁尚未运行，现役仍0059。关闭开关只在新代码上退回标准准入，
旧镜像不能读取v2草稿；必须停写、排空/冻结任务和核验兼容性，禁止自动
回退/downgrade。见[候选记录](execution/BOUNDED_ZIP_IMPORT_2026-11-08.md)。

## 当前生产：图片自然排版 — 2026-11-07

精确 **`897ba788fd89e18c9634ca2271ba6146339939a0`**、CI **42371615326**
六项 job 和五份官方制品独立核验通过，随后获“成功，部署”授权。
维护 **21:31:35–21:38:56 +08:00**，**21:39:40** 独立运行态复核通过；
**21:40:37** 完成备份/保全复核。当时生产／直接回退为 **`897ba78`／`9cf235f`**；
后续 11 月 8 日经用户单独授权仅留当前镜像，不再保留直接本地回退。
schema 单一 head/current **0059** 不变，无 migration。

新停写五组件备份 **`chat-reader-20261107T133202Z`** 的 SHA、PG TOC、
四个 tar 流验证及独立复验通过。候选镜像只读附件核验 **390/390 SHA**、
零问题；仅以 `--no-build --no-deps --pull never` 替换 API/worker/Web。
原环境/Compose/Nginx、PostgreSQL 身份和启动时间不变；健康、精确镜像、
HTTPS、匿名拒绝/隐私、启动日志及 OOM 检查通过。

两次停服前的回执类型/UTC 格式拒绝均保留；未改生产配置、未降低内存/
容量门槛。实际维护前容量 **5,877,764 KiB 可用 ≥5,124,155 KiB 需求**。
发布后原快照为 **92% 使用、3,457,056 KiB 可用**，当时未做清理。
11 月 8 日独立授权清理完成，**01:42:13 +08:00** 复核为 **66% 使用、
13,680,388 KiB 可用**，较清理前增加约 **9.78 GiB**。仅留最新重验备份、
当前四个 role tag 和镜像包；旧备份/镜像/传输包、四个闲置 VS Code 版本、
DNF 和超过七日的闲置构建缓存已清理。发布凭证/脚本保全，日志/业务数据/卷
及其他服务未动，无重启。旧回退指针已归档，现有 verifier 返回 `rollback_revision=none`。
旧版本恢复须重新获取并核验精确镜像，不能直接重放旧回退指针。
本次仅留一份本机备份，不代表冗余或异地恢复。未来仍需新授权与容量准入，
不能自动 prune、改长期保留策略或降低下次预算。
认证生产 UI、真实 ZIP/离线更新和生产备份恢复仍未验收。
见[本轮发布回执](execution/IMAGE_NATURAL_FLOW_RELEASE_2026-11-07.md)及
[后续清理回执](execution/KING_STORAGE_CLEANUP_2026-11-08.md)。

## 上一生产：图片展示与阅读稳定性 — 2026-11-06（历史）

精确 `9cf235f3730aae0f3ae747fe0e36763056a624c0` 的 CI `42217357688`
六项及五份制品独立核验通过，随后用户单独授权部署。维护
**22:00:46–22:07:48 +08:00**，**22:10:03** 独立运行态复核通过。
新停写五组件备份 `chat-reader-20261106T140111Z` 已验证并独立重查；
仅用 `--no-build --no-deps --pull never` 替换 API/worker/Web。
生产／直接回退为 **`9cf235f`／`67e6336`**，单一 head/current **0059**
不变；仅只读检查，无 upgrade/downgrade 或回填重跑。

Web 14/14 门禁、阅读 23/23 与 64 条轨迹、精确镜像内存门禁均通过。
健康、镜像身份、HTTPS/权限/隐私、日志/OOM 及原配置/PostgreSQL 不变通过；
认证生产 UI 和真实用户资料操作仍未验收。部署最初保留四份备份和十六个
role tag；随后用户另行授权，仅删除两份旧验证备份和八个无容器引用旧标签
（四个 image config）。保留 11 月 6 日／11 月 5 日两份重验备份及
`9cf235f`／`67e6336` 全部 role tag。没有删除资料、卷、镜像归档或发布证据，
没有重传用户 ZIP、新建/恢复安排或重启服务。
22:53:09 +08:00 独立复核通过，**85% 使用、6,167,416 KiB 可用**，
文件系统可用空间增加约 **2.18 GiB**；
后续发布必须重新容量准入，不能套用本轮空间或擅自清理。详见
[本轮发布回执](execution/IMAGE_READING_STABILITY_RELEASE_2026-11-06.md)。

## 上一生产：综合优化与恢复一致性 — 2026-11-06（历史）

精确源码 **`67e63364f794d2b6d820eb8502ead9010c76f4bd`** 的完整 CI
**`42043078359`** 六项与全部制品门禁通过。用户随后独立授权部署；
维护窗口为 **2026-11-06 00:04:37–00:12:00 +08:00**。
新五组件备份 **`chat-reader-20261105T160504Z`** 验证后升级
**0058→0059**，仅以 `--no-build --no-deps --pull never` 替换三个应用服务。
52/52 私有搜索回填已提交；健康、精确镜像、HTTPS/拒绝/隐私、日志/OOM
及独立复核通过。生产/保留回退镜像为 **`67e6336`/`be58b12`**。

PostgreSQL 身份/启动时间、现有 env/Compose/Nginx 和停写期间 canonical
行数未变。未生产构建、清理备份/旧镜像/用户资料或重传原始 ZIP。
`be58b12` 不识别新回填 job；失败后不得自动 downgrade 或启动旧 worker。
回退前停写并重新审查 schema/job/data 兼容，必要时前向修复。
原用户 ZIP、真实 47 对话离线更新和认证生产 UI 仍待用户侧验收。
完整证据见[本轮发布回执](execution/RECOVERY_CONSISTENCY_RELEASE_2026-11-06.md)。

## 上一生产：小内存 ZIP 导入恢复 — 2026-11-04（历史）

精确源码 `be58b12b191e9f0fa4010f8ed4293781fec01157` 的完整 CI
`41737744696` 六项全部通过，且在 50 分钟读取门槛后确认。官方制品
`13282163237` SHA-256 为
`8503d136eeed056b51d7d6b1b69f7f4f3c1f440d52342e3668ffb3cd5d83808b`。
生产当前／直接回退为 `be58b12`／`3b839dc`；API、Web、PostgreSQL healthy，
worker `alive_idle`。数据库单一 head 保持 `20261030_0058`，没有 upgrade
或 downgrade。CI OCI digest 已沿 linux/amd64 manifest 和 config 完整核对，
服务器 Docker image ID 的不同表示不是镜像不匹配。

备份保留最新两份：`chat-reader-20261104T004004Z`、
`chat-reader-20261103T155702Z`。经授权删除四份更旧备份，并清理三个过期
revision 的 12 个无容器引用应用镜像标签；当前和直接回退标签保留。
备份解除链接 **2,926,529,217 bytes**，发布清理后检查时可用空间 **9,385,372 KiB**
（磁盘使用率 77%）。没有删除 volume、用户资料或数据库，也没有全局镜像 prune。

部署后服务恢复写入，聚合数据计数有变化；没有执行数据恢复或回滚，也未把变化
误报成完全不变。已观测到新 import/message 数为零；其他会话、附件、版本及离线
产物计数变化详见[本轮发布记录](execution/SMALL_ZIP_MEMORY_RELEASE_2026-11-04.md)。
原始用户 ZIP 未被静默重试，尚待用户显式重试确认。认证生产 UI、用户侧 47 对话
离线完整更新、持续负载和隔离恢复演练仍未验收。

## 上一生产检查点：Reader、富 Markdown 与 Adaptive ZIP — 2026-11-04（历史）

`3b839dc` 的验收过程与当时数据边界见
[上一轮发布记录](execution/READER_ZIP_RELEASE_2026-11-04.md)。

## 更早生产检查点：阅读／离线可靠性与安全清理 — 2026-11-01（历史）

前一精确版本 `4b4f34f` 已于 2026-11-01 接受；安全清理释放约 7.66 GiB，
schema 0058 未变。其完整备份、旧版 Context 审计误分类后的恢复及独立复核见
[历史发布记录](execution/DEPLOYMENT_PREPARATION_2026-11-01.md)。

## 历史生产：24 项有界功能全部发布 — 2026-10-30

精确源码 **`127eae589ae3f9703d9a3dbf9bbf04a4f2a178d5`** 的完整 CI
**`41041436271`** 五项通过，首次读取晚于派发后 50 分钟。官方制品
**`12974040048`** 的 ZIP digest 与独立 OCI／源码／Web revision 检查通过。
维护 **11:41:59–11:52:12Z**，只停应用写入，完成并校验五组件新备份
**`chat-reader-20261030T114218Z`**，升级 **0056→0057→0058** 后以
`--no-build --no-deps` 替换应用。**11:53:11Z** 独立复核与备份重校验通过。
当前／直接回退为 **`127eae5`／`0d1efac`**，`f8a6a06`、`b4effda` 仍保留。

实际制品容量预检未降低 headroom。只精确删除已确认无容器引用的 `c7dc074`、
`a8ee7c4` 两组旧应用镜像及其已重新核对散列的镜像归档；保留回执、全部备份、
卷、用户资料和保护集。PostgreSQL、生产 env／Compose／Nginx 未变或重启；
canonical 停写行数、健康、隐私／拒绝边界及零新增 OOM／错误检查通过。

0058 保留 `shares.content_mode` 的 live 数据库默认，仅保证旧应用创建 live
分享兼容，**不代表旧代码可以读取 frozen 分享**。回退前须停止应用写入并检查
没有 frozen Share 行；若有，保持停写并前向修复，禁止旧代码将其重新解释为
实时内容。回退保留新增表，禁止自动 downgrade。快照、基线随 PostgreSQL
备份，不新增 `.cr` 便携合同。详见[发布记录](execution/WEB_FEATURE_OPPORTUNITIES_IMPLEMENTATION_2026-10-30.md)。

## 历史生产：19 项 Web 功能发布已验收 — 2026-10-30

精确源码 **`0d1efacaa8145dff0c8c70ceda82460af5883854`** 的完整 CI
**`40992509041`** 五项全过；派发后按要求等待 50 分钟再读取。API 为
**5,924 通过／3 跳过**，settings 为 **463＋独立恢复 1**，Web UX 为
**1,863/1,863**，镜像构建与独立制品检查也通过。官方制品
**`12952232763`** 的 ZIP SHA-256 为
`1aced2fef34f87d9886a34c8445bf3fe4267474edc24416aa7392322734d0730`，
独立归档／OCI／源码校验通过。

以现有 **0056** 为现场基线，未重复升级或 downgrade。维护窗口为
**2026-10-30 03:51:39–04:01:19Z**；停写期间完成并校验五组件备份
**`chat-reader-20261030T035153Z`**，随后以 `--no-build --no-deps` 替换
API、worker 和 Web。当前／直接回退／较旧保护镜像为
**`0d1efac`／`f8a6a06`／`b4effda`**，schema 保持 **0056**。

服务健康、worker `alive_idle`、精确镜像身份、HTTPS／拒绝／隐私、50 个
页面非法方法探针、零启动错误关键词和无新增 OOM 均通过；PostgreSQL、生产
`.env`／Compose／Nginx、canonical 停写行数和回退指针未变。独立复核于
**2026-10-30 04:35:55Z** 重跑通过。可用磁盘为 **3,547,288 KiB**。
未进行生产构建、用户资料／卷／备份删除或 PostgreSQL 重启；只删除了此前
已逐项确认无引用的两组旧镜像。认证生产 UI、真实剪贴板、持续负载和独立
恢复演练仍未声称完成。

本轮 24 项候选中 19 项有界功能随该版本发布；WEB-05/08/11/21/22 仍是
需要产品／数据合同的未实施项。离线包下载增加短期传输租约，保护可重放的
清理竞态，但没有把无网络 trace 的原始故障归因写成确定结论。完整逐项处置
见[执行记录](execution/WEB_FEATURE_OPPORTUNITIES_IMPLEMENTATION_2026-10-30.md)。

<a id="下一批源码迁移--2026-10-29未部署"></a>

## 历史迁移前检查点 — 2026-10-29

0054 此后已发布，当前为 0058。保留以下迁移前语义与旧链接，不得重复执行或
将当时“未部署”解释为当前状态。

当前接受的生产版本仍为 `f8a6a06`／直接回退 `b4effda`，schema
`20261022_0053`。工作区新增 migration `20261029_0054`，只新增
`conversation_split_receipts`；**没有运行 migration、CI、提交或部署**，
本节记录兼容边界，不构成发布授权或执行证明。

未来若单独获准发布，必须按仓库完整精确源码 CI、制品、停写备份和迁移验收流程执行。
安全顺序为先将可回退的数据库升级至 0054，再启动含幂等执行路径的新 API/Web。
旧 API/Web 镜像可与附加表共存；旧 API 对
`/api/conversations/{id}/split-workspace/requests` 返回 404，旧客户端不因带键请求而
静默降级为非幂等写入。遇到旧 API 回退时，前端保留待确认计划／键，等待服务恢复，
不自动调用旧路径。

回退应用镜像时保留 0054 表即可。Downgrade 至 0053 会删除所有拆分回执，
使仍保留的客户端键失去防重复保证；不得作为自动回滚步骤，也不得只切换到旧应用
后立刻删表。若确有数据维护需求，须先核对没有待确认请求、完成独立备份并获单独授权；
downgrade 不删 canonical conversation/message，但会永久移除回执。

<a id="当前生产搜索与阅读恢复发布--2026-10-29"></a>

## 历史生产：搜索与阅读恢复发布 — 2026-10-29

用户授权将已完成的搜索正确性／离线召回／生命周期、阅读恢复和完整性修复
作为一批提交部署。沿用无本地测试／构建／浏览器／服务约束；最新指令取消
失败诊断的固定等待，不取消完整精确源码 CI。全部五项成功、官方精确产物独立核验、容量／
回退预检和停止应用写入后的五组件备份通过，才以 `--no-build --no-deps`
替换 API、worker 和 Web。无 migration，schema 保持 `20261022_0053`。
部署前现场确认的生产／直接回退为 `b4effda`／`c7dc074`。
不覆盖生产 env／Compose／Nginx，不重启 PostgreSQL，不删除用户资料、卷、
备份或未授权镜像。用户另行批准的 `f3b331a`、`50f6de4`、`5992d0e` 三个旧
版本的未使用应用镜像已精确清理；保留当前／直接回退镜像和所有归档。
已有 `tsconfig.tsbuildinfo` 排除提交。精确 `f8a6a06` 的完整 CI
`40738934749` 第一次尝试已五项全通过，**2026-10-29 02:50:36
北京时间**核对源码／运行／任务。Web UX 1,822、默认 PWA 161、认证 18、
负向 PWA 19，API 5,903（3 跳过），设置 463 及独立恢复 1 条通过。
代码 Range／2px 高亮、原 Reader／URL 和真实阻塞连接夹具均已通过 CI。
官方镜像 artifact `12842966625` 的独立归档／OCI／源码及双端散列验收通过，
实际暂存容量、回退和空闲队列检查通过。停写五组件备份
`chat-reader-20261028T192159Z` 已验证；只读附件检查完整、干净，358 个散列通过。
仅以 `--no-build --no-deps` 替换应用，**2026-10-29 03:31:15 +08:00**
完成验收，**03:32:31** 独立复核及五组件重新散列通过。当前／直接回退为
**`f8a6a06`／`b4effda`**，旧 `c7dc074` 镜像仍保留，均为 0053，无升级／降级。
维护窗口 **03:21:43–03:31:15 +08:00（9 分 32 秒）**，不是零停机。
健康／worker 心跳、精确镜像、HTTPS／拒绝／隐私边界、日志和 OOM 均通过；
PostgreSQL 身份／启动时间、生产 env／Compose／Nginx 及停写期间 canonical 行数未变。
未运行本地门禁或生产构建，未裁剪备份、继续清理镜像或删除用户资料／卷。
原有 `tsconfig.tsbuildinfo` 未改动、未提交。生产认证 UI、物理剪贴板、持续负载
及本次备份的独立恢复演练未执行，不把健康检查或备份校验等同于这些验收。详见
[本轮发布记录](execution/SEARCH_RECOVERY_RELEASE_2026-10-28.md)。

以下为历史发布，不改变上方当前生产／回退。

## 噪声审查修复发布 — 2026-10-27（历史，已验收）

精确 `b4effda` 通过完整 CI `40463956431`、独立制品、实际容量和停写备份，
于 **2026-10-27 16:06:17 +08:00** 验收。当时当前／直接回退为
`b4effda`／`c7dc074`，schema 0053。详见
[历史发布记录](execution/NOISE_REVIEW_RELEASE_2026-10-27.md)。

## 阅读兼容与噪声精准匹配发布 — 2026-10-25

源码 `c7dc0749e3ba18394cb0a37b8d66e9f01837c5a8` 已于
**2026-10-25 23:08:17 +08:00** 验收。完整 CI `40199643009` 五项成功，
读取晚于本轮 50 分钟门槛；官方 artifact 的归档、OCI 描述链、35 个 blob、
344 个嵌入源码文件及阅读/噪声构建标记独立核验通过。首轮 CI 失败仅窄修
旧空白裁剪断言和依赖 textarea 顺序的测试定位，不放宽产品保护或发布门禁。

容量、回退镜像及队列空闲检查通过，停止应用写入后完成并校验五组件备份
`chat-reader-20261025T145945Z`。以 `--no-build --no-deps` 替换 API、worker、
Web；维护窗口 **22:59:28–23:08:17 +08:00**，不是零停机。
当前/直接回退为 **`c7dc074`/`3fbf79d`**，均为 `20261022_0053`；
只验证 migration head/current，未执行 upgrade 或 downgrade。
健康、worker 心跳、镜像身份、HTTPS/权限拒绝、日志/OOM 及配置不变验收通过，
23:11 +08:00 复核仍健康。未重启 PostgreSQL，未改生产 env/Compose/Nginx，
未构建生产镜像或删除用户资料、卷、备份、旧镜像。
生产认证 UI、物理剪贴板和持续负载未验收。详见
[发布记录](execution/CHATGPT_NOISE_RELEASE_2026-10-25.md)。

## 系统优化审查后发布 — 2026-10-24（历史）

已于 **2026-10-24 22:02:16 +08:00** 验收源码 `3fbf79d`。
用户授权仅覆盖已审查批次和 #135，不继续开放式优化。首轮审计阻塞后，
现有间接 Zod 窄修至 4.6.6、移除已撤回公告的无效例外；完整 CI
`40095860923` 五项成功，两次触发均等满 50 分钟再读。独立精确制品、
容量/回退核查及停止写入后的五组件备份 `chat-reader-20261024T135352Z`
通过后，以 `--no-build` 替换应用。维护窗口 **21:53:38–22:02:16 +08:00**，
不是零停机发布。当时当前/直接回退为 `3fbf79d`/`18d4971`，同为 0053。
API/Web 健康、worker 新鲜，HTTPS/拒绝边界、日志和 OOM 验收通过。
未在本地/生产构建应用镜像，未覆盖配置、重启 PostgreSQL、改 Nginx 或
删除资料/卷/备份/旧镜像。无 migration，仍为 `20261022_0053`。
范围、验证和最终状态见
[本轮发布记录](execution/SYSTEM_OPTIMIZATION_RELEASE_2026-10-24.md)。

## 噪声规则、摘要保留与待提交图片滑杆 — 2026-10-23

用户在本地实现阶段后授权按既有方式提交部署，包含待提交的图片吸附滑杆。
先提交精确源码、推送并触发完整 `Build release images`；**每次触发后等满
50 分钟再读取 CI 结果**，失败重试重新计时。所有五个 job 与独立精确制品核验
通过后，才执行停止应用写入的五组件备份、容量/只读数据核验和 `--no-build`
应用替换。无新 migration，head 保持 `20261022_0053`；不覆盖生产配置、
不重启 PostgreSQL、不删除导入或卷、不批量恢复旧正文。GitHub 仅使用现有
本地凭据和 API/CLI，不登录或操作网页。首轮 `39949370623` 在等满 50 分钟后
读取，API 旧摘要断言及桌面图片菜单被目录遮挡导致失败，未产出可部署镜像。
已窄修后完成新的完整重跑；重跑前生产仍为 `0f116fe`。按用户单独授权，只删除 18 个旧
镜像传输压缩包，保留最近三个（含当前和回退），释放约 3.32 GiB；
未裁剪备份、Docker 镜像或用户资料。精确状态及
验收边界见[本轮记录](execution/NOISE_SUMMARY_RELEASE_2026-10-23.md)。本轮现已
完成：生产当前为 `18d4971339a0927bdf4120680aa16ce36365098d`，直接回退为
`0f116fe`，五组件备份为 `chat-reader-20261023T135839Z`，schema 仍为
`20261022_0053`。

## 图片悬浮下拉与限定投放区域 — 2026-10-23

源码 `0f116fe012bc1ed39eced7d9289caf94975f336e` 已由完整 CI `39897308692`
attempt 1 五项成功并独立核验精确制品。首次读取在触发后的 50 分钟门槛之后。
生产于 **2026-10-23 13:00:36 +08:00** 验收：API/Web 健康、worker 新鲜，
镜像身份/HTTPS/权限拒绝边界通过，启动错误及新增 OOM 为零。
配置/Nginx/PostgreSQL 未变，schema 保持 `20261022_0053`，不做 downgrade。

停止写入后的五组件备份 `chat-reader-20261023T045237Z` 已验证；直接回退为
`cfaa6ed`。仅以 `--no-build` 重建应用，维护窗口 **12:52:17–13:00:36 +08:00**。
首次脚本因 7 位时间小数兼容问题在维护前退出，修正解析后第二次通过；
没有重跑 CI、删除卷/导入资料、改生产环境或裁剪备份/镜像。
按用户要求未追加本地/生产认证浏览器验收，详见
[发布记录](execution/IMAGE_SCALE_DROP_RELEASE_2026-10-23.md)。

## 图片展示比例发布 — 2026-10-23

本轮目标为实现后提交，**每次启动 CI 后等待 50 分钟再读取结果**，完整五个
job 成功且独立精确制品验收通过后部署；重试 CI 重新计时。当前实测与发布
状态见[实施记录](execution/IMAGE_DISPLAY_SCALE_2026-10-23.md)，旧记录不是本轮验收。

**已部署并验收：** 精确源码 `cfaa6edb43ebf3fe302cb2feb06c64689c0bb670`，
CI `39848602312` attempt 1 五项成功；首次结果读取在本轮 50 分钟门槛之后。
独立验收归档 SHA-256 为
`b036b4ca2f1a4bb2ca8b12e3879945574a58a186d7ffff34f7cac919fd445fe5`。
2026-10-23 **05:30:52 +08:00** 验收生产 API/Web/worker、HTTPS/权限边界与
启动日志；配置/Nginx/PostgreSQL、0053 和停止写入期间 canonical 行数均未变，
无部署 OOM。五组件备份 `chat-reader-20261022T212316Z` 已验证，直接回退为
`8ca8e90`，同为 0053，不做数据库降级。实际为计划维护停机
**05:22:59–05:30:53 +08:00**，不是零停机发布；未裁剪备份或镜像。
生产认证界面、安装版外部 Markdown 客户端及长时间压力验收未执行。

无 migration 或新配置，单一 head 保持 `20261022_0053`。首轮被新的依赖安全
公告拦截后，现有 Next/DOMPurify 升级至 `16.4.1`/`3.4.17`，不新增例外或弱化门禁。
保留现有
public-images Nginx 隐私/no-store location，不覆盖服务器配置。展示比例在
PostgreSQL 附件 metadata，派生 PNG 在 assets；必须有停止应用写入后的五组件
备份与已验证回退镜像。只用本轮精确 CI 制品 `--no-build` 替换应用，不重启
PostgreSQL，不覆盖 `.env.production`，不改导入资料。回退旧应用不会改变原图，
但旧应用不识别新比例；不需要数据库降级。

## 单条消息复制发布 — 2026-10-22

本轮用户已要求完成后直接提交部署；先通过完整精确源码 CI、独立制品验收及
备份/preflight，不沿用下方历史“CI 后等待”检查点。状态见
[本轮记录](execution/MESSAGE_MARKDOWN_COPY_2026-10-22.md)。

- 新单一 head `20261022_0053`，父 `20261017_0052`。使用同一已验收 API
  镜像执行 upgrade，再无构建替换 API/worker/Web；不需要新依赖或环境变量。
- 必须保留完整 PostgreSQL 与 imports/exports/offline/assets 恢复点。公共能力
  在数据库、SVG PNG 在 assets；便携 `.cr`/离线包不带这些公开能力。
- 新 Nginx `^~ /api/public-images/` location 关闭 raw URI access/error log 和 proxy cache。
  对线上现有 TLS server 只合入该 location，保留域名、证书及原有配置；先 `nginx -t`
  再 reload，不能整份示例覆盖生产，也不能让外部网关/APM 持久化 URL token。
- 不自动 downgrade。回退旧镜像可保留新增表；显式 downgrade 会撤销所有图片
  外链但不改原消息/文件，须单独审批。新代码/0053/上述网关边界必须一并验收。
- 本地 PNG/匿名浏览器验证不等于安装版 Obsidian 或真实账户生产 UI 验收。
  部署报告区分 API/运行状态与尚未验证的客户端流程，不记录正文、token 或凭据。

## 正文共享表格与紧凑编辑发布准备 — 2026-10-22

用户已授权本轮提交、CI 和后续部署，详见
[发布记录](execution/TABLE_BODY_RELEASE_2026-10-22.md)。沿用完整
`Build release images` 工作流；只使用已有本地令牌及 GitHub API/CLI，
不登录或操作 GitHub 网页。**启动 CI 后停止，等待用户报告结果**；全部质量、
镜像与独立制品验收未通过前不部署，不在工作站或生产构建应用镜像。

本轮只有共享正文/工具表格展示、指定行列编辑与对应测试文档，无新增 migration。
部署前重新核验精确 commit/run、原始制品、线上版本与回退版本；按既有低内存流程
完成备份/检查，只替换所需应用服务，使用 `--no-build`，不重启 PostgreSQL、
不覆盖生产配置或修改导入资料。下方历史版本/备份不是本轮实时核验。

## 表格与运维加固发布准备 — 2026-10-21

用户已授权本轮提交与部署：发布当前已完成的表格双向编辑/边缘行列操作及下方
备份读取器修复，不追加功能或迁移。只使用本地保存的 GitHub 令牌和 API/CLI，
不登录、不通过 GitHub 网页操作。完整 `Build release images` 工作流启动后先停止，
等待用户报告 CI 结果；不得在质量/镜像任务未全部通过时部署。

部署前仍须核验精确 commit、原始制品与镜像摘要，并携带同版本
`backup.sh`、`preflight_release_space.sh`、`backup_volume_reader.sh`。
新 reader 尚需真实 Docker/停止写入备份验证；不得为绕过失败恢复隐式构建，
不得在 serving API 中启动完整诊断。沿用低内存备份和回退边界，不修改生产
环境/用户导入数据、不重启 PostgreSQL。当前这里只是发布准备，不是部署成功。
详见[本轮记录](execution/TABLE_TOOL_RELEASE_2026-10-21.md)。

<a id="本地运维脚本加固--2026-10-21尚未部署"></a>

## 历史运维脚本检查点 — 2026-10-21

本段保留当时的本地验证边界；后续实际 Docker/停写备份证据见各轮发布回执，
不再是现行“尚未部署”结论。

`backup.sh` 与 `preflight_release_space.sh` 现共享同目录
`backup_volume_reader.sh`。仅复用当前 Compose 项目现存 API 容器（包括已停止的
写入者）及其已验证的本地 immutable image，确认四个业务卷挂载后，以
`docker run --pull=never`、只读卷/根目录、无网络和 64 MiB memory/swap 上限读取。
不再调用可能隐式 build 的 `compose run ... api`，不注入应用环境或启动应用。
来源缺失、多容器、镜像不可验证或挂载不完整时直接失败，不尝试 build/pull/up。
空机首次备份需先准备经审核的既有应用容器，不能自动构建替代。

发布这两个 helper 时必须同时携带同版本 `backup_volume_reader.sh`，
不能只复制顶层脚本；三者固定 LF。五组件目录、manifest、校验和、去重与恢复合同
不变。27 项新增真实 shell/合成 Docker 回归通过，连同现有运维/恢复回归共
67 通过、1 Windows flock 跳过；真实 Docker、停止写入的完整备份/恢复及低内存
验证仍待后续明确授权，未在本轮操作生产。详见
[修复与证据](execution/OPS_BACKUP_READERS_2026-10-21.md)。

<a id="当前-oom-续查发布--2026-10-19已部署并验收"></a>

## 历史 OOM 续查发布 — 2026-10-19，已部署并验收

生产当前为 **50f6de4b2e72ad33bd4d351ada6f95c0b3583898 / 20261017_0052**。
CI **39231559224** attempt 1 五项通过，运行镜像摘要与原始 manifest 一致。
独立验收时间为 **2026-10-19 12:27:23 UTC / 20:27:23 +08:00**：
API/Web/PostgreSQL 健康，worker `alive_idle`，HTTPS/登录页 200、
HTTP→HTTPS 301，未认证 capabilities 401、公开 diagnostics 404。
API/Web/worker 零重启、未被 OOM 杀死，12:50 UTC 再查仍如此。

迁移命令成功，**没有待执行的 schema 升级**，管理员部署配置报告未变化。
PostgreSQL 未重启；未覆盖生产 `.env`、Compose/Nginx、运维 checkout 或导入资料。
当前/直接回退指针为 **50f6de4/f3b331a**，都用 0052，直接回退无需降级。
若之后回退跨越 0052→0051，仍须先执行撤销保护授权的安全 downgrade。

新五组件备份 **chat-reader-20261019T115316Z** 已验证；不声称本次在线采集是
停止写入的跨组件原子快照。通过现有 retention helper 删除三份旧备份，
保留 **20261018T160748Z** 与 **20261019T115316Z**。未变组件共享硬链接，
两份恢复点不等于两份独立物理副本。应用镜像只保留当前及直接回退版本；
已加载并验收的本轮镜像传输归档被删除，manifest、支持文件和验收证据保留。
最终根文件系统可用 **9,410,340 KiB，约 9.0 GiB**。

**当时发现的 P1（生产尚未采用上方本地修复）：** preflight/backup 的 Compose one-off 使用默认 image，
缺少已有镜像时可隐式 build。本次前置检查意外构建的未使用 `latest` 已删除；
实际应用替换使用精确 CI 镜像。服务器 Compose 不支持 `run --no-build`，
不能把添加该参数当作修复；后续应钉住已有 immutable image 并验证 fail-closed。
旧运维 checkout 的健康脚本也不是当前轻量版本：本次使用 release 下的精确
`support/deploy/verify_runtime_health.sh`，以 `sh` 调用 LF 规范化副本。
禁止在 serving API 内启动完整诊断。

本次未运行认证浏览器全量验收、Docker PID 1 或 60 分钟低内存压力测试，
不据短时健康断言所有 OOM 路径已解决。完整失败记录与证据见
[OOM 发布记录](execution/OOM_RELEASE_2026-10-19.md)。

## OOM 续查发布准备 — 2026-10-19，历史检查点

用户已授权提交、CI 与部署。本轮沿用完整 `Build release images` 工作流，
启动后等待用户报告 CI 结果；只有精确源码的全部质量/镜像任务通过并核验原始制品，
才进入现有低内存备份、替换和验收程序。生产仍为下方已接受的 f3b331a/0052。
没有新 migration，不重建镜像、不改生产配置、不重启 PostgreSQL。

本地单进程 API 回归 **1392 通过／49 失败／185 跳过**，不能因旧脚本退出码为 0
而记为通过；49 个失败用例随后在新进程中全部通过。`check-local.ps1` 与
`release-check.ps1` 现对非零原生命令退出码立即失败，避免继续检查后误报成功。
详见[发布准备与验证边界](execution/OOM_RELEASE_2026-10-19.md)。

## 前一次接受的功能与导入稳定性发布 — 2026-10-19

当时生产为 **f3b331a53a593f4cdb84a37f9eb25f13379f3eb5 / 20261017_0052**，
接受于 **2026-10-18 16:21:58 UTC / 2026-10-19 00:21:58 +08:00**。
CI **39135555660** 尝试 1 的五项全部通过；原始镜像制品 **12141071331**、
50 个 OCI blob、330 个 API 源文件和精确源码部署支持文件通过独立核对。
API **1562 passed / 3 real-fixture skips**，13 个 Web 与两个设置门禁通过。
镜像仅在 CI 构建，未在 King/工作站构建。

停止应用写入后的五组成备份 **chat-reader-20261018T160748Z** 已验证。
0051→0052 仅新增 nullable JSON `protection_review`，旧行全部 NULL；
84 张表的所有旧字段、四类存储、313 附件哈希及 67 稳定计数不变。
API/Web 健康、worker 心跳新鲜，HTTPS/登录/退出与只读接口验收通过。
PostgreSQL 身份/启动/重启数、生产环境、Compose、Nginx 与运维 checkout 未变。
没有运行管理员重配、源文回填、全量 live diagnostics、业务压力测试或清理。

第一次维护被 512 MiB 可用内存门槛拦住并恢复旧应用；第二次将一次性进程
上限收紧至 **192 MiB + 256 MiB 额外主机余量**，实测停止写入后 510 MiB
可用，使用 448 MiB 总门槛。该约束不改变 serving 配置或业务准入。
最终登记另修正了一处任务脚本诊断路径误判，未重启或重复迁移。
这些失败记录保留；本次有计划停机，不是零停机滚动发布。
不要把只读、受限 one-off Compose 文件用于 `up`，也不要按其 orphan 提示
删除未包含的正式服务。不要重放本轮已完成的私有任务辅助脚本。

当前/直接回退 **f3b331a/3e68d1f**，旧镜像已加载。**跨 0052→0051 必须**
停止写入、做新备份并用新镜像执行撤销保护删除授权的 downgrade 后，才启动旧代码。
不能照搬上一版同为 0051 时的“只切镜像、不降级”操作。
`release-state/rollback-0052-warning.txt` 已安装；没有自动降级或恢复数据库。
四个恢复点暂时保留，未裁剪备份或镜像。长期低内存负载、Docker PID 1 和
完整生产交互仍未验收，固定默认 Skill ZIP 未替换。详见
[发布记录](execution/FEATURE_RELEASE_2026-10-19.md)与
[脱敏证据](evidence/feature-release-2026-10-19.json)。

## OOM 诊断与健康检查边界 — 2026-10-17

旧完整诊断直接在 serving API 容器额外启动 Python/ORM、运行聚合查询并遍历文件；
在共享约 2 GiB 主机上再次执行与内存约 162 MiB 的 API 同时竞争，实际触发
kernel `global_oom` 并导致旧 API 非计划退出 137，Compose 随后自动重启。
额外诊断 Python 当时约 125 MiB。证据确认诊断峰值是触发因素，不证明 API
业务处理持续泄漏，也不意味着服务“主动停止”。`unless-stopped` 是恢复机制，
不能消除 OOM 根因。

源码修复拆开两个负载：

- `deploy/verify_runtime_health.sh` 保留容器健康/worker running 检查，仅通过
  PostgreSQL 只读、5 秒 statement timeout 查询 primary heartbeat；不启动 API
  Python，不进行 ORM、业务表或文件扫描。阈值从 worker 容器读取并校验。
- 运维全量报告改用 `deploy/run_internal_diagnostics.sh` 显式运行：主机已知可用
  内存至少 512 MiB（加锁后重查），host-wide flock 防止跨 release 重叠；只复用
  当前运行的 immutable API image，one-off 设 256 MiB memory / 384 MiB memory+swap、
  只读根文件系统和只读数据挂载，35 秒硬超时。仅清理同时匹配本次唯一名称、
  Compose one-off 标志及镜像 ID 的诊断容器。
- API 报告自身要求至少 256 MiB 可用内存，否则返回不暴露细节的 503/Retry-After；
  PostgreSQL 查询使用事务内只读、statement/lock/parallel/work-memory 限制；
  清理扫描最多 2,000 entries / 150ms 和 1,000 files，各 storage root 同样
  最多 2,000 entries / 150ms。手工清理的默认合同不变。
- 不得把 resource overlay 用于 `up`，也不得在 serving API 中执行完整报告。
  这修复的是已证实的诊断峰值 OOM 路径，不是对共享主机所有业务负载、
  uploads、其他应用或宿主机故障的零停机保证。

## Previous accepted OOM repair — 2026-10-17

That release was **`3e68d1f78c7293ef7cb2d45f25a4814da3a70908` / `20261015_0051`**,
accepted **2026-10-17 00:53:53 UTC**. Exact-source CI **38933466143** attempt 2
passes all five jobs. Original artifact **12082341034**, 50 OCI blobs, embedded
repair source and source-matched deployment support were independently checked.
Images were built only in CI. See [acceptance](execution/OOM_STABILITY_2026-10-17.md#accepted-release)
and [sanitized evidence](evidence/oom-release-2026-10-17.json).

Only API/worker/Web were replaced; no migration, data repair, file isolation or
deletion ran. PostgreSQL identity/start/restarts, production configuration and
operational checkout match the prior accepted baseline. API/Web/HTTPS are
healthy, worker is fresh, public diagnostics stays 404; accepted applications
have zero restarts/OOM/startup error-keyword lines. Use the new lightweight
health script from this release's `support/deploy` directory with production
`COMPOSE_FILE` / `COMPOSE_ENV_FILE`; do not replay old one-time release helpers.
No full production diagnostics or interactive browser acceptance was run.

Fresh five-component backup `chat-reader-20261017T003936Z` passes dump/archive
integrity checks. It was collected before stopping writers, after an idle check;
it is **not claimed as an atomic cross-component snapshot**. Existing verified
`20261012T143850Z` and stopped-writer `20261016T152523Z` recovery points and
independent orphan preservation remain. No retention pruning occurred.

Current/direct rollback pointers are **3e68d1f/aea13fe**, with exact rollback
images loaded. Both use **0051**: do **not** downgrade for this direct rollback.
The historical 0051→0050 rule below applies only when targeting 84988a2 or older.
The release-state warning distinguishes these cases and preserves its previous
text. The old direct rollback lacks the OOM repair: keep using the new lightweight
probe, never full diagnostics inside the serving API.

The first replacement attempt safely returned to aea13fe after a task-helper
label-key lookup falsely rejected the correct image revision. The corrected
second attempt passed; the failed attempt remains in the execution record.
This was planned maintenance with downtime, not a zero-downtime deployment.
Subsequent optimization is local only: no proactive CI, push or deployment
without a new user request.

## Previous accepted UX release — 2026-10-16

That release was **`aea13fe4ed3a725b0c88138702248eab5c8dac5b` / `20261015_0051`**,
accepted **2026-10-16 15:34:26 UTC**. Exact-source CI **38902167421**, attempt 2,
all five jobs / 13 Web gates pass; original image artifact **12050797955**,
50 OCI blobs and exact-source support were independently verified. Images were
built only in CI. [Execution and acceptance](execution/UX_RELEASE_2026-10-16.md#accepted-low-memory-deployment)
and [sanitized evidence](evidence/ux-release-2026-10-16.json) own the full record.

The initial preflight blocked on 12 orphan files and a repeated full diagnostics
check caused host OOM/one automatic old-API restart. That incident remains in
the record. After explicit user approval, low-memory maintenance stopped only
Web/API/worker, verified capacity/two existing recovery points and created
`/opt/chat-reader/backups/chat-reader-20261016T152523Z` before changing storage.
All 12 originals (974,628 bytes) are preserved in that full backup, an independent
copy and an isolated original outside active asset storage; nothing was deleted.
Private exact-path/hash/metadata restore manifests stay on King, not in Git/logs.

Isolation preserved every database row and the other three stores; combining
active plus isolated originals exactly reconstructs the original asset tree.
The 0050→0051 upgrade adds only nullable JSON `reviewed_ranges`, with all existing
values NULL. All old columns in **84** stopped-writer tables and all four clean
storage roots match across migration; **313** attachment hashes and **67** live
stable-table counts pass. No source rewrite, owner-auth reconciliation or
backfill ran. API/Web are healthy; worker is fresh; new services have no
restarts/OOM/startup error-keyword lines. HTTPS and authenticated read-only
acceptance pass. No live full-hash sweep or interactive production-browser test
is claimed. PostgreSQL, Compose, environment, Nginx and operational checkout
are unchanged; PostgreSQL was not restarted.

Its current/rollback pointers were **aea13fe/84988a2**. Exact rollback images remain
loaded. Retention finalized after acceptance: verified backups are
`chat-reader-20261012T143850Z` and `chat-reader-20261016T152523Z`;
only the older 20261008T134403Z point was pruned. Independent orphan preservation
is outside retention and remains intact. No scheduled/off-site backup is configured.

### Rollback across 0051

This section applies to a target on **0050**, not direct rollback to aea13fe
on **0051**. Never merely switch to 0050 images or drop `reviewed_ranges`. Stop API/worker writes,
take a fresh verified backup, and use the tested new-image Alembic downgrade
to `20261008_0050` **before** starting old code. It changes narrowed DELETE
choices to KEEP before dropping the column, preventing old code from expanding
deletion consent. Verify schema, consent and storage before restart.
`/etc/chat-reader/release-state/rollback-0051-warning.txt` records this boundary;
no automatic downgrade or database restore was performed.

## CI image distribution — 2026-10-10, not a new deployment

The [CI registry repair](execution/CI_REGISTRY_SOURCE_2026-10-10.md) uses the ECR
Public **Docker Official Images** namespace with verified immutable indexes for
the existing PostgreSQL 16 Alpine, Python 3.11 slim and Node 22.13.1 Alpine tags.
This addresses CI's Docker Hub anonymous pull limit, not an application failure.
The workflow supplies `PYTHON_BASE_IMAGE` / `NODE_BASE_IMAGE`; Dockerfile defaults
remain unchanged. Both Web base stages share the same argument. Buildx uses the
runner's built-in Docker driver, and both ordinary builds target Linux/amd64.

Pins must be deliberately refreshed with verified official provenance when base
maintenance is required; they do not automatically acquire later base-image fixes.
ECR Public has its own service limits and can still fail. Do not replace a pin
with an unverified source or bypass quality gates on a download failure.
Quality evidence artifact names include source SHA and run attempt, so retrying
a failed job cannot collide with or overwrite its earlier failure evidence.
Release-image artifacts remain tied to their separate successful producer attempt.
The complete PostgreSQL-enabled API step has a 45-minute bound, verbose case
progress and a 120-second faulthandler diagnostic; no suite filtering or skip
override is introduced.
Production Compose, `.env`, backup-tool image defaults, PostgreSQL and operational
checkout are unchanged. No local/King image build is introduced. The accepted
attachment release below was **0050→0050**; the now-accepted UX release
performed **0050→0051** as described above, with no source backfill.
The current acceptance record above supersedes the earlier production snapshot.

## Previous accepted release — 2026-10-12, finalized 2026-10-13 local

Production source `84988a260c48fcafb8b3bed6fcb7a1f16348111d` comes from complete
[CI 38255213036](https://github.com/foolkking/chat-reader/actions/runs/38255213036).
All five jobs and 13 Web gates passed; original image artifact 11752048475,
attempt 1, exact-source support and 14 synthetic screenshots were independently
checked. API/Web/PostgreSQL are healthy and the worker is `alive_idle`.
See [acceptance](execution/ATTACHMENT_DEPLOYMENT_2026-10-12.md) and its
[sanitized evidence](evidence/attachment-release-2026-10-12.json).

Database stayed **0050→0050**: no migration, reconcile or backfill. All-column
fingerprints for 84 stopped-writer tables and four storage roots matched;
310 attachment hashes and post-start counts for 67 stable tables passed.
Production Compose, environment, Nginx, operational checkout and PostgreSQL
identity/start/restarts are unchanged. Live full hashes were not repeated.

Current/rollback pointers select **84988a2/30a0d32**, with exact rollback images
loaded. Verified backups are `chat-reader-20261008T134403Z` and
`chat-reader-20261012T143850Z`; the 20261006T141424Z point was removed only after
acceptance under the two-point policy (700,526,846 unlinked bytes). Final free
space was 12,392,424 KiB. Do not replay this release's completed helpers.
This release has no interactive production or local browser claim; CI owns the
synthetic browser evidence. Further local optimization is not authorization for
another CI/deployment.

## Previous accepted release — 2026-10-08

Production source `30a0d321fe2d538b0fa0bbd61b3e982452f822cb`, full CI
[37773748374](https://github.com/foolkking/chat-reader/actions/runs/37773748374),
single head/current `20261008_0050`. All five jobs passed; original artifact
11550757701/attempt 1 and exact-source support were independently verified.
Images were built only in CI. API/Web are healthy and the worker is `alive_idle`.
The [release record](execution/OPTIMIZATION_RELEASE_2026-10-08.md) owns image
digests, interrupted attempts, data comparison and authenticated HTTP acceptance.
The isolated CI browser results are not specified-Windows-Chromium local acceptance;
the original local Web-start policy refusal remains unresolved.

Migration 0048→0049→0050 preserved all 84 pre-existing table fingerprints and
four storage roots; 36 source hashes match the independently expected backfill.
After restart, 67 stable table counts and the bounded attachment audit passed.
PostgreSQL identity/start/restarts, production environment, operational checkout,
Compose and Nginx were preserved. Do not repeat full live database hash sweeps.

Verified backups: `chat-reader-20261006T141424Z` and
`chat-reader-20261008T134403Z`. The older `chat-reader-20261006T113958Z` point
was removed only after acceptance, unlinking 244,003,030 bytes under the existing
two-point policy. No off-site or scheduled backup is configured. Final available
space was 12.34 GiB. Current/rollback pointers now select 30a0d32/b45f049;
the exact b45f049 API/Web images are already loaded. The older 25c7f6a load notice
is archived in this release's private evidence and is not the active rollback.
Do not replay this completed release's deployment, finalization or prune helpers.

King has Compose 2.27.0: `compose run --pull never` is unsupported. Use
`pull_policy: never` in a release-only resource overlay, and verify Compose config
plus the mounted helper's `--help` before stopping writers. A 0.5 CPU/384 MiB
RAM/768 MiB memory+swap bound was verified. Before any migration marker, guarded
recovery may start only existing containers with verified old image identities;
after a migration starts, automatic recovery must refuse. Do not reuse the
30a0d32 task helpers unchanged for another release.

## Accepted-release compatibility notes

### Offline task recovery — 2026-10-08

Task responses add nullable `offline_target`; no new migration or worker payload
format is required beyond the existing local head 0050 below. Older Web clients
ignore the field. New Web with an older API still opens Offline & sync, matches
an existing local job when possible, and offers the manual Library route when
target metadata is absent. Deploy API before Web to enable targeted new-device
downloads. Legacy task retry and package-download APIs remain available.

The original [local execution record](execution/offline-task-recovery-2026-10-08.md)
retains its then-blocked browser checkpoint. Full isolated settings CI and the
release acceptance above supersede that checkpoint's unreleased status, not its
honest local-browser limitation.

### Cleanup source fingerprint — 2026-10-08

That accepted release's head/current is `20261008_0050`, parent `20261007_0049`. Apply migration
before starting this API/worker code. It adds the nullable exact-source fingerprint
to cleanup candidates and streams legacy source bodies one at a time to backfill
only unchanged scan targets. Unknown old candidates need rescanning; canonical
messages, saved decisions and attachments are not rewritten. No PostgreSQL
extension is required. Verified upgrade/downgrade/upgrade keeps source and foreign
keys intact; the source-safety execution record retains intermediate failures.

Stop old workers/API while migrating; an older worker cannot populate the new
fingerprint for scans it creates. Earlier UI clients remain compatible. Reverting
the application does not require dropping the column, but loses this source-safety
protection. Explicit downgrade to 0049 drops only the column; it is not part of
the accepted application rollback and must never be automatic.

### Rescan index — 2026-10-07

The preceding local migration `20261007_0049`, parent `20261006_0048`, indexes
the existing job payload's private admission key; no content/backfill is changed.
Disposable PostgreSQL upgrade/downgrade/upgrade preserves data and matches model
DDL. Deploy compatibility reading and this index before new Web recovery controls;
old no-header clients remain supported. Reverting application code need not remove
the index; explicit downgrade to 0048 only drops it. Account/type/key advisory
locking is transaction-scoped. Receipt lifetime remains task retention.
Both migrations were applied in the accepted release above; the original local
batch's no-release statement remains only a historical checkpoint.

## Previous release — 2026-10-06

This section is historical. Its backup inventory and 25c7f6a rollback instructions
do not override the current accepted release above.

Production source `b45f04939a728c86bbff769c36ea7574d6a1856d`, CI `37470769275`,
single head/current `20261006_0048`. All five gates passed; original artifact
11419041245/attempt 1 was independently verified. Context delivery now streams and
checks byte integrity, source/access consistency and transaction-owned cleanup.
No schema or package-version migration was added.

Latest verified backups: `chat-reader-20261006T113958Z`, `chat-reader-20261006T141424Z`.
One older backup and four replaced 25c7f6a image tags were removed after acceptance.
No off-site or scheduled backup. [Deployment evidence](execution/CONTEXT_EXPORT_INTEGRITY_2026-10-06.md)
records actual ZIP/148-check acceptance, unchanged canonical data/configuration,
the reviewed malformed-request rejection and corrected report-source metadata.
Rollback requires loading
`/opt/chat-reader/releases/25c7f6a16f72780b08b22f1f3bf23665ebfd300c/chat-reader-images.tar.gz`
(SHA-256 `87f058fbc0797fd249d062fe6346b5b4bd9a2f694950726244642a1a950e2eae`)
before using rollback-images.env. No database downgrade is needed. Final available
server space: **14.41 GiB**. Images were built only in CI. Local residues remain
for the user. Do not replay completed deployment/cleanup helpers.

Release transfer uses server-compatible Python syntax (the host has Python 3.6.8),
checks the exact-source artifact in memory, and streams into a private versioned
release directory. Scripts mounted into non-root API containers need readable file
modes; the enclosing host directory remains private. Execute resume scripts as a
file or quoted command argument, not shell stdin that Docker can consume. Wait for
Web health after Compose starts it before beginning acceptance. Actual interrupted
attempts and their recovery are recorded in the stage evidence.

## Historical release checkpoints

The dated snapshots below describe their original release, not current production
or the current retained backup/image inventory.

## Guidance release — 2026-10-05

Production source `3f1d539d82fdbaa5d4f7f0b7f8857870c13c1926` from CI
`37259074167` attempt 2 is deployed. All quality/image gates passed; Alembic
remains `20261003_0046`. The optional quick start and Current/Index first-use
guide are live; export advice counts only history outside declared Index ranges.
No database schema change was added by this release.

Verified five-component backup:
`/opt/chat-reader/backups/chat-reader-20261005T042224Z`. API/Web are healthy,
worker heartbeat is alive, and PostgreSQL was not restarted. Production
environment, canonical counts, personal Skill aggregates and 301 attachment
checksums are unchanged. Real login, 12 read-only settings endpoints, two owned
guidance requests, three exact system ZIP downloads, logout/private 401, large
anonymous uploads and HTTPS/redirect checks passed. The public login form was
opened in the in-app browser; full authenticated UI coverage comes from CI.

The first capacity preflight refused replacement. Verified duplicate transfers
and two exact Chat Reader build-cache records were removed before repeating the
unchanged check successfully. All backups, business data, unrelated applications
and current/rollback recovery archives were retained.

After acceptance, four superseded `5ef984a` application image tags were removed,
reclaiming 283,901,952 bytes (about 271 MiB); about 3.3 GiB remains free.
**Rollback requires loading the retained `5ef984a` image archive before selecting
rollback-images.env.** The exact archive/digest is in
`/etc/chat-reader/release-state/rollback-requires-load.txt`. Source/configuration
changes already on the server were preserved. Local residues remain for the user.
See [deployment record](execution/DEPLOYMENT_GUIDANCE_2026-10-05.md) for provenance,
failed tests, backup, cleanup and verification limits. The documentation-only
closeout commit does not replace the deployed application source above.

## Previous release — 2026-10-04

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
Detailed provenance, failed probes and cleanup boundaries: [deployment record](execution/DEPLOYMENT_UX_2026-10-04.md).
Earlier checkpoints below are historical and do not override this live snapshot.

2026-10-03 发布前补齐 Context/Skill 上传网关：从模板的
`BEGIN CONTEXT BUNDLE UPLOADS` 块提取独立 snippet 加入现有 TLS server，
执行 `nginx -t` 后 reload。Context 回传 520 MiB、Skill 新建/替换 20 MiB，
应用继续分别限制 512/16 MiB。只修改对应路由，保留 TLS 与所有其他站点。
隔离 Nginx 的真实大请求传输检查已通过；生产尚未应用。

Latest input update (2026-10-03): Skill upload/replacement accepts ZIP and Markdown.
Markdown is automatically stored as a compatibility Bundle, preserving original
instructions and the Skill display name; downloads use that name with `.zip`.
System defaults remain the three supplied ZIPs. No Skill viewer is added.
This supersedes earlier ZIP-only input statements below.

## ZIP default migration 0046 (not deployed)

Source head `20261003_0046` resets the three categories' system defaults and
bundled overrides to the pinned user ZIPs. Personal Skill selections and content
are unaffected; old system revision records remain retained. Downgrade does not
restore previous defaults automatically. Back up application data before release.
`python tools/context-skills/build.py --output apps/web/public/skills --check` checks shipped ZIP bytes against
pinned sources. This source checkpoint is not a production deployment.

## Context migration source checkpoint (not deployed)

Local source adds Alembic `20261002_0043` after `20261002_0042`: immutable Skill
revisions, member-object references, active revision pointers and Bundle-specific
deduplication. Migrations 0044/0045 add Context storage/direct partial snapshots;
0046 selects the pinned defaults. Historical Markdown rows remain valid at revision
zero. Empty-to-head PostgreSQL migrations, archive recovery and shared-object
cleanup have local evidence; full release acceptance remains incomplete. Do not
deploy this checkpoint alone or treat synthetic fixture builds as release images.
Downgrade to the old unique Markdown-content constraint can fail when distinct
Bundles share instructions; never discard one automatically to force downgrade.
Release CI also verifies checked-in built-in Bundle members and previews against
source using `python tools/context-skills/build.py --output apps/web/public/skills --check`.
Run the same command after rebuilding the distributions; it does not execute
uploaded Skill scripts. Bundle archive/restore code now includes history and transactional member writes;
Resource cleanup is wired to the existing worker and retry queue; PostgreSQL
concurrency validation and remaining runtime acceptance remain release gates.
The fixed `app/services/context_protocol` runtime ships through the existing API
Docker COPY; Bundle consistency CI checks it against both external Skills.

## 2026-10-02 settings, sharing and offline release

Source `ad223cd4bcbbad7a4ff0c5ea5f33ed2846f3a3ca` from successful Actions
`36955004824` is deployed. API/worker image:
`sha256:dcc20270a69ece03623ac1bd77d4ffb65fa79e8ac0b2d17f82e430235c9614f0`;
Web image: `sha256:68ec6ec335a99604b9f9b2dcdd40f229843b2426646298e7b20ed06b67e94b7f`.
The verified transfer archive SHA-256 is
`cbe92190111ca4b2cca1c06617f39a9e7d2182fa93d47ef152e67bcf0aa9cfd0`.

API/worker writes were stopped for the verified five-component backup
`/opt/chat-reader/backups/chat-reader-20261002T031735Z`. The migration advanced
`20260927_0033` to `20261002_0042`; canonical counts and all 301 attachment
checksums remain unchanged. Only API, worker and Web were recreated with
`--no-build`. PostgreSQL was not restarted/replaced; administrator deployment
configuration and `.env.production` remain unchanged. Existing server checkout
changes were preserved; release helpers are kept in the versioned release directory.

Nginx adds only the two exact archive upload routes through
`/etc/nginx/snippets/chat-reader-archive-upload.locations.conf`. Syntax testing
and reload passed; existing TLS, ordinary limits and other sites are preserved.
Runtime image/health/heartbeat checks, public HTTPS/redirect, real credential
login, twelve read-only settings requests, logout and subsequent private 401
all passed. Public login rendering passed in the in-app browser; full
authenticated desktop/mobile UI acceptance is **NOT_VERIFIED**.

SMTP is currently unconfigured; email verification and email-change delivery
are not operational until mail is configured. Release state records current
`ad223cd` and retained previous images `5877558`; the validated database backup
is the recovery point for evaluating any schema rollback. No images, backups,
volumes or user data were removed. Root free space is about 9.2 GiB.
Detailed evidence: [deployment execution](execution/DEPLOYMENT_SETTINGS_2026-10-02.md).

## 2026-09-30 authentication recovery release

Source `5877558070311d1728974198f37a4500d25233b1` was deployed from Actions run
`36669226287`. API quality (497 passed, 3 skips), Web quality, the 16-test
authentication/recovery gate, PWA matrices, image inspection and independent
artifact inspection all passed. The brace-expansion patch required by the
official dependency audit is included; the audit reports zero advisories.
Archive SHA-256: `85b7a44ef96c91eac3d1008cec8605207e37b830466cb0e628e4218ff5c99c33`.

API/worker image ID:
`sha256:6b93c70651a2f2cc59172b5d24bc8d928688efe5b115e8a3121398ed43e0a7ce`.
Web image ID:
`sha256:f7f57a76660e7e2d08e5e4c6e711eaa7618a8044057626bb742d6eff36accdc0`.

The live backup attempt detected changing storage and was not accepted. The
idle worker and API were briefly stopped for a consistent five-component
backup, then restored. Backup `/opt/chat-reader/backups/chat-reader-20260930T053642Z`
passed checksum, archive and PostgreSQL readability checks before replacement.
Only API, worker and Web were recreated from loaded images with `--no-build`.
Migration remains `20260927_0033`; administrator deployment configuration was
unchanged. PostgreSQL container identity/start time and `.env.production`
checksum were unchanged throughout the release.

Image IDs/revisions, runtime health, worker heartbeat, HTTPS redirect/health,
anonymous private-route 401 and attachment-storage integrity passed. New
containers reported no restarts, OOM kills or error keywords in startup logs.
The operator confirmed successful login and library entry after Ctrl+F5.
The full agent-driven authenticated desktop/mobile/logout checklist remains
`NOT_VERIFIED`, separate from this operator-confirmed login recovery.

After verification, the exact four `97146a6` application image tags and unused
layers were removed, increasing free space by 276,160,512 bytes (about 263 MiB).
Removing the consumed transfer archive raised total measured reclamation to
467,345,408 bytes (about 446 MiB). About 12.3 GiB remains available with the new
backup retained. Current images, all backups, business volumes, user data and
other applications were preserved. Release state reports `rollback_revision=none`;
root `current-images.env` links to the authoritative operator state file.
The server checkout was not reset; matching deployment helper contents and
release provenance are retained under the versioned release directory.

## 2026-09-27 bounded merge and synchronized Source Preview release

Source `97146a69233b22da1caf250adac380e3802d764f` was deployed from GitHub
Actions run `36299691874`. Full API and Web quality, PWA/browser matrices,
immutable image inspection and independent artifact inspection passed. The
release archive SHA-256 is
`6875a791165d66a71b7858dc8fd666aaebe80bce20eeb23c592bc2bbedd25f1c`.

Conversation Merge now validates copied message versions, RenderBlocks and
attachment occurrences in bounded batches instead of emitting one unbounded
PostgreSQL `IN` list. Root Admin can control the admission limit in Features &
defaults; migration `20260927_0033` initializes it to 1,000 active messages.
Markdown Source Preview follows the CodeMirror top-visible source position via
source-offset-bearing semantic blocks without making preview scroll control
the editor.

API/worker digest is
`sha256:f53face550496986b2fdf6660298096c3bd3adda94f1775af20cd946bfa3a4d9`;
Web is `sha256:6f5afdd734ac3eb90c8ff32cd488024eff06c75b31b47db89fe5df0160580883`.
The verified five-component backup is
`/opt/chat-reader/backups/chat-reader-20260927T064519Z`. PostgreSQL was not
restarted. Runtime health, worker heartbeat, HTTPS/redirect, anonymous admin
401 and Alembic head passed.

At the operator's direction, no previous application image generation is
retained. Release state explicitly reports `rollback_revision=none`; obsolete
versioned images, the unused unversioned API image and superseded transfer were
removed. The current manifest and image inspection remain on the server, while
the re-downloadable image archive was removed. Backups, named volumes, user
storage and `.env.production` were untouched. Authenticated interactive Web
acceptance is left for the operator.

## 2026-09-26 contextual locator and source toolbar release

Source `2e7e7577b9b6b44e392fed6c00800470ee0a90b4` was deployed from GitHub
Actions run `36242345790`. API and Web quality gates, the default PWA matrix,
independent artifact inspection and the API full suite passed. The release
archive SHA-256 is
`5e77f5f41c9e36024d940a7720cfcaeedf0cbd3d4a2469c839a521a91a8a02f1`.

Production now uses the compact source-editor command surfaces, corrected
CodeMirror first-row selection rendering, and the shared
TOC/attachment/annotation/source locator target registry. API/worker image
digest is
`sha256:a2dd5439a8ce10c08dc85b95be6da165924d3e5087eaf477c23d709bb715aa5a`;
Web is
`sha256:f5ad3416b4fbb6d868e84d57f1a637824aa8e09c3eac890da5df4e7fb72c70d0`.
Runtime health, worker heartbeat, HTTPS health/redirect and Alembic
`20260902_0032` passed. PostgreSQL was not restarted.

The verified five-component backup is
`/opt/chat-reader/backups/chat-reader-20260926T130202Z`. Release state now
records current `2e7e7577` and direct rollback `027a148b`; named volumes,
PostgreSQL data, user storage and `.env.production` were not touched. The
transferred release archive and accidental `chat-reader-api:latest` build
image were removed; only reclaimable Docker build cache was pruned.

## 2026-09-26 editor, preview and 1 GiB attachment release

Source `094abf43aca1195377053a717603a5d3099ba30e` was deployed from GitHub
Actions run `36167970048` using the immutable release artifact. API/Web quality,
browser/PWA gates, image inspection and artifact inspection passed. The release
archive SHA-256 is
`a430b889d45592a52a630c30884b9a5a86e82c032c4987cf5daa991b2c8a66b0`.

Production now runs the bounded Markdown source editor, attachment tray,
revisioned preview/save handoff and Reader high-speed virtualization recovery.
Attachment uploads use 1 GiB with a 1040 MiB exact Nginx route; Import and
Adaptive Import remain 500 MiB with 520 MiB exact routes, and browser preview
remains capped at 50 MiB. Runtime health, HTTPS, worker heartbeat and
`20260902_0032` migration head passed. PostgreSQL was not restarted. The
verified backup is `/opt/chat-reader/backups/chat-reader-20260925T180542Z`.

Deployment cleanup removed four superseded release transfer directories after
exact path validation. They were re-downloadable release archives, not database
backups, named volumes or user import data. Authenticated 1 GiB browser
acceptance remains an operator verification step.

## 2026-09-25 direct large-upload gateway release

Source `b3039300c3df1001b5afe92d0849fe9fc9addeae` was deployed from GitHub
Actions run `36087943707`. API/Web quality, the browser/PWA matrix, immutable
image inspection and independent artifact inspection passed. The release
archive SHA-256 was
`fe49253204d2ea34f3f5bae9e93e5753f0f678111fadeb42b72df235d2d5cc3b`.

The three exact large-upload locations now stream from Nginx directly to the
API's loopback-only `127.0.0.1:8000` listener with
`proxy_request_buffering off`. Browser URLs remain same-origin, while large
request bodies no longer pass through Next.js's 10 MiB request clone. The
500 MiB application limits and 520 MiB exact proxy limits remain active.

API/worker image digest is
`sha256:49f97670c4205d091e4b9139e80c9ba82c2945f1809de32b8affaabc4bccc3c8`;
Web is
`sha256:31809288fea379183bb56fd98b3c0321f359a4e4029e76ddfc02dba1fe0d81b4`.
Migration is `20260902_0032 (head)`, PostgreSQL was not restarted, runtime
health and worker heartbeat pass, HTTPS health is 200 and HTTP redirects to
HTTPS. A 65 MiB anonymous request reached FastAPI and returned the expected
permission response without a Next.js body-limit or proxy-reset error. This is
gateway evidence, not authenticated attachment acceptance; the latter remains
`NOT VERIFIED` for operator-run Web verification.

The already verified five-component pre-release recovery point
`/opt/chat-reader/backups/chat-reader-20260925T020553Z` was retained. The
current and direct rollback (`050f257`) image generations are retained. The
superseded `c3926f4` images, an accidental preflight-only `latest` image,
release transfer archive and all Docker build cache were removed without
touching PostgreSQL, named volumes, imports or the verified backup. Root free
space is 3.6 GiB after cleanup.

## 2026-09-25 500 MiB upload and staging isolation release

Source `050f257ceb702490885bae8aabcbf5a1ce60ba84` was deployed from GitHub
Actions run `36082916518`. API/Web quality, browser and PWA gates, dependency
audit, immutable image construction, image inspection and independent artifact
inspection all passed. Production now uses 500 MiB application limits for
imports and attachments, with exact 520 MiB Nginx locations for Import Preview,
Adaptive Import sessions and attachment upload sessions. Unrelated routes keep
the 60 MiB global proxy boundary.

Attachment disk staging uses an independent nonblocking slot and returns a
retryable 429 when another large attachment is being staged. Parser-backed
imports retain the 512 MiB memory reserve and the Adaptive Import 512 MiB
aggregate bound. The verified five-component recovery point is
`/opt/chat-reader/backups/chat-reader-20260925T020553Z`.

API/worker image digest is
`sha256:fe3c35e36a1024491b546fd55d521969109a5b04be158c9b4713630da2be3eef`;
Web is
`sha256:493545ce7e50e20f29a06fa32e40218be9d82baa490dfae97bd11be50dbad85e`.
PostgreSQL/API/Web are healthy, the worker heartbeat is `alive_idle`, Alembic is
`20260902_0032 (head)`, public HTTPS health is 200 and HTTP redirects to HTTPS.
The current and direct rollback (`c3926f4`) image generations are retained.
Older `1b81b49`, an orphan `latest` image, build cache and the release transfer
archive were removed without touching PostgreSQL, business volumes, imports or
the verified backup. Authenticated production upload acceptance remains for
the operator and is `NOT VERIFIED`.

## 2026-09-24 large attachment upload admission release

Source `c3926f497c0d146c484fb2e0ce46d0a353f0e376` was deployed from GitHub
Actions run `36000296922` after the API/Web quality jobs, independent image
inspection and the full release artifact gate passed. The release keeps the
existing attachment upload session contract but stages large attachment bytes
through a serialized bounded disk path without the import parser memory gate.
The deployed production configuration uses a 100 MiB per-file upload limit, with a 10 MiB heavy
upload threshold, one active heavy slot, queue capacity 8 and a 512 MiB parser
reserve. The API and Web image digests are `sha256:92cf50500aa5ae1063694461cdf464ff194f41362d7f08e6690b88f9400b1849` and
`sha256:44ed2f3780500a31aeee6fb2b5c046bacf32c4784a3966023cde521e055543ed`.

The 2026-09-25 follow-up above supersedes this release's 100 MiB limit and
shared staging admission behavior.

Before replacement, the verified five-component backup was written to
`/opt/chat-reader/backups/chat-reader-20260924T130558Z`. PostgreSQL container
identity remained unchanged. Migration completed successfully; API, worker and
Web were recreated with `--no-build`, and the retained direct rollback is
`1b81b49609f1b955c8d85ec426e898938dcfc90a`. Runtime image revision, health,
worker heartbeat and HTTPS entry checks passed. Authenticated production UI
acceptance remains `NOT_VERIFIED` for operator-run browser verification.

The release transfer archive and the accidental preflight-only `latest` API
image were removed after verification. No PostgreSQL volume, business volume,
user import data or rollback image was removed.

## 2026-09-22 reader navigation release

Release workflow `35703956105` passed the complete API/Web quality, official
dependency audit, browser/security, PWA, authentication, image-build and
independent artifact inspection gates for source
`1b81b49609f1b955c8d85ec426e898938dcfc90a`. King loaded that exact immutable
artifact and ran the existing migration; Alembic is `20260902_0032 (head)`.
The API and import-worker image digest is
`sha256:10bb6145e2a884a8a63680d4e8d639f540c3d0b75841a273d5e91b284a611997`,
and the Web image digest is
`sha256:9a0b67ef0d05ae42353f55d18739c7ad0b54ec2a8a39453d6f106ab68d40258c`.

Before replacement, the read-only attachment audit found 279 active
attachments, 223 asset objects and zero issues. The verified five-component
recovery point is
`/opt/chat-reader/backups/chat-reader-20260922T084555Z`. PostgreSQL was not
restarted; its container identity and start time were unchanged. Runtime image
revisions match the release SHA, API/Web/PostgreSQL are healthy, the worker
heartbeat is `alive_idle`, public HTTPS health is 200, port 80 redirects to
HTTPS, and anonymous private access is 401. The production Nginx import-preview
location has a 110 MiB request limit. `.env.production`, production volumes,
import data and scanner policy were not overwritten. Authenticated production
UI acceptance is `NOT VERIFIED`; the operator will perform it.

## 2026-09-02 settings visibility rollout

Release `7101f6abd6b6d1e84fe50e08a1208da5b9eea3cb` was built and inspected by
GitHub Actions run `33579404027` (API/Web quality, image build and independent
artifact inspection all passed). Archive SHA-256:
`691b71b7822025610d0d80cfc6ef19f33b316f30312042f70b2b31b627f843ef`.

King backup `backups/chat-reader-20260902T014223Z` passed checksum/archive
verification. Alembic remained `20260902_0032`; only API, import-worker and Web
were recreated with immutable image tags. PostgreSQL container identity and
start time were unchanged. Runtime image, health, HTTPS redirect and anonymous
401 checks passed. Deployment did not alter `.env.production`.

The Web change makes Data Archive, Account & Security and owner Skill
management visible to regular users while keeping system maintenance, Import
Formats and Noise Rule Library Root Admin-only. Authenticated production UI
acceptance is `NOT_VERIFIED`; the operator will perform the Web check.

## 工作树账户发布边界（历史记录，2026-09-01）

该段是部署前历史记录。当时仓库包含、但尚未部署多账户认证与 owner 隔离 migration
`20260901_0030_multi_account_users.py`，以及部署管理员配置摘要 migration
`20260901_0031_admin_config_digest.py`。它们引入一个部署管理员、普通用户账号和
私有记录的 owner 范围。2026-09-02 部署记录已取代该段的“尚未部署”状态。管理员凭据不得写入源码、
文档或 shell history，应在服务器 `.env.production` 中同时设置 `ADMIN_EMAIL` /
`ADMIN_PASSWORD`，或使用 `apps/api/scripts/owner_auth.py` 交互式设置。迁移容器仅在
部署配置摘要变化时同步凭据并注销旧会话；相同环境值不会覆盖网页内修改的密码。

## 2026-09-01 Reader hover-surface deployment

Production runs source `93751e52dc7089d0ccd51e6f6cf9cedb1f341fe1` from GitHub
Actions run `33468690421` (attempt 2). The first attempt had one unrelated
Chromium headless `SIGSEGV` in the legacy-library service-worker test; the
rerun passed the complete Web/API quality jobs, browser matrix, image build and
independent artifact inspection.

The deployable archive SHA-256 is
`8fac476e13dc1c0bb94956998abf9f7566933cadf4d8bf91731076c6ce6f1b19`.
API/worker image ID is
`sha256:e1e4fbfeb210a022dcfa947afc521e48141114a8a872feacf710d5da0049549e`;
Web image ID is
`sha256:381855ef049e520348236b88cecc75ce77d0f6eaf33ad07d8593b6ce74e283a3`.

King retained the verified five-component backup under
`/opt/chat-reader/backups/chat-reader-20260901T043304Z/`, ran the existing
migration (`20260829_0029 (head/current)`), and recreated only API,
import-worker and Web with `--no-build --no-deps --force-recreate`.
PostgreSQL container ID and `StartedAt` were unchanged; the read-only
attachment storage audit reported 200 active attachments and zero issues.
Public HTTPS health returned 200 at `/api/health`, anonymous private access
returned 401, and all application containers are healthy/running. The change
removes the shared hover background from Reader message rows only; list-row
hover, current/selected states and locate feedback remain unchanged.

Authenticated production UI acceptance is `NOT VERIFIED` because no approved
owner session was used. The direct rollback release remains `0a217776`.

## 2026-08-31 offline resilience and attachment locator deployment

Production runs source `7d861667e46a6e60092426bf551c975b718c8be7`
from GitHub Actions run `33335620850`. The full quality job passed before the
external Linux builder produced and inspected the immutable images. The release
archive SHA-256 is
`198a995ca27dd43af6b3936eb9a5b5d9363f526899c38b05d363724096e63ec8`.

The retained five-component recovery point is
`/opt/chat-reader/backups/chat-reader-20260830T213040Z`. PostgreSQL and all four
business-volume archives passed checksums, archive listings and isolated
`pg_restore --list`. During backup creation, PostgreSQL 16 confirmed that
`pg_restore --list -` treats `-` as a filename rather than stdin; `backup.sh`
and `verify_backup.sh` now omit that argument and the corrected helpers passed
both creation and independent verification.

King loaded the exact CI artifact, ran the existing migration, and recreated
only API/import-worker/Web with `--no-build --no-deps --force-recreate`.
PostgreSQL was not restarted. API/worker image ID is
`sha256:3534d485db52bd72f09a032038c275ee9106f58a2b9e9f8923cae7b9187a02ae`;
Web is
`sha256:9d015c21a2cd6e4ef5b31ada07dc9a3a6225f18c75c44299e2b34280fde69133`.
OCI revisions match the release source, health and heartbeat checks pass,
Alembic is `20260829_0029 (head/current)`, and the HTTPS, redirect and private
access boundaries are intact. No volume, production environment, import data
or unrelated server file was removed. Authenticated production UI remains
`NOT VERIFIED` because no owner credential was used.

## 2026-08-31 workspace navigation and batch merge deployment

Production runs source `9cc7c4e2b6065bf3bce333a2fc8bb3cfb0ac94fd`
from GitHub Actions run `33325329338` attempt 2. The complete API, migration,
dependency, Reader, Share, Source Editor, attachment, authentication and PWA
quality matrix passed before image construction. Attempt 1 reached only the
last PWA negative matrix and timed out in an optional-cache Service Worker
readiness scenario; the unchanged exact-source attempt 2 passed all ten
negative cases. The deployable archive SHA-256 is
`bb46bc1e497408b1abece1662dcbccad4830185946c0ca7c501bcba996b191ab`.

The retained recovery point is
`/opt/chat-reader/backups/predeploy-20260830T175500Z-9cc7c4e`. Its PostgreSQL
custom dump and imports/exports/offline/assets archives passed restore/archive
listings and checksum verification. King fast-forwarded source, loaded the
prebuilt images, ran migration, and recreated API/import-worker/Web with
`--no-build --no-deps --force-recreate`. PostgreSQL stayed running; no build,
volume deletion, environment overwrite, Scanner start or user-data cleanup was
performed.

API/worker run image
`sha256:662dd41a676886a2b38d4b0a72c2cc76ec75f719c64dea926d04dd2cf0055125`;
Web runs
`sha256:c9e5efe9cd0ceb9cbce74c4f299cf345be1c8aa462d0251e67ce5329d1f54ba3`.
Runtime image identities and OCI revisions match the CI manifest. API, Web and
PostgreSQL are healthy, worker diagnostics are `alive_idle`, public health is
200, anonymous private access is 401, public diagnostics is 404, and Alembic is
`20260829_0029 (head/current)`. Authenticated production UI acceptance remains
`NOT VERIFIED`; no owner credential was used during deployment.

## 2026-08-24 Formula rendering and source-position deployment

GitHub Actions run `32698108862` passed the complete quality and image-build
workflow for source commit `7ff2f92b3aea707b9db3826907c7016d3ac9ac8e` on the
single `master` branch. The deployable image archive was loaded on King and
the existing production Compose migration and `--no-build` replacement flow
was used for API, import-worker and Web.

The temporary pre-deploy recovery point (PostgreSQL plus all four business
volume archives) was verified readable before replacement and deleted after
health acceptance at the operator's request. The temporary transfer directory
was also removed; production volumes, database data and environment
configuration were not removed.

Production API, worker, Web and PostgreSQL are healthy, public health returns
200, the public diagnostics path returns 404, protected diagnostics reports
`alive_idle`, and Alembic is `20260823_0028 (head)`. The current image
generation and its direct rollback generation are retained. Authenticated
production UI acceptance remains `NOT VERIFIED` because no owner credential or
approved browser-control session was used during this deployment.

## 2026-08-24 performance optimization deployment

The `master` runtime source was rebuilt after the list, project and search
query optimizations. The complete quality and image workflow passed, and the
new API/worker/Web images were built at `2026-08-24T01:55:40Z`. Production was
backed up before migration and replacement; the PostgreSQL dump and all four
business-volume archives are readable. API, worker, Web and PostgreSQL are
healthy, public health is 200, anonymous private access is 401, public
diagnostics is 404, protected diagnostics reports `alive_idle`, and Alembic is
`20260823_0028 (head)`.

The server retains only the current Chat Reader image generation and its direct
rollback generation. No production volume, database, environment file,
backup, import storage or unrelated image was removed. Authenticated production
UI remains `NOT VERIFIED`.

## 2026-08-23 existing-conversation cleanup scan

Production runs Alembic `20260823_0028` and the API, worker and Web images
built at `2026-08-23T09:21:16Z`. GitHub Actions run `32630280224` passed the
complete API, Web, browser, authentication, PWA, dependency and image gates.
An earlier exact-source attempt ended only after bundled Chromium crashed in
the default PWA matrix; the successful rerun passed that same matrix.

Before migration, production created and verified a retained five-component
backup containing a PostgreSQL custom dump plus imports, exports, offline and
assets archives. Migration ran before API/worker and Web replacement. All
application services and PostgreSQL are healthy, public health is 200,
anonymous cleanup access is 401, public internal diagnostics is 404, and the
protected container-loopback diagnostic reports `alive_idle`.

The release transfer archive was removed after acceptance. Targeted cleanup
retains only the current Chat Reader image generation and the generation it
replaced; no database, business volume, production environment file, backup or
unrelated image was removed. Authenticated production UI remains
`NOT VERIFIED`; the deployed build passed the isolated cleanup browser gate.

## 2026-08-23 layered content-cleanup detection

Production currently runs the previously deployed layered content-noise
detector and Alembic `20260823_0027`. GitHub Actions run `32588592205` passed
all quality and image
jobs on attempt 2; attempt 1 stopped only after bundled Chromium crashed while
creating the last CSP browser context. The exact-source rerun passed the full
CSP, cleanup, Reader, Share, authentication and PWA matrices. The deployed
image set was built at `2026-08-22T18:00:33Z`.

Before migration, production created a five-part backup containing a readable
PostgreSQL custom dump and readable imports, exports, offline and assets
archives. Deployment loaded the externally built images, ran the migration,
then replaced API/worker before Web. Public health is 200, API/Web/PostgreSQL
are healthy, worker diagnostics report `alive_idle`, anonymous cleanup access
returns 401 and public diagnostics remains 404. Synthetic read-only checks in
the production API container cover private markers, normalized syntax, bounded
fuzzy review, ordinary-prose rejection and Markdown code-span protection.

The transfer archive was removed after loading. Targeted image cleanup retains
only the current generation and its direct rollback generation for API,
worker, migrate and Web. No PostgreSQL data, business volume, production
environment file, backup or unrelated image was removed. Authenticated
production UI remains `NOT VERIFIED`; the deployed build passed the isolated
Source Editor cleanup browser gate.

## Final consolidation deployment contract

This source moves production from Alembic `20260822_0025` to
`20260822_0026` and ships the Source Editor content-cleanup review with the
final Adaptive Import state-machine closeout. Before replacement, retain the
normal PostgreSQL, imports, exports, offline and assets backup. Run migration
with the versioned API image, then replace API, worker and Web with the same
release image set. Verify public health, private-route denial, worker liveness,
protected diagnostics and the Source Editor cleanup boundary. No standalone
gateway service, `.crbundle` route or conversion-download service may be
deployed. Retain the current image generation and the generation it replaces;
remove only older unreferenced Chat Reader images after acceptance.

Final deployment result (2026-08-22): GitHub Actions run `32578788677` passed
quality and image construction on attempt 2; attempt 1 ended only because the
bundled Chromium process exited with `SIGSEGV` in the final PWA matrix. The
deployed image set was built at `2026-08-22T14:47:26Z`. The retained backup has
a readable PostgreSQL custom dump plus readable imports, exports, offline and
assets archives; no separate manual checksum confirmation was used.

Migration to `20260822_0026` completed before API, worker and Web replacement.
All three application services and PostgreSQL are healthy, public health is
200, anonymous cleanup/import requests return 401, and public diagnostics
returns 404. The SSH + container-loopback diagnostic reports an idle live
worker with a recent heartbeat. The interrupted partial backup and deployment
transfer cache were removed. The server retains the final image generation and
the generation it immediately replaced. PostgreSQL, business volumes,
`.env.production` and the retained backup were not deleted or overwritten.
Authenticated production UI acceptance is `NOT VERIFIED`; the same production
build passed isolated Adaptive Import and Source Editor cleanup browser gates.

## 2026-08-22 Adaptive Import recovery deployment

GitHub Actions run `32550720450` passed the complete quality and image-build
workflow on its second attempt. Attempt 1 passed the new Adaptive Import browser
gate, then bundled Chromium crashed while creating the last CSP test context;
the exact-source rerun passed that matrix and every remaining gate. The deployed
API/worker/Web images were built at `2026-08-22T04:19:59Z`.

Before replacement, production created the retained five-part recovery point
`/opt/chat-reader/backups/import-recovery-20260822T042839Z-ea459e4` containing a
readable PostgreSQL custom dump plus readable imports, exports, offline and
assets archives. No schema migration was added; Alembic remains
`20260822_0025 (head/current)`.

Public health returns 200, API and Web are healthy, the worker reports
`alive_idle`, and anonymous Adaptive Import creation/recovery requests remain
denied. The server retains only the image generation built at the timestamp
above and the generation it immediately replaced. The older third generation
and release-transfer archives were removed without modifying PostgreSQL,
business volumes or `.env.production`.

## 2026-08-22 Adaptive Markdown role-boundary deployment

GitHub Actions run `32544978132` passed the complete quality and image-build
workflow. The deployed API/worker/Web images were built at
`2026-08-22T02:09:40Z`. Public health returns 200, API and Web are healthy, the
worker is running, and Alembic remains `20260822_0025 (head/current)`.

The pre-deploy recovery point is
`/opt/chat-reader/backups/import-role-fix-20260822T021617Z-8b5b0e4`. Its
PostgreSQL dump and imports, exports, offline and assets archives passed
readability checks. No manual archive checksum confirmation is part of this
report.

The deployed runtime parsed the reported source shapes without persisting the
source data: the JSON/Markdown pair produced five messages and the standalone
Chinese line-label Markdown produced two. Post-deploy logs contained no
ERROR/Traceback entries. Image cleanup retained only the current generation and
the immediately replaced generation; the older third generation and old
transfer archive were removed without changing volumes, PostgreSQL or
`.env.production`.

## 2026-08-22 Adaptive Import deployment

Adaptive JSON / Markdown import was deployed from `master` after GitHub
Actions run `32534425663` passed quality and image-build jobs. The image set
was built at `2026-08-21T22:57:53Z` for commit
`8b5b0e454ea244936eafa1b6f921d5c66ee5a873`; API, import worker and Web are
healthy, public health returns 200, and Alembic is
`20260822_0025 (head/current)`. The server's current and immediately previous
Chat Reader image generations are retained; older unreferenced Chat Reader
images were removed without touching PostgreSQL, business volumes or
unrelated images.

The pre-deploy recovery point is retained at
`/opt/chat-reader/backups/adaptive-import-predeploy-20260821T231241Z-8b5b0e4`.
Its PostgreSQL dump is readable by `pg_restore --list` and the imports,
exports, offline and assets archives are readable by tar listing. This report
does not require a separate manual archive checksum confirmation. Database
content-addressing, artifact fields and security token/hash primitives remain
unchanged.

The Adaptive Import API is still behind the owner authentication boundary;
anonymous session creation returns 401. Local/CI browser coverage proves the
known-profile, unknown-to-Mapping, learned-profile and batch-family flows.
Production logged-in browser acceptance remains `NOT VERIFIED` until an
approved browser-control session is available.

## 2026-08-21 Large import and semantic Reader copy deployment

The scoped import-pairing and semantic Markdown-copy changes were deployed on
`master` after the exact CI quality and image-build jobs passed. Production API,
worker and Web are healthy, and Alembic remains `20260817_0024 (head/current)`.
The pre-deploy backup is retained at
`/opt/chat-reader/backups/import-copy-20260821T140915Z-95a665d`; its PostgreSQL
dump and four business-volume archives were readable before the replacement.

The production Nginx TLS server includes the versioned exact
`/api/imports/preview` location with a 110 MiB request limit; the default upload
boundary is also 110 MiB for other user-upload routes. The current and immediately previous Chat
Reader image generations remain available for rollback; older unreferenced
Chat Reader images were removed without touching unrelated images or volumes.

Adaptive multi-file import adds an exact `/api/adaptive-import/sessions`
location with a 520 MiB multipart limit. At the time of this deployed release,
the API enforced 100 MiB per file, 512 MiB per session and 500 files; the
default upload boundary was 110 MiB for multipart overhead. The deployed
2026-09-25 release above supersedes these historical limits.

The supplied Desktop JSON/Markdown pair was verified locally as a 66-message
`exact_match` preview in about 1.2 seconds. Production authenticated preview
and clipboard acceptance are not claimed here because the available execution
session has no approved browser-control surface or owner credential; anonymous
requests remain correctly denied by the production auth/CSRF boundary.

## Current authenticated runtime and public Share deployment (complete)

The current runtime adds Alembic `20260817_0024` for independent optional
Share passwords and scoped unlock sessions. The explicit `/share/{token}`
surface is public-by-link by default; owner application routes remain gated.
Password-protected Shares issue only a Share-scoped unlock credential and do
not create an owner session. Production acceptance covers direct public Share
viewing, password gating, revocation and private-route isolation.
For future authenticated-runtime changes, create a verified production backup
using the current five-component procedure, deploy the versioned Compose
configuration with `AUTH_ENABLED=true`, a separately generated long
`AUTH_SESSION_SECRET`, Secure cookies and the fixed 48-hour timeout. Do not
print or commit that secret.

Provision the owner credential only through the running exact API image and
the password-safe operator CLI:

```text
python -m scripts.owner_auth provision
```

The command reads a password from the terminal without echoing it. Keep SSH
operator access as the password-recovery path. Run migrations before serving
the authenticated application, then prove public health, unauthenticated
business denial, a clean-browser login, logout, Share/download gating, PWA
cache lock, worker liveness and protected diagnostics. Do not enable the
password gate with no provisioned owner credential.

## Release M disaster-recovery drill (2026-08-17)

The current restore contract is documented in
`docs/system/DISASTER_RECOVERY_RUNBOOK.md`. It requires a current verified
PostgreSQL custom dump plus `imports`, `exports`, `offline` and `assets`
archives/archive-list validation, and a fresh recovery Compose
project. Run `deploy/recovery_preflight.py` against an explicit JSON plan and
require isolation before any restore mutation; run
`deploy/recovery_integrity.py` inside the exact versioned API image after
restoring. Release M restored the retained backup into two independent targets,
verified Alembic `20260816_0022`, canonical/physical integrity and worker
heartbeat recovery, then removed only the exact recovery resources. Production
runtime, volumes and health were unchanged. A disaster cutover was not
executed by design.

## Release L protected diagnostics and worker liveness

Release L is deployed and changes the API/worker image, adds Alembic `20260816_0022` and adds a
versioned Nginx diagnostics-concealment fragment. The Web runtime is unchanged,
but all services must still be bound to the exact CI manifest images.

Deployment order is security-sensitive:

```text
verify exact source/CI/artifact identity
  -> back up PostgreSQL + imports/exports/offline/assets + Nginx config
  -> install versioned diagnostics gateway fragment
  -> nginx -t and reload
  -> prove public diagnostics returns non-cacheable 404
  -> run migration with the exact immutable API image
  -> set ENABLE_INTERNAL_DIAGNOSTICS=true without exposing other env values
  -> recreate API/worker/Web with --no-build
  -> verify running image IDs and Alembic current=head
  -> query diagnostics through SSH + API-container loopback
  -> verify public denial, idle/busy state, privacy, health and logs
```

Do not expose the API port publicly, proxy the diagnostics path through Next.js,
add a public operator token, build on King or use `latest` as release authority.
The authorized read-only command runs inside the API container; the public path
must remain denied independently. Stale/recovery is tested deterministically in
the isolated suite and must not be induced by killing the production worker.

Production closure evidence (2026-08-16): source
`baca93bdf6f2965c4f5614e296c12d337efc1a0a`, Actions run `31948357231`, artifact
`9264075894`, API/worker ID
`sha256:818c37bc703344ff6ce291c79a805832ad6ab4f24433323c6193622b24857395`,
Web ID
`sha256:83ee77cc5b7b69b90fda804555f6eb3803063491f34aa19f4db50df968ae39a8`.
The pre-deploy backup at
`/opt/chat-reader/backups/release-l-predeploy-20260816T131149Z-baca93b`
passed restore/archive listings and SHA256 verification. Production
`20260816_0022` is head/current, public health is 200, public diagnostics is
denied, and operator diagnostics is available only through SSH public-key plus
API-container loopback. Idle and busy worker states were observed with a
disposable QA job and the QA conversation was removed through the product API.

## Release J cleanup first-apply closure (2026-08-16)

Release J is an operations/evidence closure. It does not change runtime source,
database schema or deployment configuration, and production was not recreated.
The running authority remains Release I source
`7bcd686b59d62fb9907ba09d644637b7af2b3d86` with API/worker image
`sha256:e7800d1a86f9973db3642add2f3236e721846f9d4426f74da54e7da0b0f0b8ea`
and Web image
`sha256:dae7507d89a66ffc086cc3971e2de57907af2781279c19f3f480b35031d66654`.
Actual running identities and OCI revision labels were reverified before apply.

The permanent first-apply sequence is:

```text
verify immutable running identity and health
  -> verify PostgreSQL + imports/exports/offline/assets backup
  -> assert both managed roots are mounted
  -> dry-run A and dry-run B with exact opaque identities
  -> verify ORPHAN_FINAL predicates per identity
  -> final dry-run immediately before apply
  -> apply only approved category and tokens
  -> per-object fresh classification before unlink
  -> post-apply dry-run and old-token idempotency replay
  -> canonical DB/file integrity and production publication smoke
```

Backup `/opt/chat-reader/backups/release-j-precleanup-20260816T081840Z-7bcd686`
passed five SHA-256 checks, PostgreSQL restore listing and four archive listings.
The approved set was four `ORPHAN_FINAL` Export files totaling `659,673` bytes.
Apply deleted exactly that set with zero failed, changed or absent results.
Post-apply eligible categories were all zero; replaying the old tokens deleted
zero and skipped all four as stale.

Canonical counts and Export/Offline file integrity were unchanged. API/Web/
PostgreSQL remained healthy, the worker remained running, Alembic stayed
`20260806_0021 (head/current)` and public health returned 200. Production
Chrome published/downloaded a disposable committed Export and proved it was
protected from cleanup; QA deletion used the product API with 404 readback.
The recent final file remains `UNSAFE_PROTECTED` by the 24-hour grace window.

Automatic cleanup remains disabled. Do not schedule the CLI, lower the grace
window, apply another category, delete the recent QA file manually, run
AssetObject GC, prune volumes or treat `latest` as release authority. Release J
test/evidence commit `81fb441f51984330042625aac4dabddfd78b0ebc` passed Actions
run `31936666151`; its images were not deployed because runtime source did not
change.

## Release I upload-token atomicity closure (2026-08-16)

Release I changes only Source Editor upload/save coordination and API
defense-in-depth. It adds no migration or storage-format change. Production
runs runtime source `7bcd686b59d62fb9907ba09d644637b7af2b3d86` from successful
Actions run `31934088629`.

The permanent deployment sequence is:

```text
exact source commit and successful Actions run
  -> independently verified artifact SHA-256 and image manifest
  -> verified PostgreSQL + imports/exports/offline/assets backup
  -> preserve Release H immutable images and backup
  -> explicit immutable API_IMAGE/WEB_IMAGE binding
  -> Alembic current/head preflight
  -> recreate --no-build
  -> compare actual API/worker/migrate/Web identities with the manifest
  -> health and security headers
  -> production aggregate transient-reference audit
  -> isolated Chrome real chooser/upload/save/reload acceptance
```

`LATEST_TAG_IS_NOT_RELEASE_AUTHORITY = TRUE`. A running image mismatch stops
acceptance even if health is 200. Never build Next on King, replace production
environment files, delete volumes, run broad Docker pruning or repair canonical
message content directly.

Before and after deployment, the production audit must run the same
source-aware active-reference classifier and output only an aggregate count.
It must not print source, token, filename, conversation title or IDs. A nonzero
count requires separate operator approval for data repair; Release I must not
rewrite user content automatically.

After identity passes, create a disposable QA Conversation through the product,
use the real Source Editor file chooser, observe Save blocked while unresolved,
then save after canonicalization. API/reload evidence must show `cr-asset://`
present and `cr-upload://` absent, Viewer must open the attachment, enforced CSP
must report zero legitimate-path violations, and QA cleanup must use the product
API with 404 readback. The deterministic race authority remains the pre-
production Playwright matrix; no production test hook is allowed.

The independently verified release archive SHA-256 is
`dd082f902e4c84cb2a1466735da80dd2659119f087518703b98838b2f66c04f8`.
The manifest and actual running identities are:

| Service | Expected and actual image identity | Match |
| --- | --- | --- |
| API / worker / migrate | `sha256:e7800d1a86f9973db3642add2f3236e721846f9d4426f74da54e7da0b0f0b8ea` | yes |
| Web | `sha256:dae7507d89a66ffc086cc3971e2de57907af2781279c19f3f480b35031d66654` | yes |

Backup `/opt/chat-reader/backups/release-i-final-20260816T074726Z-7bcd686`
passed PostgreSQL restore listing, imports/exports/offline/assets archive
listings and SHA-256 verification. Deployment used explicit immutable commit
tags, migration from the exact API image and `--no-build`. Production health,
headers and Alembic `20260806_0021` passed before Chrome acceptance.

Three independent real chooser/upload/save/reload flows produced canonical-only
source, opened the saved Markdown attachment in Viewer and emitted zero
legitimate-path CSP violations. An isolated PWA profile passed offline startup
and reconnect. QA cleanup used the product API with 404 readback. The final
aggregate scan reported zero active transient references. Release H immutable
images and backup remain direct rollback; `latest` remains convenience only.

## Release H CSP enforcement closure (2026-08-16)

Release H changes the Web response from Report-Only to one enforcing
`Content-Security-Policy`. `RELEASE_H = PASS`; production runs immutable source
`da160a9c9a34dfe670fc67262cf3c8c9eedba07a`.

The immutable sequence is unchanged:

```text
verified Actions artifact and SHA-256
  -> verified PostgreSQL + imports/exports/offline/assets backup
  -> immutable API_IMAGE/WEB_IMAGE binding
  -> Alembic current/head preflight
  -> recreate --no-build
  -> compare actual API/worker/migrate/Web image identities with manifest
  -> health
  -> raw public header and isolated-Chromium CSP acceptance
```

`LATEST_TAG_IS_NOT_RELEASE_AUTHORITY = TRUE`. Keep Release G immutable API/Web
images and its verified backup as direct rollback. Do not run Next on King,
overwrite production env, delete a volume, change Scanner, or use broad Docker
pruning.

Public header acceptance must inspect raw header arrays, not only a merged map.
The application document response must have one effective enforcing policy;
Report-Only is absent unless a future strictly narrower shadow is separately
approved. The external gateway must not append a conflicting policy. API raw
attachment responses keep their independent `default-src 'none'; sandbox`.

After running-image identity passes, isolated Chrome must cover Library,
Reader, Rich Markdown/Shiki/KaTeX, PDF real worker and Range, image/Markdown
Viewer, Share, Source Editor, mutation cache, clean-profile PWA install,
offline/reconnect and 390x844 Share focus. Legitimate-path enforced violations
must be zero. A harmless test-only external resource attempt must be blocked by
the deployed policy without a server-side mutation. CSP reporting remains
browser evidence only; no public reporting endpoint is introduced.

### Release H final evidence

- Actions run `31906595581` completed SUCCESS. The archive SHA-256 is
  `abb3f48ce6ab833fa9abb222a304b8c26ac42c458ab232e94789acbc3e0b32c5`.
  API/worker/migrate image identity is
  `sha256:a8604d1518a623eacc5171171d1105ff2eeb84f0371e93a3535f36a9d9264ba1`;
  Web identity is
  `sha256:0f37153f34d86fe514f0e58a14bf8f7a358e9f0975dbad64d3f529cc97915c66`.
  King independently verified the checksum, image architecture, commands and
  manifest before recreation.
- Backup `/opt/chat-reader/backups/release-h-20260815T204036Z-da160a9`
  contains the PostgreSQL custom dump and imports, exports, offline and assets
  archives. `pg_restore --list`, all archive listings and all SHA-256 values
  passed. The initial aggregate verifier exited only after those validations
  because a PowerShell CRLF reached its final file-list `sort`; an independent
  re-verification closed that tooling-only result before deployment.
- The release directory binds exact commit tags through `API_IMAGE` and
  `WEB_IMAGE`; migration preflight/current/head remained `20260806_0021` and
  the migrate execution used the manifest API image. API, worker and Web were
  recreated with `--no-build`. Actual running Compose image identities match
  the manifest before health/browser acceptance.
- API/Web/PostgreSQL are healthy, worker runs, Scanner remains disabled and
  `/api/health` returns `200` with a server-owned request ID that correlates to
  the structured completion event. The public `/library` response has exactly
  one enforcing policy, no Report-Only and no `X-Powered-By`; Release A headers
  remain present.
- Isolated production Chrome passed real forbidden-resource enforcement,
  Reader/Rich Markdown/KaTeX/MathML, Source Editor mutation/reload,
  Markdown/image Viewer, PDF `6.2.108` real worker/nonblank canvas/authenticated
  `206` Range, desktop and 390x844 Share focus, and PWA offline/reconnect with
  zero legitimate-path violations. QA Conversations were deleted through the
  product API and a final list check found none remaining.
- Release G immutable API/Web images
  `sha256:d95bb99660f3bafd7e64ef7866e49947797ec26a55328671fdd7afe3044ac331`
  and
  `sha256:6684742dbe6960d6ee4f4632b61048765407266344685c3fd616bce2e6c848e6`
  plus its verified backup remain direct rollback. `latest` remains only a
  convenience alias. No broad image cleanup or business-volume cleanup ran.

## Release G PDF.js deployment closure (2026-08-16)

Release G changes the browser PDF engine to official stable
`pdfjs-dist 6.2.108`. CI and Web build/runtime images use Node `22.13.1` while
Next `16.3.1`, React `19.2.8`, Webpack and all data formats remain frozen.

```text
RELEASE_G = PASS
CI_RELEASE_ARTIFACT = PASS
PRODUCTION_DEPLOYMENT = PASS
RUNNING_IMAGE_IDENTITY = PASS
ROLLBACK_RELEASE_F = RETAINED
```

The permanent immutable-image contract from Release F applies unchanged:

```text
verified CI artifact and SHA-256
  -> immutable API_IMAGE/WEB_IMAGE binding
  -> PostgreSQL + imports/exports/offline/assets backup and validation
  -> Alembic current/head preflight
  -> recreate --no-build
  -> inspect running API/worker/migrate/Web identities
  -> compare with manifest
  -> health, headers/CSP and isolated-Chromium acceptance
```

`LATEST_TAG_IS_NOT_RELEASE_AUTHORITY = TRUE`; `latest` remains only a
convenience alias. Any running-image mismatch stops acceptance even if health
is `200`. King must not run a Next build, overwrite `.env.production`, start
Scanner, delete a volume or use broad Docker pruning.

### Release G final evidence

- Source `1b752b77063893feefef01756af9deda559f30a5`; Actions run
  `31896564657` completed SUCCESS. Archive SHA-256 is
  `0d3c460815a562f0e25aab5f0750bc46aa85b5a153ddcb52238018bf7cfeede4`.
- API/worker/migrate image identity is
  `sha256:d95bb99660f3bafd7e64ef7866e49947797ec26a55328671fdd7afe3044ac331`;
  Web identity is
  `sha256:6684742dbe6960d6ee4f4632b61048765407266344685c3fd616bce2e6c848e6`.
  The image archive, manifest, architecture and entrypoints were independently
  checked before transfer and King recomputed the same archive hash.
- Complete backup
  `/opt/chat-reader/backups/release-g-20260815T170643Z-1b752b7` contains the
  PostgreSQL custom dump plus imports, exports, offline and assets archives.
  `pg_restore --list`, all archive listings and every SHA-256 entry passed.
- The release directory stores a copied production Compose file, a protected
  `release-images.env` and `compose-release-g` wrapper. The wrapper clears
  inherited image/Compose variables and binds exact commit tags through
  `API_IMAGE` and `WEB_IMAGE`; `.env.production` was not overwritten.
  Alembic current/head preflight was `20260806_0021`, the migrate execution
  used the expected API image, and API/worker/Web were recreated with
  `--no-build`.
- Expected and actual running image IDs match for API, import worker, migrate
  and Web. This identity gate passed before health or browser acceptance.
  API/Web/PostgreSQL are healthy, worker runs, Scanner is disabled and public
  `/api/health` returns `200` with a server-owned request ID.
- Production responses retain `X-Content-Type-Options`, `Referrer-Policy`,
  `Permissions-Policy` and CSP Report-Only; `X-Powered-By` is absent.
  Isolated production Chrome passed real same-origin PDF worker, exact
  library/worker version, single/multi canvas, authenticated owner/Share
  `206` Range, Share scope, Fit Page/Width, 110% zoom, page navigation,
  maximize/Escape/focus, cached PDF offline and reconnect. No unexplained PDF
  worker/Wasm CSP violation was observed. Malicious/corrupt fault fixtures
  remained production-equivalent only.
- Immutable Release F `c9ddae1e9cd5c94c406f357a152304105e6d20b0`
  API/Web images and its verified backup remain available for direct rollback.
  `latest` remains only a convenience alias. No broad image cleanup, business
  volume deletion, database change, Scanner change or King-side Next build was
  performed.

## Release F Next 16 deployment contract (closed, 2026-08-15)

Release F is a Next `16.3.1` / React `19.2.8` framework migration. The
candidate is built externally with `next build --webpack`; King never runs a
Next build. `LATEST_TAG_IS_NOT_RELEASE_AUTHORITY = TRUE`: `latest` is only a
convenience alias. Production authority is an immutable commit tag or digest
recorded in the release manifest.

The required sequence is:

```text
quality gate
  -> image build/inspect
  -> package manifest and SHA-256
  -> explicit API_IMAGE/WEB_IMAGE immutable binding
  -> backup and Alembic preflight
  -> recreate --no-build
  -> docker inspect running API/worker/migrate/Web image identities
  -> compare every identity with the manifest
  -> health, security headers, CSP Report-Only and browser acceptance
```

Container health is not deployment acceptance until running image identity
matches the manifest. A mismatch stops acceptance immediately. Release E
immutable API/worker/Web images and its verified backup remain the direct
rollback source. No Alembic or Dexie schema migration is part of this release.

### Release F final evidence

- Source `c9ddae1e9cd5c94c406f357a152304105e6d20b0`; Actions run
  `31887198941` completed SUCCESS. Archive SHA-256 is
  `739435634b6a4ebe52597d9db6887c3599c10a6fb5441f1032b01981923e5b84`.
- API/worker/migrate digest is
  `sha256:4856d1a275c178418d2495dc0cd2b67cf9d94fe660c5100d7d4a84c5b2af0f9a`;
  Web digest is
  `sha256:d7ac14aa3c3f2955e109c6cd933cf3ac350992e0fe99b93071507674a4790670`.
  King recomputed the archive hash and the four running service image IDs
  match these manifest identities exactly.
- Backup `/opt/chat-reader/backups/release-f-final-20260815T134803Z-c9ddae1`
  contains PostgreSQL custom dump plus imports/exports/offline/assets
  archives. `pg_restore --list`, tar listings and all five SHA-256 checks
  passed. Release E rollback images remain retained.
- The Release F compose file was used from the immutable release directory
  with the existing `.env.production`; only `API_IMAGE` and `WEB_IMAGE` were
  supplied as immutable commit tags. Migration preflight was unchanged at
  `20260806_0021`, and API/worker/Web were recreated with `--no-build`.
  No volume, database, environment file or Scanner service was changed.
- Post-deploy API/Web/PostgreSQL are healthy, worker is running, Scanner is
  disabled, and `/api/health` is `200`. Actual production responses contain
  the Release A security headers and a server-owned `x-request-id`; `X-Powered-By`
  is absent. Isolated Chromium passed PWA shell/offline/reconnect, Reader
  KaTeX/MathML, mobile Share focus, mutation/Source Editor, attachment Viewer
  and disposable PDF canvas acceptance.
- A production Chromium CSP Report-Only listener observed zero violations on
  `/library` and the Reader route; CSP remains report-only and no policy was
  broadened.

## Release E PWA resilience closure (2026-08-15)

- Runtime source `1591fd9bdab3d12d7928f6421845173cb1b1b81e`; Actions run
  `31874712687`; archive SHA-256
  `ff07fdab24d729b173f3f1abc9facfe730f5ec88ea6a326445c64d3f1b633f1d`.
  API/worker/migrate image is
  `sha256:f360fefd4a4881e695bfb5a1a6a81f2f096adfbd2149981ca0191caaac6808f8`;
  Web image is
  `sha256:f1d33ca458b3a2e6af249796972399c281feffce831eac00c4babadf9e2ed35f`.
- King independently verified the archive and retained verified backup
  `/opt/chat-reader/backups/release-e-20260815T084805Z-1591fd9`. The backup
  contains a readable PostgreSQL custom dump and imports, exports, offline and
  assets archives; all five checksums and archive listings passed.
- The first recreation remained on the prior images because the CI archive
  carries immutable commit tags and Compose resolves `latest`. Container image
  ID verification caught this before acceptance. The verified commit tags were
  then explicitly retagged to `latest`, migration preflight was repeated and
  API/worker/Web were recreated again with `--no-build`. Final container IDs
  match the manifest. No business state changed during the first recreation.
- Post-deploy API/Web/PostgreSQL are healthy, worker runs, Scanner remains
  disabled and Alembic is `20260806_0021 (head)`. Production headers retain
  `nosniff`, strict referrer policy, bounded Permissions Policy, CSP
  Report-Only and no `X-Powered-By`.
- Isolated production Chromium verified an active coherent shell, 75/75
  critical cached resources, offline Library restart, reconnect and 390px
  reflow. Read-only Reader QA verified KaTeX plus MathML without overflow;
  mobile Share retained one dialog and restored focus after one Escape. No
  production fault injection, data mutation, Next build, volume deletion,
  `.env.production` overwrite, Scanner start or automatic cleanup occurred.

For future archive deployments, load the commit-tagged images and explicitly
retag all four service images to `latest` before running production Compose.
Always verify the resulting container image IDs against the release manifest;
source HEAD alone is not runtime-image evidence.

## Release C superseding closure (2026-08-15)

- Runtime commit `e58b750357d92bba314737582a94493829c038e2`; Actions run
  `31856041473`; archive SHA-256
  `023c2eb4bea5e216c323a457454a627a3d4a72e7c4b9a99361f1501e59ed8a71`.
- Image digests: API/worker/migrate
  `sha256:58868488dacf5722c3b12cc50cd191532067384e507dbb7d4a043672ff96570b`;
  Web `sha256:f814e1a2ac2c1d6df5aa9fc9418d9a7c42f57f9bb7472cb41b467df5fde0cea6`.
- Backup `/opt/chat-reader/backups/release-c-mobile-focus-20260815T013334Z-e58b750`
  passed custom-dump, archive-listing and checksum verification. King used
  explicit production compose/env, migration preflight and `--no-build`.
- Post-deploy API/Web/PostgreSQL, worker, Scanner-disabled state and Alembic
  `20260806_0021` passed. Production responses verified `nosniff`, strict
  referrer policy, bounded Permissions Policy, CSP Report-Only and absent
  `X-Powered-By`; public diagnostics remains intentionally `404`.
- A real 390x844 Chrome check found overlapping mobile utility and Share sheets.
  The final code unmounts inactive sheets and restores the logical More trigger;
  focused desktop/mobile E2E and production read-only smoke pass with one Esc
  closing Share and focus returning to More.
- After health verification, only exact obsolete Chat Reader image tags and an
  incomplete duplicate backup were removed. Current/latest images, verified
  backup, release archive, volumes, PostgreSQL and `.env.production` remain.
  No business-data cleanup or volume deletion was performed.

## Release C final deployment (2026-08-14)

- Source `8d0ad66d65bb069176970ea814d9a6b08e04322c`; Actions `31789905868`; artifact SHA-256 `577594e63ed351de39cdfb56c02e385bff1ef0bbfe90285ddd9d0441aaabedd7`.
- Image digests: API/worker/migrate `sha256:dfc11cda21f78ce77b9b451e886689f97842e1929a6e6618bfcaf8626a312c2a`; Web `sha256:69d228b578c35626f37577102afcbd7ad40c7e61191edafe6e14747379ab38b6`.
- Backup `/opt/chat-reader/backups/release-c-final-20260814T100144Z-8d0ad66` passed PostgreSQL custom-dump listing, four business-volume tar listings and checksum verification. King used explicit production compose/env, migration preflight and `--no-build`; no Next build, volume deletion, environment overwrite or Scanner start occurred.
- Post-deploy API/Web/PostgreSQL health, worker, Scanner-disabled state and Alembic `20260806_0021` passed. Production headers were verified: `nosniff`, strict referrer policy, bounded Permissions Policy, CSP Report-Only, and no `X-Powered-By`.
- Request ID production verification passed after a first post-deploy logger-level finding was fixed in `8d0ad66`: success and controlled 404 IDs correlate to structured request events; raw query markers and raw access-log lines are absent. Public diagnostics remains disabled/404; internal CLI diagnostics is the safe fallback.
- Cleanup dry-run twice: `SAFE_TEMP=0`, `ORPHAN_FINAL=3 / 655,810 bytes`, `SUPERSEDED_ARTIFACT=0`, `UNSAFE_PROTECTED=30 / 236,550,537 bytes`, stable and complete. No application artifact was deleted and manual cleanup approval was not requested. Exact old/intermediate image tags and release-transfer directories were removed only after health, retaining current `8d0ad66`, rollback `32a980b`, all volumes and backups.

## Release C deployment and cleanup checklist (2026-08-14)

- Build only from committed source through `quality -> build-images -> inspect -> checksum -> artifact`. King never runs a Next build.
- Back up and verify PostgreSQL plus imports, exports, offline and assets before replacement. Use explicit production compose/env and `--no-build`; never use `down -v` or overwrite `.env.production`.
- Keep `ENABLE_INTERNAL_DIAGNOSTICS=false` unless the gateway/VPN is proven to block the public route. When it stays disabled, use `python -m scripts.internal_diagnostics` inside the API environment.
- Confirm production success and controlled 404 responses contain `X-Request-ID`, and correlate the same ID with the redacted `api_request_completed` log. Do not inject destructive 500 failures in production.
- Run `python -m scripts.artifact_cleanup` twice in dry-run mode. Compare category counts/bytes and opaque tokens with the Release B baseline. No path, filename or user content belongs in release evidence.
- Deployment does not authorize deletion. Present any stable eligible category/count/bytes for separate operator approval. Apply only explicit approved tokens, then rerun dry-run, health, current Offline download and current Export download checks.
- Automatic cleanup remains disabled. AssetObject, Attachment, successful retained Export, Import source, backup and unknown path deletion is prohibited.

## Release B deployment checklist (2026-08-14)

- Build Release B only from a committed source revision through the existing external quality -> image -> inspect -> checksum -> artifact workflow. King must not run a Next build.
- Before deployment back up PostgreSQL and the current import/export/offline/asset business volumes. Verify the dump with `pg_restore --list`, archive readability and checksums; retain the current release as rollback.
- Use the explicit production compose/env target and `--no-build`. Never run `down -v`, delete volumes, overwrite `.env.production`, start Scanner or perform a migration unless separately approved.
- Artifact publication contract is documented in `docs/system/ARTIFACT_LIFECYCLE_CONTRACT.md`: staging -> validation -> unique final publish -> worker transaction commit -> old cleanup. Cleanup is dry-run only in Release B.
- After health checks, run isolated QA Share focus, Offline package replace/previous-package continuity, Export immediate download and normal Import smoke. Production must not receive injected commit failures; those are production-equivalent tests.

Final evidence: source `32a980bb7cc6ab5a30dc2b3a47d6f6c19acfa8da`, Actions run `31736593196`, archive SHA-256 `aa1bd95a4567be87c43d5e86a5bd17602d738402b37bef7922ca93d87f8b4088`, API image `sha256:14478427325f395be4d54ce6cccb2fdcff8de7fcf97503a547e11cd57c4696aa`, Web image `sha256:0f544a7c39c735a84d59b81b4d08abb5cd7061f8f41c613f74ef72b4a59062e4`, backup `/opt/chat-reader/backups/release-b-final-20260813T194413Z-32a980b`. King checksum, custom dump listing and four volume archive checks passed before `--no-build` replacement.

The production dry-run reported four unreferenced final candidates totaling 659,673 bytes and 29 protected artifacts totaling 236,546,674 bytes. Release B did not delete artifacts. Image cleanup retained current `32a980b`, rollback `1d366fb` and `latest`; no backup, volume, PostgreSQL data or production environment file was changed.

## Manual TOC refresh release (2026-08-13)

- Commit `9d338a001c612bfd837de6a9ee5d06cdb684df61`; GitHub Actions run `31621723794`; artifact SHA-256 `8b0123f93a382535d378e16d5d5a046049ba245870d955dc009e1262cbbdca1b` matched locally and on King.
- Pre-deploy backup `/opt/chat-reader/backups/toc-refresh-20260813T012000Z-9d338a0` contains PostgreSQL plus import/export/offline/asset volumes. SHA-256, `pg_restore --list` and every tar listing passed before image replacement.
- King fast-forwarded source, loaded external images, ran the existing migration preflight and recreated API/import-worker/Web with `--no-build`. It did not run Next build, overwrite `.env.production`, delete a volume or start Scanner. API/Web/PostgreSQL are healthy, worker runs and Alembic is `20260806_0021`.
- Production Chrome passed the isolated current-conversation UI/task flow and QA cleanup. All-conversation section rebuilding remains production-unexecuted to avoid rewriting real derived Heading data; the actual worker branch passes API integration tests.
- After replacement health, only the superseded `9e3bc99` Chat Reader image set and release-transfer archive were removed. Current `9d338a0`, rollback `3ed9dc7` and `latest` remain. `/opt/chat-reader/releases` is 4 KiB and root free space is about 16 GiB. Business volumes, PostgreSQL, `.env.production`, backups and unrelated images were untouched.

## Import and Rich Markdown v4 release (2026-08-12)

Current production runtime is commit `3ed9dc75e650223b05663000b6429074e1ba4c1b`, built externally by GitHub Actions run `31614666602`; artifact SHA-256 is `e718641b046edadab0560e84363c4d0e0618e994b461a622c29109443c480b92`. Verified backup `/opt/chat-reader/backups/import-rich-v3-20260812T151526Z-9e3bc99` contains readable business-volume archives and PostgreSQL custom dumps validated with `pg_restore --list`.

King fast-forwarded source, loaded the prebuilt images, ran the existing migration preflight and recreated API/import-worker/Web with `--no-build`. API/Web/PostgreSQL are healthy, the worker runs, Scanner remains stopped and Alembic is the single head `20260806_0021`. Real Chrome read-only acceptance confirmed Rich Markdown v4 on both reported source shapes; the second full source renders `41/41` display formulas/MathML with zero residual bracket paragraphs.

After health and browser acceptance, cleanup removed only the intermediate `e69a510` and superseded `336486b` Chat Reader image sets and the two verified transfer directories. Current `3ed9dc7`, rollback `9e3bc99` and `latest` remain. `/opt/chat-reader/releases` is empty and root free space is about 17 GiB. No business volume, PostgreSQL data, `.env.production`, retained backup, user file or unrelated service image was touched.

## Archived project and consumed-inline math release (2026-08-12)

Archived-project deletion commit `0f004f7ce79cc6b97e68a8756c6ea21d6a75cc9f` was built by Actions run `31576690022`; artifact SHA-256 is `1d34431be81000854736a1185264a523ec875db5252c3bb0ea8b1c1f4f6a4d67` and verified backup is `/opt/chat-reader/backups/project-delete-20260812T0810Z-0f004f7`. King used migration preflight and `--no-build`. Real Chrome verified the guarded project lifecycle and retained conversation. Cleanup retained current `0f004f7`, rollback `336486b` and `latest`; it removed only obsolete Chat Reader archives/images and left about 5.2 GiB free. Volumes, PostgreSQL, `.env.production` and backups were untouched.

The follow-up Rich Markdown release upgrades only the Web AST compatibility policy to `ai-rich-markdown-v2`; no API, model, export field or migration changes. Release evidence: commit `9e3bc99595dfc958c0167763a68b95890b98f431`, Actions run `31580890665`, artifact SHA-256 `493f080d973c7b2aedcf3e61f18762471f613a04599b0bd051943afe16de4dba`, verified 434 MiB backup `/opt/chat-reader/backups/rich-inline-20260812T090711Z-9e3bc99`. King used the existing migration preflight and `--no-build`; API/Web/PostgreSQL are healthy, worker runs and Scanner is stopped.

Real Chrome on the reported page read-only confirmed `(n^6)`/`(k)` inline compatibility and `[f(x)=x^2]`/compact standalone bracket display compatibility. Source Preview started collapsed; explicit expansion produced 108 display formulas and 130 MathML trees with zero math errors and no page overflow. The editor was closed without saving. Cleanup retained current `9e3bc99`, rollback `336486b` and `latest`, removed the deployment archive plus superseded `0f004f7` layers, and left `/opt/chat-reader/releases` at 4 KiB with about 4.1 GiB root free space. Volumes, PostgreSQL, `.env.production`, backups and unrelated images were untouched.

Storage-pressure cleanup was performed only after validating the retained recovery chain. Fifty redundant historical backup snapshots were removed from `/opt/chat-reader/backups`, accounting for 13,701,926,937 bytes. The July 30/31 baseline artifacts, verified `final-closure-20260811T030600Z-38c57c1`, rollback `rich-markdown-followup-20260812T072512Z-336486b`, and current `rich-inline-20260812T090711Z-9e3bc99` were retained. The three complete recent restore points passed SHA-256, tar readability and PostgreSQL `pg_restore --list`; no container mounted the backup directory. Backups now occupy 1.5 GiB and `/` has 17 GiB available (56% used). Do not infer from historical release sections below that every per-release backup is still retained.

## AI Rich Markdown rollout (2026-08-12)

This release changes only the Web Markdown parser/render pipeline, Source Editor preview, deterministic offline KaTeX font inventory and an attachment-draft state handoff. It adds no dependency, API contract, export field, database model or migration. Build the Web/API images in GitHub Actions or another external Linux builder; King must only verify/load the artifact, run the existing migration preflight and recreate services with `--no-build`.

After deployment, use a synthetic QA Conversation to verify `\(...\)`, `$...$`, `\[...\]` and `$$...$$`, currency/code exclusion, GFM/footnotes, Source Editor canonical-source preservation and Markdown attachment inline/Viewer rendering. Verify `/library` prepares an active shell containing same-origin `KaTeX_*` fonts. Do not use real conversation content for screenshots. Remove obsolete image tags only after API/Web/PostgreSQL health, worker state, migration head and Chrome acceptance pass, while retaining the previous release as rollback.

Release evidence: commit `4d07ce40fd8f130c219e8535bcd2c2f8d9910d97`, Actions run `31560459470`, archive SHA-256 `c47168693d2d3efb9aca3ca8fe4b7ff122a08ee511ce9cfeef77f10c0442a2e5`, verified backup `/opt/chat-reader/backups/ai-rich-markdown-20260812T034100Z-4d07ce4`. King used explicit production migration preflight and `--no-build` recreation. API/Web/PostgreSQL are healthy, worker runs, Scanner is stopped and Alembic remains `20260806_0021`. Production Chrome synthetic QA passed Rich Markdown DOM/source/security/overflow checks. Cleanup retained current `4d07ce4` and rollback `3b544fe`, removed obsolete `1cdadc4` tags/layers and the transferred archive, and did not touch volumes or `.env.production`.

Bare-bracket/Source Preview follow-up evidence: commit `336486b89c12c1536763698feda4c550502b49eb`, Actions run `31573557959`, artifact SHA-256 `c3e6463a9689061430d7b28a7970550553cab6fdcf2020d2f2b19b04a96627e3`, verified backup `/opt/chat-reader/backups/rich-markdown-followup-20260812T072512Z-336486b`. King fast-forwarded source, loaded the external images, ran migration preflight and recreated API/worker/Web with `--no-build`. API/Web/PostgreSQL are healthy, worker runs, Scanner remains stopped and Alembic is `20260806_0021`. Real Chrome passed the exact reported Conversation formula and preview-default-collapsed checks. Cleanup retained current `336486b` plus rollback `4d07ce4`, removed `3b544fe` and the transfer archive; volumes and `.env.production` were untouched.

## Offline shell and static Skill rollout (2026-08-11)

The release adds only static Skill files and browser-local offline export code; no migration is required. The service-worker allowlist must include `/skills/` so both Skill files participate in the deterministic shell revision. Build the Web image on the external Linux/GitHub Actions builder. On King, verify the artifact checksum, back up PostgreSQL and business volumes, run migration preflight, and recreate with `up -d --no-build`. Do not build Next on King, overwrite `.env.production`, remove volumes, run `down -v`, or start Scanner.

After deployment, verify `/library` can interact while shell reconciliation is pending, the same current-conversation-files entry appears in Offline Reader, missing cached files show `offline-unavailable`, and `.context.zip` results expose the two Skill languages. Remove old image tags only after the replacement Web/API/worker images are healthy and rollback tags remain.

Release evidence: commit `3b544feb97257722763437fc5c9206f80b3e68db`, Actions run `31486218261`, archive SHA-256 `1e83d68a5f3c7321e9e9d6f2d5602b043aa32ae127ab5cf3c320e75fa3b7bfe7`, verified backup `/opt/chat-reader/backups/offline-context-20260811T112745Z-3b544fe`. King used migration preflight and `--no-build` recreation. API/Web/PostgreSQL are healthy and worker is running. Cleanup retained current `3b544fe` and rollback `1cdadc4`, removed obsolete `b6ce0e6` tags/layers and the transferred archive, and did not touch volumes or `.env.production`.

## 2026-08-10 release evidence

### Focus lifecycle closure

Commit `ed9116abd496684a1bb50c2e5891d4bc0879e05e` was built externally by GitHub Actions run `31374507130`. King verified release archive SHA-256 `a6132d7801253da105893967a87e373a151587795c1c220ecb741f53bba1788b`, ran the production-compose migration preflight, and recreated API, import-worker and Web with `--no-build`. PostgreSQL and existing imports were backed up with verified checksums at `/opt/chat-reader/backups/stabilization-20260810T0815Z-248b771`; storage directories absent on the server were not fabricated as successful archives. No volume or `.env.production` was modified, ClamAV remained disabled, Alembic stayed at `20260806_0021`, and final API/Web/PostgreSQL health checks passed.

### Lifecycle stabilization release

Commit `200cf9ea01c57a2ab5fa344688a4a77f70c154b9` was built externally by GitHub Actions run `31362680316`. The image archive SHA-256 was verified locally and on King as `f864e609c5a108e8fd98545d73d1ff037f4e39a7ff2257a7da6b7a61d7310154`. Before update, King created `/opt/chat-reader/backups/stabilization-20260810T064736Z-200cf9e` with a validated PostgreSQL custom dump and read-only import/export/offline/asset volume archives plus checksums. King fast-forwarded source, loaded the prebuilt archive, ran the existing migration preflight, and recreated API, worker and Web only with `--no-build`; `.env.production`, PostgreSQL and all named volumes were unchanged. Post-deploy API/Web/PostgreSQL are healthy, worker is running, `/api/health` is `ok`, capabilities retain Scanner `disabled`, and Alembic remains `20260806_0021`.

The remote Compose version does not support `run --no-build`; it never ran that unsupported command successfully. Migration used `docker compose ... run --rm migrate`, which consumed the already loaded `chat-reader-migrate:latest` image. The service recreation still used `up -d --no-build --no-deps`.

Commit `5cc491f3a8a1b398735c0e5b84629731a13da0bf` was built by GitHub Actions run `31325841867` and deployed from archive SHA-256 `d75a66b214932a542fc39f8630f674128f134b61eb51445da59eb75cce117f17`. PostgreSQL and business-volume backup completed at `/opt/chat-reader/backups/csv-table-20260810T010711Z`; King ran migration preflight and `up -d --no-build`. The release adds CSV/TSV Table/Raw Viewer behavior. Previous service image tags were removed while current SHA and `latest` tags were retained; no production volumes or `.env.production` were changed.

Follow-up commit `6d025e7fdcca47334e8020ed8b615f9c4d40d928` removes redundant legacy attachment captions only. It was built by Actions run `31347470091`, archive SHA-256 `158dc6e03d2fa6abb536a1c0a66e297e8c42e17512db57b7af6e4e1afb5f88f9`, and deployed with the same `--no-build` procedure. The checked backup above remains the pre-release recovery point because neither release changed schema or persistent data.

## Merge worker resource control

- Default worker limit: `IMPORT_WORKER_MEMORY_LIMIT=640m` through Compose interpolation.
- Deploy incrementally after PostgreSQL/business-volume backup. Never run `docker compose down -v` and never overwrite server `.env.production`.
- Before replacing a runaway legacy merge, cancel the exact active merge task, restart only `import-worker`, verify rollback/no active merge, then deploy the optimized worker.

最后核验：2026-08-05

本页描述可复用的部署程序。特定发布的镜像、哈希和 Chrome 结果保留在 [execution/DEPLOYMENT_CHECKLIST.md](execution/DEPLOYMENT_CHECKLIST.md)，不应复制为永久配置。

## 拓扑与前提

```text
Internet HTTPS
  -> reverse proxy
  -> Next.js Web :3000
       -> ordinary /api/* -> FastAPI :8000
  -> exact large-upload /api paths -> loopback FastAPI :8000
  -> PostgreSQL 16
  -> single import/background worker
```

生产 Compose 文件为 `docker-compose.production.yml`，服务包括 `postgres`、`migrate`、`api`、`import-worker` 和 `web`。Web 与 API 只绑定宿主机 loopback；API 的 loopback 端口仅供 Nginx 三个精确大文件上传 location 使用。PostgreSQL 仅位于内部 network。

服务器需要 Docker Compose、足够磁盘、可用 swap/内存、`.env.production` 和外部 HTTPS 反向代理。至少配置强 `POSTGRES_PASSWORD`、正确的 `PUBLIC_WEB_BASE_URL`、`WEB_BIND_ADDRESS` 与 `WEB_PORT`。

## 数据持久化

| Volume | 内容 | 回退时处理 |
| --- | --- | --- |
| `postgres-data` | canonical 数据、偏好、任务、批注等 | 不删除；先 dump 再迁移 |
| `import-storage` | 原始 source artifacts | 独立备份 |
| `export-storage` | 临时导出 artifact | 可过期清理，但发布时不要覆盖 |
| `offline-storage` | 离线 package artifacts | 独立备份 |
| `asset-storage` | 附件对象、暂存和派生物 | 独立备份；不得删除 |

禁止执行 `docker compose down -v`。镜像回退不等于数据回退；数据库 downgrade 必须单独审批和演练。

## 首次部署

```bash
cp .env.production.example .env.production
# 编辑 .env.production，填入强密码、公开 URL 和绑定地址
# First load the exact-source CI images and select their API_IMAGE / WEB_IMAGE.
# King never builds application images, including on first deployment.
docker compose --env-file .env.production -f docker-compose.production.yml up -d --no-build
docker compose --env-file .env.production -f docker-compose.production.yml ps -a
curl -fsS http://127.0.0.1:3000/api/health
```

将反向代理 upstream 指向 `127.0.0.1:<WEB_PORT>`，由代理处理 TLS、HTTP 到 HTTPS、请求体上限和访问控制。仓库中的 `deploy/nginx-chat-reader.conf` 只是 HTTP 示例，不是生产证书配置。当前生产配置已把 `520m` 请求体上限限定在精确的导入预览、Adaptive Import 和附件上传 location，并将这些请求直接流向回环 API；其他 route 保持全局 `60m` 上限。

## 发布前检查

1. 记录当前 commit、dirty worktree、Compose 状态、镜像 ID、磁盘、内存和 swap。
2. 使用显式上传清单；排除 `.env*`、storage、数据库、备份、日志、缓存、临时目录和 `tsbuildinfo`。
3. 运行本地 lint、typecheck、API pytest、相关 Playwright 和 production build。
4. 生成 PostgreSQL dump，并用 `pg_restore --list` 验证可读性。
5. 独立备份 import/offline storage；为当前 API、worker 和 Web 镜像添加回滚标签。

附件发布还必须备份 `asset-storage`，并确认 `ATTACHMENT_SCANNER` 策略。约 2 GiB 的 King 主机固定使用 `disabled`，不启动 `scanner` profile；`ALLOW_UNSCANNED_ATTACHMENTS=true` 只允许单用户继续使用，所有对象仍显示 `scanner_disabled`。未来本地 ClamAV 需要资源充足节点与 `--profile scanner`，更推荐配置独立 `RemoteScanner`。

在创建附件备份或替换镜像前，先对当前数据库与 local asset volume
执行只读对账：

```bash
$COMPOSE exec -T api python -m scripts.verify_attachment_storage
```

默认输出只包含扫描范围和 issue 聚合；缺失文件、大小不一致、越界
storage key、活动 Attachment 缺少可用 AssetObject、对象目录无主文件或
扫描上限截断都会返回非零。怀疑同大小内容被替换时使用
`--verify-sha256`；只有现场调查需要对象身份时才使用
`--include-identities`，不要把输出持久化到文档。命令不读取对话正文，
不删除/移动/修复任何文件，并排除由现有 lifecycle 流程管理的
`quarantine`、`temp` 和 `s3-cache`。S3 backend 返回 not-applicable，不能
被记录为 local filesystem PASS。

2026-10-31 候选审计还纳入 `ContextMemberObject` / `SkillFileObject`；
发布前必须使用包含这些引用的版本，不能依赖旧附件专用审计隔离文件。
`orphan_classification_safe=false` 或 `complete=false` 时不得把结果用于
孤立对象处置；非法引用、符号链接及扫描失败均 fail closed。即使为 true，
也只表示分类完整，不自动授权删除。原保留件与独立副本不在清理范围。

数据库备份脚本：

```bash
chmod +x deploy/backup.sh
./deploy/backup.sh
sha256sum -c backups/chat-reader-<timestamp>/SHA256SUMS
pg_restore --list backups/chat-reader-<timestamp>/postgres.dump >/dev/null
./deploy/verify_backup.sh backups/chat-reader-<timestamp>
```

The backup helper now writes a timestamped directory containing the PostgreSQL
custom dump plus read-only `imports`, `exports`, `offline`, and `assets`
archives. It validates the database table-of-contents and each archive before
publishing the directory, then writes `MANIFEST` (including source SHA and
backup schema) and `SHA256SUMS`. Set
`COMPOSE_FILE`, `COMPOSE_ENV_FILE`, `BACKUP_DIR`, or
`BACKUP_HEADROOM_KB` to use an explicit production location. Before writing,
the helper requires enough free space for the current uncompressed database and
business volumes plus 256 MiB default headroom. It never deletes existing
backups or application volumes.

`verify_backup.sh` is a read-only pre-restore check. It validates the manifest,
all five checksums, four tar archives, and the PostgreSQL custom dump through an
isolated `postgres:16-alpine` container with no network and no mounted volume.

### Two verified backups and component reuse (deployed 2026-10-06)

The accepted policy retains the latest **two verified** server backups. There is
no additional 30-day retention and no off-site copy configured. Image upload/load
retries do not trigger another data backup; every actual stop-write/migrate cycle
still requires a fresh consistent backup.

Deploy `backup.sh` together with `backup_volume_reader.sh` and
`backup_housekeeping.py`; the reader must match the calling scripts. The latter supports
host Python **3.6+**, avoiding the former report's modern typing requirement.
`backup.sh` defaults `BACKUP_DEDUPLICATE=1`: it verifies the previous snapshots and
reuses only byte-identical component archives by hardlink, then re-verifies the
new staging directory before a single rename publishes it. It keeps the v1
five-component layout and existing recovery commands. Unchanged bytes are shared:
these are two logical snapshots, **not independent physical recovery copies**.
`BACKUP_DEDUPLICATE=0` disables reuse without changing the restore format.

After application release acceptance succeeds, execute the checked-in finalizer:

```bash
python3 deploy/backup_housekeeping.py report --backup-dir /opt/chat-reader/backups
python3 deploy/backup_housekeeping.py prune --backup-dir /opt/chat-reader/backups --release-verified
```

Both commands verify five SHA-256 values, four tar streams and PostgreSQL TOC via
an existing `postgres:16-alpine` image (`--pull=never`, network disabled). Set
`--postgres-image` to the actual installed matching server image, or `--pg-restore`
to a local matching tool. No image is built. The prune command requires two
verified points before unlinking exact older members; unknown/incomplete/corrupt
or linked directories are held. Reports distinguish released bytes from shared
references and do not claim shared inode bytes twice.

Backup creation and pruning share `.backup-operation.lock`. An interrupted process
may leave this lock; establish that its operation has ended before removing the
empty lock directory. Do not delete old recovery points just to make space for an
unverified new backup. Failed releases keep their existing points. A temporary
third snapshot is expected while acceptance is pending. The older read-only
`backup_retention_report.py` remains available under Python 3.10+; its defaults are
now two/latest and zero age days, but its structural report is not full verification.

## 低内存 King 发布

2026-10-16 operational correction: the legacy `verify_runtime_health.sh` launches
full in-container diagnostics and caused a real old-API host OOM when repeated.
Do not run it repeatedly on the shared King host. This accepted release instead
used checksummed task-scoped Docker health/image checks, fixed read-only SQL for
the worker heartbeat/head/active work, and public HTTPS. Evidence/migration
one-offs ran alone with CPU/memory bounds while application writers were stopped.
Use the [accepted low-memory procedure](execution/UX_RELEASE_2026-10-16.md#accepted-low-memory-deployment),
not a blind replay of the illustrative legacy health command below. These
operational guards do not waive attachment, backup, migration or data gates.


King 不再承担 Web 镜像编译。2026-08-06 的发布证明，即使暂停 worker，原机 `next build` 仍可能杀死 PostgreSQL checkpointer。必须在 CI 或独立 Linux 构建机完成镜像，再通过 registry 或 `docker save/load` 交付：

```bash
COMPOSE='docker compose --env-file .env.production -f docker-compose.production.yml'
$COMPOSE up -d postgres
# 在独立构建机生成并推送/传输 web、api、import-worker 镜像
$COMPOSE pull api import-worker web  # 使用 registry 时
$COMPOSE run --rm migrate
$COMPOSE up -d --no-deps api import-worker
$COMPOSE up -d --no-deps web
$COMPOSE ps -a
./deploy/verify_runtime_images.sh <release-sha>
./deploy/verify_runtime_health.sh
./deploy/verify_https_entry.sh https://chat.example.com
```

`verify_runtime_images.sh` is read-only. It fails unless the running API,
import-worker, and Web containers all carry the expected immutable OCI source
revision, and prints their image IDs for the release evidence record.

`verify_runtime_health.sh` is also read-only. It requires healthy PostgreSQL,
API, and Web containers, a running worker container, and an `alive_idle` or
`alive_busy` heartbeat from the protected in-container diagnostics command.

`verify_https_entry.sh` refuses an `http://` base (including the invalid
`http://host:443` form), requires public `/api/health` to return 200 over TLS,
and checks that port 80 redirects only to the expected HTTPS origin.

The deployable Actions artifact is named
`chat-reader-images-<full-source-sha>-<run-attempt>`. Download that exact name,
then compare `release-manifest.json` with the requested source and attempt:

```bash
gh run download <run-id> --name chat-reader-images-<full-source-sha>-<attempt>
```

After the complete archive is staged on the server and before creating the
backup or running `docker load`, run the combined capacity preflight:

```bash
sh deploy/preflight_release_space.sh /opt/chat-reader/releases/chat-reader-images.tar.gz
```

The preflight validates the gzip/tar stream, measures its expanded size, reads
the current PostgreSQL and four business-volume sizes, and checks the backup,
Docker root, and transfer filesystems. When paths share a filesystem their
requirements are added rather than checked independently. The staged archive
is already reflected in available space; a separate 128 MiB transfer headroom,
512 MiB image headroom, and the backup helper's 256 MiB headroom are conservative
defaults. Override only the documented `*_HEADROOM_KB` variables when an
operator has measured evidence. The script removes nothing and refuses to run
when the archive or backup directory is missing.

如果使用 `docker save/load`，先在 King `docker load`，再执行同样的 migrate 和 `up -d --no-deps`。不得以增加 swap 或暂停 PostgreSQL 来换取原机 Web 构建。

本轮附件 migration 后还需验证：

```bash
$COMPOSE exec -T api python -m alembic current
$COMPOSE exec -T api python -m scripts.purge_legacy_deleted_conversations
curl -fsS http://127.0.0.1:3000/api/capabilities
```

遗留 deleted conversation 清理脚本默认 dry-run；只有 PostgreSQL 和业务 volume 备份已验证后才使用 `--execute`。不可恢复删除没有产品级恢复入口。

如果 shell 不支持变量形式，逐条写出相同 Compose 前缀。出现 OOM、Docker daemon 重启或数据库恢复事件时，停止发布结论，先检查 PostgreSQL、migration、日志并重新生成和校验数据库 dump；不要把容器重新启动等同于成功。

## 发布后验证

```bash
docker compose --env-file .env.production -f docker-compose.production.yml ps -a
docker compose --env-file .env.production -f docker-compose.production.yml logs --tail=200 migrate api import-worker web
curl -fsS http://127.0.0.1:3000/api/health
```

配对 Markdown 正文合同升级后，先在 API 容器运行只读统计，再在备份确认可用后创建修复版本：

```bash
docker compose --env-file .env.production -f docker-compose.production.yml exec -T api python -m scripts.backfill_exporter_markdown
docker compose --env-file .env.production -f docker-compose.production.yml exec -T api python -m scripts.backfill_exporter_markdown --apply
```

命令幂等且不修改 schema；它只处理原始 JSON/Markdown 仍可验证、current version 仍由 import 创建的配对消息，手动或系统后续编辑跳过。

至少确认：

- PostgreSQL/API/Web healthy，worker running，migrate exited 0。
- 生产 `alembic current` 与源码单一 head 一致。
- `/api/health`、首页、Reader 和 `/library` 返回正常。
- 本次新增 API、Reader 跳转/刷新恢复、Share/Export、离线增量和移动端关键路径按风险复验。
- `/api/capabilities` 必须报告 scanner `disabled`、未扫描可用、基础预览开启、复杂预览关闭；附件 UI 不得显示 clean/safe。
- 日志没有新增 error、exception、traceback、fatal、panic 或持续重启。

生产 OpenAPI 不保证通过 `/api/openapi.json` 暴露；接口存在性可从容器内 `app.openapi()` 或测试环境核验。

## 回退

1. 停止继续发布，保留失败日志和当前镜像 ID。
2. 将 API/worker/Web 指回发布前回滚标签；不要删除 volume。
3. 若 migration 向后兼容，通常保留新增列；确需 downgrade 时先在备份副本验证。
4. 恢复后重新检查 health、migration、worker 和关键只读路径。
5. 数据异常时使用已验证 dump 在隔离环境演练，不直接覆盖唯一生产数据库。

## 运行维护

- 定期执行并异地保存 PostgreSQL dump；另外备份 import/offline volumes。
- 配置 Docker 日志轮转；Compose 已限制 json-file 大小和文件数。
- 监控磁盘、内存、swap、PostgreSQL health、worker 存活和 failed jobs。
- 定期验证恢复流程，而不仅是验证备份文件存在。
- 应用内置隔离账户与设备会话；公网仍必须提供 HTTPS，并保留账户、Share 与同源请求边界。详见 [认证合同](system/AUTHENTICATION_CONTRACT.md)。
# 2026-08-09 Addendum

Build Web/API images on GitHub Actions or an external Linux builder. King only pulls the verified image, runs the existing migration preflight and recreates services with `--no-build`. Do not run `next build`, start ClamAV, remove volumes, or overwrite the server `.env`.

The complex attachment Viewer is a browser-side lazy Worker and has no server dependency. The production deployment remains `ATTACHMENT_SCANNER=disabled`; unsupported complex formats continue to download.

## 2026-08-10 Reader Scroll Release

GitHub Actions run `31385483844` produced the verified `e4bc9c3` artifact (`1deddb658a8c663111e530ffd793cb3f437cc9498ca68fded7dd498934f8c777`). King was backed up, loaded and recreated with `--no-build`; no migration was added and the single Alembic head remained `20260806_0021`. API/Web/Postgres health checks passed. The rollback backup is `/opt/chat-reader/backups/reader-scroll-20260810T120035Z-e4bc9c3`; it includes PostgreSQL and the import/export/offline/asset storage archives with checksums.

Production Chrome read-only wheel verification recorded zero reverse wheel steps and six mounted messages. Exact 360px, browser zoom and forced-offline negative cases remain explicit verification debt rather than unconditional PASS.

## 2026-08-10 Reader Scrollbar-Thumb Gap Closure

GitHub Actions run `31398377216` built commit `771f4c864df7d7dea619a17eb19339ae971a2f28`. The release archive SHA-256 `b8c6dc8e7769cfe4e03e9523595b179f50308a045f78ebe8beb71a44291e1000` matched locally and on King. The existing verified rollback backup `/opt/chat-reader/backups/reader-scrollbar-20260810T141005Z-5e50a6e` was retained; it contains the validated PostgreSQL dump and import/export/offline/asset archives. King loaded the prebuilt images, ran the existing migration preflight and recreated API, worker and Web with `--no-build`. No volume, `.env.production`, Scanner setting or database schema changed.

Post-deploy API/Web/PostgreSQL are healthy, the worker is running, public `/api/health` returns `ok`, Scanner remains `disabled`, and Alembic is `20260806_0021 (head)`. Real Chrome read-only acceptance on the reported production conversation dragged the native scrollbar thumb across distant positions in both directions; the destination viewport immediately contained 15 and 14 rendered blocks respectively, with no blank virtual-message shell. The bridge's synthetic in-page `scrollTo()` is not treated as production pointer evidence because it bypasses the native scrollbar input path; the deterministic large-jump invariant is covered by production-build Playwright.

## 2026-08-11 Final Release Closure

- Runtime commit: `38c57c12191bb85ebca0a7caf9aea80f11070993`.
- External build: GitHub Actions run `31453697905`.
- Release archive SHA-256: `430dd0d88c927a6329da132aced75c742124ac4035b4c05c348bdbeda549e11c`, verified locally and on King.
- Backup: `/opt/chat-reader/backups/final-closure-20260811T030600Z-38c57c1` (about 406 MiB). The PostgreSQL custom dump passed `pg_restore --list`; import/export/offline/asset archives passed checksum and archive listing.
- Deployment: verified images loaded, existing migration preflight run, API/import-worker/Web recreated with `--no-build`. No volume deletion, `.env` overwrite, local Next build, Scanner start or schema migration occurred.
- Post-deploy: API/Web/PostgreSQL healthy, worker running, Scanner disabled, Alembic `20260806_0021 (head)`.

Production QA writes were isolated. Disposable conversations were removed through the supported API and QA Share was revoked. The empty QA Project remains because no project-delete endpoint exists; import-preview residuals without a safe owner-delete API were not removed by SQL.

The first migration invocation accidentally selected the repository's default compose file, created a separate empty `chat-reader-postgres` container and `chat-reader_chat-reader-postgres-data` volume, then failed before running Alembic. Inspection proved the production `chat-reader-postgres-1` and `chat-reader_postgres-data` remained healthy. The two exact empty resources were removed immediately; deployment then used explicit `-f docker-compose.production.yml --env-file .env.production` for migration and service recreation. The empty resources are not recoverable, contained no business data and were never mounted by production.

## 2026-08-11 Attachment Workspace And Cursor Release

- Runtime commit: `1cdadc4f90115d7b46ce55d07a2b4f23c90471d4`; GitHub Actions run `31470442426`; archive SHA-256 `429fb5384dc1dbf57eec68aecad4632c01bd71a58fca6ea9f276468c6d8630fb`.
- Backup `/opt/chat-reader/backups/file-workspace-cursor-20260811T075200Z-1cdadc4` contains a PostgreSQL custom dump and import/export/offline/asset archives. Checksums, `pg_restore --list` and tar listings passed before replacement.
- King performed `git pull --ff-only`, `docker load`, explicit production migration preflight and `--no-build` recreation. No Next build, schema migration, volume deletion, `.env.production` overwrite or Scanner start occurred.
- After API/Web/PostgreSQL health, worker, Alembic and production Chrome acceptance passed, cleanup removed only 48 exact Chat Reader tags belonging to 12 older commits. The retained set is current `1cdadc4`, rollback `b6ce0e6` and `latest` for Web/API/import-worker/migrate. Do not replace this targeted retention policy with `docker image prune -a` on King.
- Image storage decreased from 4.919 GB to 2.510 GB; root filesystem moved from 97% used/1.4 GB free to 90% used/3.9 GB free. Business volumes and non-Chat-Reader images were not touched.
## 2026-08-13 Formula-heavy Reader performance deployment

- Commit `0645a846766d3bdc19d33c7ce2211f1f4f7172d0` was built externally by GitHub Actions run `31657452407`. The verified image archive SHA-256 is `15a95edc2ed726909a7ae3ff89ef7c6cd0ccf8f6a2ee5d2c50568812ea9d8ff9`.
- Before replacement, King created `/opt/chat-reader/backups/reader-formula-perf-20260813T013528Z-0645a84`. PostgreSQL custom dump passed `pg_restore --list` using PostgreSQL 16, all import/export/offline/asset archives passed tar readability, and the generated `SHA256SUMS` verified all five files.
- King loaded the external archive, ran the existing migration preflight, and recreated only API, import-worker and Web with `--no-build`. PostgreSQL and all business volumes remained running and unchanged; no migration was added. Alembic remains at the single head `20260806_0021`.
- Post-deploy API/Web/PostgreSQL health checks passed, the worker is running, `/api/health` is `ok` both locally and through `https://chat.king.2bd.net`, and `/api/capabilities` continues to report `scanner_provider=disabled`, `scanner_enabled=false`.
- After health verification, only the superseded `3ed9dc7` Chat Reader image tags/layers and the verified transfer archive were removed. Current `0645a84` and rollback `9d338a0` image sets remain. `/opt/chat-reader/releases` is empty and root free space is about 16 GiB. No user data, PostgreSQL, business volume, `.env.production`, backup or unrelated image was removed.
- Production Chrome read-only recheck opened the reported conversation after deployment and found 16 KaTeX nodes with 16 MathML trees, one mounted message, and no page-level horizontal overflow. The repeated-wheel measurement did not complete after the browser connection timed out, so the continuous production wheel budget remains `NOT_PRODUCTION_VERIFIED`; these DOM checks must not be generalized into a full scroll-performance PASS. The browser-independent focused layout tests and production build passed before deployment.
## Release A preflight (2026-08-13)

The current release gate is defined in [Release Safety Baseline](system/RELEASE_SAFETY_BASELINE.md). Before production Compose evaluation, provision `ATTACHMENT_CURSOR_SECRET` outside the repository and verify only that it is present, non-placeholder and non-default; never print it. No minimum length is enforced. `APP_ENV=production` fails fast otherwise, and Compose requires the value for migrate/API/worker.

The GitHub workflow is now `quality -> build-images -> inspect -> checksum -> artifact`. Only the final artifact is deployable. On King, explicitly use the production compose/env files, verify the archive SHA-256, validate the PostgreSQL custom dump with `pg_restore --list`, validate each business-volume archive, retain the current rollback image, run migration preflight, and recreate with `--no-build`. Do not build Next, overwrite `.env.production`, start Scanner, run `down -v`, or delete named volumes.

After replacement, verify Web/API/PostgreSQL health, worker state, Scanner disabled, Alembic current, all four HTTP security headers, absent `X-Powered-By`, and CSP Report-Only compatibility in Library, Reader, Rich Markdown/KaTeX, Mermaid, Viewer/PDF, Share and PWA registration. CSP enforcement, Next supported-LTS migration and PDF.js supported-line migration are separate future tracks.

### Release A candidate and deployment block

Actions run `31706522862` produced the inspected `linux/amd64` candidate for commit `08df7a1a880c63a4d05df46b8e0a271b16088c7f`. The independently verified archive SHA-256 is `25687fa7b91db5a518d42ccb61892015ff5fb90fc717f820de03a2719846a6b5`; API image ID is `sha256:7eec3604e1b9ef31b93b9fda867f9967e62e025747a235fe1ab1058c89ea9edb` and Web image ID is `sha256:201c867b3259fef2020b8a84708c0964e5361e32b32a0be293b76868cb90ef02`.

Deployment is intentionally blocked before backup/load/recreation because the production environment does not currently configure `ATTACHMENT_CURSOR_SECRET`. No secret was generated, displayed or written; no image, volume, `.env.production` or production service was changed. The current release remains healthy. Provision the secret manually outside the repository, then rerun the workflow from the current commit and resume at backup/checksum/migration/`--no-build` deployment. The Release A candidate is evidence of a valid build, not evidence that its headers or fail-fast behavior are live in production.

The subsequent preflight found a configured custom value but it failed the then-current 32-character minimum. The user explicitly removed only that minimum-length rule. Continue to reject missing, development-default and known-placeholder values; never expose the configured value in logs or evidence.

### Release A production closure (2026-08-13)

- Runtime commit: `1d366fb0b3e74f865f1cbc455e3f5d6afeaa5911`; GitHub Actions run: `31713379831`.
- Final archive SHA-256: `52b809f4b484db3a180c06f46587130b79d6c3f6a999f1f8651eb12411910b59`. King recomputed the same value before loading the external images.
- Image digests: API/worker/migrate `sha256:650d9c9fdcd1f686c7adb1c34f27f37c5cb961206202cc2a0b60519fe5aa3a6f`; Web `sha256:6a273fc0bed72217b6307be2c3a8fd55ee2839a9b8efaebf11f85bf35d8579e1`.
- Backup: `/opt/chat-reader/backups/release-a-closure-20260813T151932Z-1d366fb`. PostgreSQL custom dump, import/export/offline/asset archives, checksums, and archive listings passed validation. The recorded rollback source is `0645a846766d3bdc19d33c7ce2211f1f4f7172d0`; its retained image set remains available.
- Secret preflight was boolean-only: configured, non-default and non-placeholder all passed. The secret value was never emitted, stored, or modified. The guard no longer requires a minimum length.
- Deployment used `docker compose -f docker-compose.production.yml --env-file .env.production`, migration preflight and `--no-build` recreation. It did not build Next on King, remove volumes, replace `.env.production`, start Scanner, or change schema.
- Post-deploy API/Web/PostgreSQL are healthy, worker runs, Scanner is disabled, and Alembic current/head is `20260806_0021`. Public headers are present: `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, the documented Permissions Policy and CSP Report-Only; `X-Powered-By` is absent.
- The release transfer archive was removed after health and browser acceptance. An exact image audit then removed only the third-oldest superseded `9d338a0` Chat Reader tags/layers. Current `1d366fb`, `latest`, direct rollback `0645a84`, and the validated backup remain; post-cleanup services stayed healthy. No business volume, database data, user import, `.env.production`, backup, or unrelated image was removed; root free space is about 16 GiB.

### Root Admin configuration (2026-09-02)

The deployment-managed administrator is the single immutable Root Admin identified
by `ROOT_ADMIN_USER_ID`. Its email and password are authoritative in the server
`.env.production` pair `ADMIN_EMAIL` / `ADMIN_PASSWORD`; changing that pair and
rerunning the existing migration/deploy flow applies the new deployment identity.
An unchanged pair does not overwrite a password changed in the Web UI.

Root-only administration is exposed under Settings > Administration for users and
approvals, registration/invitations, system Skills, feature policy, application
data archives, and security audit. Normal users remain owner-scoped. System backup
uses the existing `.cr` application archive, excludes secrets/environment/logs,
and restores only into an empty instance; it is not a PostgreSQL or host-volume
snapshot.

### Root administrator deployment closure (2026-09-02)

CI run `33555589087` produced the immutable release
`108ab40a77e16f6e28034cfa50af668b861d15cf`. The verified archive SHA-256 is
`930afdf0720d5ab6e512beefba6af00de1f892b8d35483e223ed057eff290967`.
The verified pre-deploy recovery point is
`/opt/chat-reader/backups/chat-reader-20260901T204455Z`.

Production was migrated with the exact API image to Alembic
`20260902_0032 (head)`, then API, import-worker and Web were recreated with
explicit immutable image tags and `--no-deps`. PostgreSQL was not restarted or
replaced. Runtime image identity, API/Web/PostgreSQL health, worker heartbeat,
HTTPS redirect/health and anonymous admin `401` all passed. The previous
`ba287e1aebe182fa232992da436a450569121eac` image set remains the direct
rollback. Authenticated browser acceptance is `NOT_VERIFIED`; the operator will
perform Web verification separately.
当前未部署的帮助/运行状态与构建来源说明见
[Deployment And Environment](system/DEPLOYMENT_AND_ENVIRONMENT.md)：`BUILD_REVISION`
只用于镜像构建，省略显示未知；发布镜像检查验证实际嵌入的 revision。


### Local Context migration 0044 (not released)

`20261002_0044` follows `20261002_0043` as the single local head, adding Context
binding/receipt, candidate, revision, adopted-state and private member tables.
No canonical conversation or message columns are rewritten. SQLite upgrade and
downgrade/schema parity pass; disposable PostgreSQL concurrency/FK acceptance is
added but remains unexecuted locally. Context return/adoption, lifecycle cleanup
and archive integration are unfinished, so this checkpoint is not deployable.
Production remains on 0042. Do not deploy merely because the local migration exists.
## Migration 0059 — implemented 2026-11-05, deployed 2026-11-06

The original implementation/CI task did not authorize deployment. A later explicit
user request authorized the release recorded at the top of this page. Production
now has the single head `20261105_0059`:
nullable session rejection reason, Share creation-intent uniqueness, metadata-only
title-date repair and a bounded worker private-search backfill. Exact-source CI,
stopped-writer backup, `alembic upgrade head` and migration-state checks passed;
the existing single worker committed the derived backfill, 52/52. This is not
authenticated production search-UI acceptance.
Downgrade removes the new column/index and queued migration job, not user data;
do not undo populated index dates or restore raw content dates.

Use the checked-in Python runtime/build locks in the image. The synthetic local
restore drill is not permission to restore production or replace its `.env`.
