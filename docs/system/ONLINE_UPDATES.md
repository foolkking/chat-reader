# 网页升级与恢复

- [核心数据差分备份](CORE_BACKUP.md) · 0074 仅允许相同 schema 的程序更新。备份调度不由网页更新触发，旧维护工具不用于例行备份。

**生产状态（2026-12-30）** 已人工部署并核准登记 `v0.1.86/0074`。API 控制通道检查更新成功，没有更高候选。程序回退指针为 `.85/0074`。当前未启用只读程序 profile，此版本对也没有签名快切授权。不得据此执行网页切换或回退。生产 PostgreSQL 已[启用逻辑复制](../deployment.md#production-86-wal)，[恢复点和容量核对](CORE_BACKUP.md#r2-admission)独立于更新器。见[当前部署核验](../deployment.md#production-86)和[旧版登记记录](../evidence/production-deploy-2026-12-17/reader-v0.1.73.json)。

隔离验收 `52514596085/1` 使用合成数据及受签名授权的测试版本对。作业 `162484877481` 分别切换 Web、API 和二者组合，每种冷、热缓存各 5 轮，共 30 次升级及 30 次回退。从点击到确认，升级最长 9.960 秒、回退最长 9.301 秒。这些计时不适用于人工部署，也不能替代现役与目标版本之间的签名证明。

**升级 0072 → 0074 需要独立维护。** 网页只执行受签名证明约束的同数据格式应用更新和回滚。数据库、附件和切换期间写入的对话保持最新。跨版本维护、灾备恢复和旧数据回收均需单独操作。详见[迁移部署边界](../deployment.md#storage-0074)和[日常使用与容量边界](#管理员日常使用)。

<a id="manual-registration"></a>
## 人工部署后核对宿主登记

宿主 CLI 的 `audit-registration` 和 `accept-registration` 只接纳已人工部署、已验证的程序版本对。它们不运行迁移、重建容器、改写网关或恢复数据。使用经发布验签的整套工具，停止控制进程以释放协调锁，保持状态回执进程和业务服务在线。两条命令均须 root 身份，同时持有协调锁和适配器锁。

1. 在私有配置目录中分别放入现役版和回退版的签名 `update-v1.json`，命名为 `registration-active.json`、`registration-rollback.json`，签名文件名追加 `.sig`。若有旧 Candidate，还需其完整匹配的 `registration-candidate.json` 和签名。文件须为 root 持有的 0600 普通文件，目录为 0700。永远不要移除原登记或候选引用的制品。
2. 运行 `updater audit-registration`。核对两份指针、签名版本、配置与卷指纹、数据库身份、运行镜像、主域和已登记别名。当前部署必须比登记和候选更新，回退版必须与现役版同 schema 和 ABI。拒绝配置漂移、混装、活动作业、待确认准备、未完成的配置操作和维护围栏。
3. 独立复核输出中的版本及摘要后，将审核通过的 JSON 存为 `registration-approval.json`，只将 `expires` 从 0 改为未来 24 小时内的 Unix 秒。`updater accept-registration` 在替换前重测全部条件。保留 `registration-<原登记摘要>.before.json`、`.intent.json` 和 `.done`。意外中断时仅可在原始前态或精确后态、证据齐全且批准仍有效时重跑。出现第三种状态时保留现场并停查。
4. 重新启动控制服务，核对状态中的现役版本和候选检查。历史 Candidate、作业和快速切换授权不随登记迁移。回退指针仅供人工维护，网页回滚仍须有已完成程序切换留下的签名版本对和对应计划。登记操作不会生成该授权。

<a id="registered-ingress"></a>
## 已登记实例增加或替换一个 HTTPS 登录别名（候选，须先验签新版工具包）

适用范围很窄：一个不变的主域和一个当前/目标 HTTPS 别名；两个 TLS server 使用一致业务路由和维护围栏，目标别名的整份 Nginx include 闭包均被逐项审核。宿主为未启用只读程序 profile 的 Linux/amd64，采用原 Compose 的共享 API 环境 anchor。仅支持完整签名的非混装现役/目标，schema 和两项 ABI 相同。**不是通用重新登记工具。** 新安装直接按[分发合同](EXTENSION_DISTRIBUTION.md)配置，不需要迁移旧指纹。

**当前状态（2026-12-12）：** 已登记别名 A→B 的 root-only 轮换与后续签名 Compose A→B 替换正在隔离候选工作树实现和验证；生产仍运行旧 updater，尚未发布或部署此能力。不得手工改生产 state、切换站点或从此文档复制批准文件操作。仅本地测试不能证明生产适配器、Nginx reload 或上线成功。

### 已登记别名 A→B 轮换合同（候选）

这不是先改名再猜运行状态，也不更换主域。B 必须先有运维管理的 TLS/代理配置；审批时从正在生效的登记 A 保存以批准摘要命名的 `gateway-rotation-<审批SHA256>-before-host.json` 与 `gateway-rotation-<审批SHA256>-before.conf`，**不覆盖**首次接入使用的 `gateway-before-host.json`、`gateway-before.conf` 或已接受证明。`gateway-rotation-approval.json` 精确绑定原主域、B、站点路径、A 当前 site bytes、B 目标 site bytes、当前 host.json、A 接受记录摘要、当前 updater fingerprint、B 闭包 include 清单与最长 24 小时有效期。root updater 会独立验证 A 的原接受证明及其已登记配置，核对磁盘与 `nginx -T` 中完整 B vhost/include 闭包、两域实际 HTTPS 网页/API/构建标记和 updater 端点，然后才将 B 写入 `host.json`。不会编辑/重载 Nginx，也不改业务 Compose、`.env` 或 DNS。

轮换日志先保留 A 的 `GatewayAccepted`，创建 root 私有、按内容摘要命名的新接受记录并进入 `GatewayPending`；只有 Nginx/两域实测、host.json 原子替换及其精确指纹复核成功后，state 才以 CAS 将接受记录改为 B。若进程中断，恢复仅允许同一前态或 host.json 精确后态、同一 A 记录、同一 B 审批、当前指纹和探针均重新匹配；pending 记录已经在有效期内建立后，可在审批过期后继续该笔**精确恢复**。任何第三种状态均拒绝，不创建猜测配置、不覆盖历史记录或绕过签名/锁。

**网关登记与应用 Origin 白名单分两阶段。** 网关接受 B 只证明两域的 HTTPS/Nginx 与当前程序公开探针通过；它不会使当前 API 接受 B 的浏览器写请求。之后必须以独立、短期 `alias-authorization.json` 明确写入 `from_alias=A`、目标 B、现役/目标签名清单及两个新任务 ID，使用原签名应用配置切换事务，将 Compose 的 `PUBLIC_WEB_ORIGIN_ALIASES` 在 `api`、`migrate`、`import-worker` 三个角色中从 A 精确换成 B。只接受三处完全一致的 A→B，以及 `web` 和其他配置完全不变；既不扩展成多个别名，也不改主 origin、`.env` 或业务卷。通过新应用构建与 API origin allow/deny 探针后，B 才是实际登录/写入别名；后续切 C 时仍按当前已接受 B 与当前指纹重新审批，A 不会被隐式保留。

切换后须在 B 生成新的实例扩展 ZIP；扩展 origin 绑定、host-only Cookie 和配对凭据不跨域迁移，用户需在新 origin 重新登录并重新配对。原 A 实例包不能因网关轮换而自动改指向 B；维持同一扩展 ID 也不是同时安装两个独立实例槽。

操作前保留独立信任根、已验证的镜像/数据回滚集及全部历史登记材料。只使用通过本次完整资格、配置演练及签名的同版 kit；安装时不覆盖业务 vhost、证书、环境或已定制的 Compose。协调器必须停用，进度服务和原业务保持在线；CLI 取 coordinator→adapter 两把锁。拿不到锁、有未处理任务/备份错误，或证据无法重现时，停止。不要删锁、删 state、手填指纹或切回单域绕行。

| 步骤 | 运维动作与成功条件 |
|---|---|
| A 之前：归档与现役完全相同的检查缓存 | 普通“检查更新”有时会缓存现役版，即便网页没有显示新版。不要用再检查、清空 state 或重新登记来绕过拒绝。无 Candidate 时跳过；若有真正不同的候选、Prepared、正在运行或待恢复的作业，不得用本命令。仅当运维已确认并批准**这一份原始 state**，提供现役签名材料和下述旧版限期批准，停协调器后单独运行 `updater archive-current-candidate`。成功只把这一项改为 null；原始 state 字节保存在 root 私有的 `candidate-<旧摘要>.before.json`，`.done` 记录新摘要。核对两者后，保持协调器停止直至 A 完成。 |
| A 之前：迁移真实的签名候选（仅限当前双域接入阻塞） | 只在确认为真实新版 Candidate 阻塞首次网关接纳时使用；不得作为通用丢弃/清理命令。准备本机 root 私有签名材料和绑定原始 state、现役与目标清单、sidecar、Asset ID 的新批准文件，先由运维审核这些精确身份。停协调器后运行 `updater archive-approved-candidate`。命令离线执行，不调用宿主 adapter、不访问发布源；仅把 Candidate 置为 null，保留其他 state 字节；root 私有保存原 state、确定性 intent 和完成摘要。核对后仍保持协调器停止，直至 A 完成。任一哈希、签名、状态、锁、维护标记或回执不一致都拒绝，不改写成“期望状态”。 |
| A. 首次接入审计 | 首次、尚无 `GatewayAccepted` 时使用原初次接入材料：`gateway-before-host.json`、`gateway-before.conf`、`gateway-approval.json`。执行 `updater audit-configuration`，核对主域、首次别名、完整 site/include 和精确现役指纹。 |
| A. 已登记轮换审计 | 已有 `GatewayAccepted` 时，以本次 `gateway-rotation-approval.json` 原始字节摘要命名并准备两份独立 preimage 文件，另提供同目录 root-only 的审批文件。每次轮换快照不可重用或覆盖已登记历史。必须是**当前 A 状态**的精确快照，不能复用初次未登记快照。执行 `updater audit-configuration`；输出摘要后再次核对 A→B 批准内容和两域真实探针。 |
| A. 接纳网关 | 首次接入或 A→B 轮换均由 root `updater accept-configuration` 消费相应准确审批。轮换期间先保留 A 接受记录；只在 B 的 host.json、网关探针及新指纹全部复核后以 CAS 登记 B。不会改 Nginx、重载站点、切镜像或更新应用 origin 白名单。中断时协调器保持关闭，只能依同一精确审批及状态恢复。 |
| B. 准备 | 补齐原始 `configuration-target.json` 及 `.json.sig`、下述限期批准。有效根管理员会话在同源请求中用现有 `POST /api/admin/updates/ticket` 为指定 prepare ID 领取票据（不记录 Cookie；无需在操作前 10 分钟内重新登录），然后停止协调器。运行 `updater prepare-configuration`：再次核对来源、原始签名清单、镜像身份、配置和实际 Env，照常验证/预装制品，强制 full；现役继续运行。 |
| B. 确认切换 | 如上重新启用协调器，为**不同的 apply ID** 领取票据并停止协调器；运行 `updater apply-configuration`。沿用 retained-images 空间门槛，双域真实拒写后才排空/停写。备份 PostgreSQL 和四卷并独立读回，将私有配置恢复材料封存在该备份旁，只给 api/migrate/import-worker 增加同一别名，不改 .env，不运行 migration。只有新角色、实际 Env、schema、卷、写入计数和指针均符合时才提交新版本及指纹。公开两域各验网页/API 构建、匿名管理拒绝和票据隔离；无凭证的登录探针不是用户登录。最后再启动协调器并独立验收。 |

**批准格式**（字段名精确；摘要均为原始文件的 64 位小写 SHA-256，不能对 JSON 重排再算）：

- 可选的 `candidate-archive-approval.json`（同目录、root:root、0600）：`version:1, state_sha256, current_manifest_sha256, expires`；期限为未来 24 小时内的 Unix 秒。仅限尚未接纳双域的非混装实例；清单、完整候选（包括 sidecar）、原状态和双锁全部匹配才归档。原件或完成回执损坏时保留现场；中断后仅在仍是原先精确前态或后态时重试。若此前已完成、候选又被检查更新写回，则拒绝重放。不要复制私有 state 到公开日志或提交仓库。
- 真实新版 Candidate 使用**独立**文件，绝不扩宽上述同版命令：同目录 root:root、0600 的 `candidate-migration-target.json` / `.sig` 为该候选的原始发行清单及 Ed25519 签名；如该发行版有配对证明，还必须同时提供 `candidate-migration-transition-v1.json` / `.sig`，无 sidecar 时两文件都不得存在。现役仍由 `configuration-current.json` / `.json.sig` 验证。新批准文件 `candidate-migration-approval.json` 字段必须精确为 `version:1, state_sha256, current_manifest_sha256, candidate_manifest_sha256, candidate_transition_sha256, candidate_asset_id, expires`；摘要按对应原始字节算 SHA-256，缺少 sidecar 时其摘要固定为 `SHA256(empty bytes)`，Asset ID 必须与所批准的原 state 中数字完全相同。`expires` 是未来 24 小时以内的 Unix 秒。程序独立验签并逐字段对照完整 Candidate；同时要求新版、更高版本、来源兼容、同 schema/ABI、无混装、无 Prepared/活动/恢复作业、无网关记录及无 maintenance。其封存证据为 `candidate-migration-<state_sha256>.before.json`、`.intent.json`、`.done`；`.done` 是 intent 的 SHA-256。中断仅允许在同一原始字节前态或确定性后态续跑；已完成后若 Candidate 被重新检查写回，拒绝重放。证据缺失/损坏、字段变化或锁未取得时停止保留现场；不得手动清 Candidate、改审批哈希或删回执。不要把原 state/审批内容复制到公开日志或提交仓库。
- `gateway-approval.json`（首次接入）：`version:1, primary, alias, site, enrolled_site_sha256, site_sha256, host_sha256, includes`。前后 site 摘要分别对应封存未登记与审核后的 site；`includes` 精确为两个各含 `path,sha256` 的对象。不接收浏览器提供的域名、路径或摘要。
- `gateway-rotation-approval.json`（已登记轮换）：字段精确为 `version:1, primary, alias, site, enrolled_site_sha256, site_sha256, host_sha256, previous_approval_sha256, previous_fp, includes, expires`。`enrolled_site_sha256` 必须匹配 A 当前已接受 site，`site_sha256` 匹配 B 的审核目标；`host_sha256` 绑定独立保存的当前 `host.json`。`previous_approval_sha256` 与 `previous_fp` 分别绑定当前 A 的不可变接受记录和 updater 实时指纹。`includes` 是 B Nginx 闭包中除 site 和固定围栏外的精确列表，支持 0–32 个唯一项。每轮以本 approval 原始字节摘要命名自己的两个 `before-host`/`before.conf` 文件并永久保留历史。所有摘要按原字节计算；expires 是未来 24 小时内 Unix 秒。
- `alias-authorization.json`：`version:1, alias, from_alias, current_manifest_sha256, target_manifest_sha256, prepare_id, apply_id, expires`。初次接入 `from_alias` 为空；A→B 必须精确写入当前 A。两个 ID 各为新生成的 32 位小写十六进制，expires 为未来 24 小时内的 Unix 秒；原 prepared 的 30 分钟时限仍适用。适配器只接受三项 Compose 角色从 `from_alias` 精确替换至 `alias`，不接受多别名或其他配置差异。授权签名程序不等于授权配置更改，反之亦然。

**中断处理**：

- 未开始维护且原版仍完全可证：root 可用 `discard-configuration` 撤销本次准备，不删除作业记录和备份；重新准备必须使用新 ID。网页不能消费配置计划或跨此版本对回滚。
- 已围栏：保留围栏、进度、两组镜像和完整备份。`recover-configuration` 只接受已验证的完整新指针对：若 state 尚旧，仍需未过期的原批准、同一任务、新版健康收据、相同写入计数及两份新指针；若 state 已提交，只核对该精确现场及开放条件。它不补写缺的指针，不重建容器，不重设指纹。Compose 已变但角色未齐、单指针落盘、数据不符或无法证明时，转下方**隔离恢复**流程，不对现有卷就地恢复。
- 完整备份位置不变；同级 `configuration-recovery/` 存放旧 Compose、环境、网关/签名材料、指针与摘要，含私有数据。它不是公开日志，也不替代数据和镜像。新版本独立健康、升级前数据及配套镜像实际恢复通过前，不退役唯一已验证恢复点。


此功能是可选接入，不改变原[手动镜像部署流程](../deployment.md)。首次部署、老版本引入管理界面、变更更新源或更新宿主机工具仍由运维完成。发布标签不会自动更新任何实例。

**已登记实例：** `king` 的 `v0.1.7` 使用经签名核验、兼容本机 Compose 2.27 的宿主适配器。此次扩展接入由运维在完整维护中调整两个配置项并重登记；网页不提供跨 schema 的程序回退。参见[当前生产与可用恢复点](../deployment.md#v017-production)。

<a id="program-receipts"></a>
## 开发版切换前的最后核对

页面显示可执行计划和宿主受理任务时使用同一份角色核对规则。准备凭据必须在有效期内，来源、目标和所选 Web、API 角色必须符合版本对证明。已安装的回退对还要核对两边的程序身份、保留的 worker 和实际登记的角色布局。退回后再次切向原来的新版本仍使用原证明方向。单独的人工登记和旧维护记录不提供网页回滚授权。

宿主完成镜像、入口和运行状态预检后，在进入切换阶段前再核对任务、主机指纹、版本对和准备记录。预检期间授权失效时停止本次操作，保留现役程序，重新准备。切换已经开始后的故障恢复不依赖准备凭据仍在有效期内。

下载中断、摘要或长度不符时，下载器关闭文件后核对并回收本次独占创建的传输包。镜像装载结束后，无论成功还是失败，都按原文件身份处理。遇到同名替换、链接或目录时保留现场。没有文件身份的历史残留不自动清理。该流程不删除镜像层、任务记录、数据卷或恢复点。见[本地与 Linux 验证](../execution/DEEP_OPTIMIZATION_2026-12-30.md#program-receipts)。尚未在生产切换。

<a id="program-space"></a>
## 开发版程序更新的空间检查

下载前按实际文件系统核算任务目录的压缩包和 128 MiB 余量、Docker 所在盘的 512 MiB 余量。同一设备的需求相加，分盘各自检查。下载完成后可用空间已经扣除了压缩包，只增加外层 tar 展开量和缺少的层链。健康探测结束后，在写入切换标记和首次停服之前再次检查余量。只有确认任务目录有效且尚未开始变更时，才能直接以空间不足拒绝。已经开始或无法确认时仍走恢复流程，不能用新检查阻止恢复。提交回执丢失时，即使镜像指针已匹配，也须核对本任务的原始提交记录。见[切换故障验收](../execution/DEEP_OPTIMIZATION_2026-12-30.md#switch-jan)。

准备时逐块核对 OCI 文件名摘要和层的未压缩摘要。当前程序或已在本机的目标镜像须通过身份、标签、架构和完整层链核验，才能免计相同的前缀。不同父层上的相同内容分别占用空间。同名标签指向其他镜像时拒绝装载。装载后重新读取四个标签，再检查数据库版本。程序镜像的空间预算不包括生成数据备份，保留旧镜像和既有恢复点。见[临界值与合成镜像冷暖装载](../execution/DEEP_OPTIMIZATION_2026-12-30.md#program-space)。

<a id="program-interruption"></a>
## 开发版程序更新中断后的核对

控制器先独占创建任务目录。私有状态是进度和结果的依据。任务已结束时，即使写入结果失败也会尝试发布只读进度。重启时只为原任务补写缺失或过期的结果，检查任务号、开始时间、动作和版本对。异常文件、目录冲突和其他任务的结果留在原处。未能持久化的准备结果不能用于切换。无法确认终态时暂停新操作，不提供准备或退回动作。

切换之前无法记录进度就拒绝操作。已经切换、尚未提交指针时，宿主会核对原指针、角色、挂载、配置和数据库版本。恢复时只重建已替换、已停止或异常的目标角色，原程序已经正常运行时直接复核。所有目标仍须通过实际健康检查。

宿主提交前在私有任务目录记录本次版本指针的摘要和上一次退回指针的摘要。先替换当前版本，再写退回版本。提交后丢失响应时只核查一次。若当前程序、部署指纹和原退回指针与记录相符，可以补齐第二份文件。无法确认时保留现场，重复点击不会再次切换。文件替换后目录同步失败也按可能已经生效处理。该流程不改业务卷或数据库。见[中断、文件系统和数据读写验证](../execution/DEEP_OPTIMIZATION_2026-12-30.md#program-interruption)。

隔离演练在三种角色的升级和退回期间分别测量匿名健康、Reader 读取和阅读位置写入。服务切换确认与用户读写恢复分开统计。只换 Web 时 API 仍可处理请求，涉及 API 的重启会短暂中断读写。参见[读写实测和卷身份核对](../execution/DEEP_OPTIMIZATION_2026-12-30.md#program-cutover)。

## 管理员日常使用

网页更新**不执行数据库迁移，也不修改用户数据**。需要 schema、Provider ABI、job ABI 或存储合同变更的 Release 不具备网页应用切换资格；应由运维按单独的完整维护流程处理，而不是让 Web 更新静默切换路径。

在 **设置 → 管理 → 运行状态 → 版本更新** 检查当前版本、Web/API 构建、可信来源、频道和变更。只有根管理员有权限。该区默认收起；单纯打开设置、系统备份或运行状态不会请求更新器。未接入也不向普通用户显示提醒。

<a id="confirm-program-job"></a>
面板只允许确认目标明确、准备凭据有效且仅切换 Web 或 API 的程序计划。回滚单独检查上一个程序版本与回滚计划。旧宿主返回的完整维护任务仍可查看进度，页面不提供启动完整维护的按钮。

提交时若连接中断，页面会核对本次任务编号。宿主暂不可用时继续重连。两次读到的状态都缺少本次任务时，页面停止自动查询，提供 **重新获取状态**。请核对已安装版本再决定是否操作。刷新只读取状态，不重发提交，其他任务的成功记录也不会显示为本次完成。

同一标签页在切换中重新加载后，重新打开版本更新会先读取管理员状态，再核对未确认任务的摘要。任务不匹配时提示手动复核，宿主要求人工恢复时优先展示恢复提示。标签页只在 `sessionStorage` 中暂存任务号的 SHA-256，不保存票据、任务号或提交参数。确认终态、发现不匹配或失去访问权限时清除此记录。浏览器禁用该存储时，当前页面仍可跟踪，重新加载后需核对服务器状态。

先点 **下载并验证**，期间旧服务继续提供读写。网页只接受与当前版本存在**精确签名应用级转换证明**的 Release；证明缺失、schema/ABI 不同、来源改变、镜像/入口检查失败或空间不足时会拒绝，不会自动转为完整维护。准备成功后 30 分钟内可选择 **重启并升级**，过期需重新准备。下载时间是完整发行镜像包的流式传输、落盘和 SHA-256 时间；“含验证总计”还包含运行态准入、签名复核、解包检查和镜像预装，不是倒计时或服务时限。

确认重启不再访问发布源、不再 `docker load`、不编译。确认框显示签名证明允许替换的 Web/API 角色。操作要求有效根管理员会话和同源请求，但不要求会话创建时间在 10 分钟内；用户无需为了更新重新登录。根管理员权限、同源校验、显式确认、更新器票据、签名和生产安全门禁均保留。若仍收到 `FRESH_LOGIN_REQUIRED`，表示线上 API 尚未包含此修复；该请求会在送达宿主更新器前被拒绝，先部署含修复的版本，不要反复提交。状态不明时保留当前面板。面板会自动重连，也可点 **重新获取状态**，不要重复提交。

| 操作 | 确认后发生什么 | 失败或回滚 |
|---|---|---|
| 网页应用更新/回滚 | 只停止并替换签名证明列出的 Web/API 容器；worker、PostgreSQL、业务卷和数据库继续运行。更新/回滚都只移动应用版本指针。 | 更新失败时仅恢复旧应用镜像；已经写入的数据保持最新。运行中的请求可正常收尾，不会为达到时长强杀。若无法证明安全则保留现场并要求人工处理，不尝试降级数据。 |
| 数据合同或宿主配置变更 | **网页不提供此操作。** 需独立运维维护流程、明确数据备份位置和恢复方案；未配置可用备份时必须在停写/封入口前拒绝。 | 不由 Web 更新器自动迁移、恢复或删除数据。 |

应用更新仍可能短暂不可用：没有双写或两套同端口容器；替换 Web 时该入口可能暂时返回 502，替换 API 时新请求可能暂时不可用。在途请求会等待正常结束，所以慢请求也会延长切换时间。确认成功必须经每个已登记入口的 `/login` 和 `/api/health` **实际读到各自预期的构建标识**、匿名管理接口仍是 401、worker 心跳和数据库版本正常。不能凭 Nginx 返回 200、Docker 显示 running 或前端进度认定成功。

存储上，网页下载的是**完整签名发行包，不是网络差分包**；Docker 按内容摘要复用已存在层，降低重复镜像占用。成功装载后删除本次传输包，仍保留当前与一个精确应用回滚版本所需的镜像层；不会自动清理共享/悬空镜像、业务数据或备份。准备空间按完整下载包、加载所需空间和新增镜像层检查。

宿主更新器的 `/etc/chat-reader/updater/host.json` 中，`backups` 只供单独的维护流程使用。可省略或设为 `null`，指定时必须是已存在、由 root 独占的绝对真实目录。网页程序更新与应用回滚不依赖此目录或 `program-recovery` 凭证。

日常差分备份在[核心备份服务](CORE_BACKUP.md)中单独配置 `enabled` 和 `destination`。切换前要为新增块和旧恢复点预留共存空间。必须完成独立恢复验证后才能回收旧块。对只读 R2 目标，回收操作限于生成计划。

<a id="program-profile-enrollment"></a>
### 首次启用仅换程序（独立维护窗口）

1. **先完整安装支持构建标识的应用及已核验签名的工具包。** 首次引入更新器、迁移、数据合同或依赖变更不是网页快路径。不要为接入删除恢复点、改写 `state.json` 或复制个人 SSH 凭据。
2. 完成现有的 root-only 接入、网关/别名探针与应用签名基线登记。`host.json` 的 `backups` 可按部署实际选择绝对备份目录，或明确省略/设 `null` 禁用；不可要求所有人都有 `/mnt/r2` 之类的特定挂载盘。
3. 首次启用只读程序 profile 是独立维护操作：先确认没有活动/未解决任务，停止 `chat-reader-updater.service`（独立进度服务可保留），运行 `/usr/local/lib/chat-reader-updater/updater audit-hardening`；原可写容器的程序、配置、数据卷与入口核验必须通过。失败则不接入。
4. `systemctl enable --now chat-reader-program-scratch.service` 准备三个 root 私有磁盘临时目录；这些是程序临时文件，不是用户业务卷。沿用本机原项目名、`--project-directory`、`--env-file`、Compose 与镜像指针，只追加 `/usr/local/lib/chat-reader-updater/program-profile.yml`，用 `up -d --no-deps --no-build --pull never api web import-worker` 重建**同版本**程序。不要运行 migrate 或重建 PostgreSQL。
5. 由 root 建立 `0600` 的 `/etc/chat-reader/updater/program-profile.enabled`，确认同版本站点健康后执行 `updater enroll-hardening`。成功再启动协调器，复核主域和全部别名；失败时保留现场，按原镜像与配置恢复同版本并重新审计。不要混用 profile 标记与旧布局，不手写指纹。后续所有运维 Compose 操作均须保留此覆盖层及独立的 `WORKER_IMAGE`。
6. 同 schema 的应用程序快路径不要求配置备份目录、五组件恢复证明或 `program-recovery` seal；它不写入、读取或恢复业务数据。准备和确认阶段仍须逐次验证签名计划、程序布局、卷指纹、schema/ABI 与预期 revision；确认或切换前置条件不符即拒绝，不能降级数据或扩大到数据库/业务卷。schema、Provider ABI、job ABI 或数据存储合同变化不属于此快路径，应由单独的受控数据维护流程处理。现有五组件 `prove_recovery.py`/`refresh-recovery` 说明仅适用于旧完整维护流程，不能作为程序快路径的运行前置或把完整快照当成差分集。

### 什么版本有资格

发布运行从该仓库同频道的上一正式发布取得签名清单及原镜像包，检查提交祖先关系、公钥、配置 ID 和数据合同。首批只识别有限且有回归证明的程序合同变更；不是按目录或 HTTP 方法放行。未覆盖的业务修改、环境变化、schema/Provider/job ABI 差异或不同程序底座**不能通过网页更新**，需独立运维安排。受信仓库是 Fork 时全过程使用该 Fork 的真实版本和公钥。

发布物中的 `program-evidence.json` 记录资格；仅通过者附 `program-transition-v1.json` 及 Ed25519 签名，绑定原 release、两侧不可变身份、原清单字节与证据。旧更新器忽略附加文件。预演和签名工作分离；私钥不进入兼容测试容器。转换只绑定其证明的精确角色集合，不能把不同配对的结果串联推断。回滚只按最近一次已证实的精确应用角色布局恢复程序；数据库和文件继续保持最新，不随应用回退。

版本更新面板原位显示检查、下载、镜像验证、程序切换和恢复结果。阶段来自宿主机，段落长度不表示时间或完成百分比。折叠版本更新仍会跟踪当前操作。重启时保留原标签页；应用切换期间刷新页面可能暂时遇到 502/503。浏览器关闭不取消已提交的任务，服务恢复后可重新打开运行状态查询。更新完成后可手动刷新页面载入新构建。

`/__updates/` 不再展示 HTML。独立进程仅通过 `/__updates/status` 提供只读 JSON，维护期间不依赖 Next 或 API。同源根管理员在提交前取得单任务 Secure/HttpOnly/SameSite=Strict Cookie。无票据、票据失效、对应任务尚未受理或请求携带查询参数时返回 404。另一个管理员领取票据会替换原票据。面板对照任务摘要 `job_hash`，终态再读取管理员接口核实当前版本。无法核对时不把其他任务的成功显示为本次成功。需要人工恢复时允许直接显示受票据保护的警示。不要复制 Cookie、URL 参数或日志给其他人。

宿主机更新器和应用镜像分开交付。应先验签并更新对应工具包及只读状态服务。新探针以 `Chat-Reader-Updater/1.0` 标识自身，逐个检查已登记的主域名和别名，禁止代理、跳转，保留 TLS、响应码和构建标识检查。遇到 `public_probe_failed` 时核对所有入口的访问规则；遇到 `insufficient_space` 时按完整发行包传输、镜像加载和新增镜像层的实际预算处理。不要跳过别名或减少预留空间。网页操作不会自动删除备份或镜像。

<a id="king-enrollment"></a>
## `king` 历史接入记录（2026-11-22）

**2026-11-22 01:48:57（北京时间）已升级至 `v0.1.5`。** 当时的根管理员后台通过专用 socket 发起升级。实际 API 桥复查稳定源没有更高版本，上一版为 `v0.1.4`。此次发布没有仅换程序的版本配对，本机也未开启只读程序 profile。见[当时的生产计时及资格](../deployment.md#v015-production)。

该次复核时，仓库尚未配置供无签名权限演练读取的仓库级 `UPDATE_PUBLIC_KEY`，只完成应用和签名宿主工具的部署。未来签发「仅换程序」配对需固定同一发行公钥，宿主机需在独立维护窗口完成只读硬化。当前的程序切换条件见[首次启用仅换程序](#program-profile-enrollment)。

**历史，2026-11-20 22:41：** `v0.1.2` 已签名发布，但两次重启准入在停服前拒绝，当时仍为 `v0.1.1`，未产生新备份、迁移或切换。准备下载 6.346 秒、含准入／验镜像 255.561 秒。只清理已授权的 DNF 缓存约 217 MiB；停写前容量预检通过不是忽略后续完整性检查的理由。详见[失败和发布证据](../evidence/search-reading-2026-11-20/v0.1.2-publication-and-host-admission.json)。

源码修复把本机 Docker **固定容器完整性扫描** `GET /containers/<64hex>/changes` 的读取期限单独设为 120 秒：非原生 overlay diff 会遍历文件系统，冷态不能套用快速元数据的 15 秒期限。其他 Docker 读取仍为 15 秒；16 MiB 响应上限、HTTP 状态、核心目录变动拒绝和超时失败关闭均保留。它不是 15 秒重启承诺。已接入的旧执行器不会随应用镜像升级：只能由运维核验修复版签名工具包，在无进行中任务时更新；不得修改 journal 或跳过扫描。

2026-11-20 **03:17:15 北京时间**复核：协调器及独立进度服务均为 `active` / `enabled`。实际 API 桥用自己的非 root 身份，经专用 socket 检查了公开源 `foolkking/chat-reader` 的 `stable` 频道；返回的签名清单与现役 **`v0.1.1`** 一致，没有更高版本。根管理员可在上方入口点击 **检查更新**。此次没有使用管理员会话，也没有在生产演练升级；首次登记不凭旧镜像或数据备份虚构网页回滚选项。

| 运维对象 | 此实例的边界 |
| --- | --- |
| 配置 | `/srv/chat-reader-online` 是仅 root 可写的生效部署目录。环境文件与原已核验配置字节相同；Compose 保留原部署的 worker 限制和 `pull_policy: never`，程序角色不含构建并要求明确镜像。原 `/opt/chat-reader` 未改权限，不是更新器配置来源。不要在两个目录间手动同步秘密或从旧工作树执行特权命令。 |
| 一次性变动 | 仅重建同镜像 API，以只读方式挂入控制 socket 目录并加入专属组；worker、Web、PostgreSQL 和另七个容器未重启。只在本站 TLS server 增加一个签名进度/维护片段。没有迁移或重置管理员，三个应用容器均无 Docker socket。 |
| 备份 | `/var/lib/chat-reader-online-backups` 只留升级到 `v0.1.5` 前的 `chat-reader-20261121T174318Z`，配套 `v0.1.4` 镜像仍在。独立恢复和内容一致性验证后才清理 `chat-reader-20261120T181619Z`；删除后通过另一 SSH 连接核验。不能删除唯一保留点腾空间。 |
| 升级／回滚的空间 | `v0.1.5` 的正式包准备前需 **7,458,243 KiB**，可用 **7,619,436 KiB**；切换前另算已留镜像预算。此数字只说明这次完整更新。下次必须按当时的卷、数据库、实际包及路径重新准入，不足不封站。 |

运维连接 `king` 后，可用以下**只读**命令定位同一组四个容器。后置的已登记镜像指针和 socket override 都不能省略。手动更换镜像或变更配置是独立维护操作；若与登记不再匹配，停止并重新审计，不要编辑更新器状态来解除保护。

```sh
sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LANG=C DOCKER_HOST=unix:///var/run/docker.sock \
  docker compose --project-directory /srv/chat-reader-online -p chat-reader \
    --env-file /srv/chat-reader-online/.env.production --env-file /etc/chat-reader/release-state/current-images.env \
    -f /srv/chat-reader-online/docker-compose.production.yml -f /usr/local/lib/chat-reader-updater/api-socket.yml \
    ps -q api web import-worker postgres
```

[接入回执](../evidence/online-update-2026-11-18/king-enrollment-2026-11-20.json)保留首次 Nginx 检查拒绝、操作端等待超时后的成功回执及清理前的磁盘拒绝；[后续恢复与清理回执](../evidence/online-update-2026-11-18/king-backup-retention-2026-11-20.json)记录单份保留、空间与健康复核。两次操作都不是生产下载或重启测速。

## 接入前提和信任根

- Linux/amd64、systemd、Python 3.6+、能运行仓库备份脚本的 GNU 工具、Docker Engine 25+ 与支持 `healthcheck.start_interval` 的 Compose v2。采用仓库生产 Compose、同源 TLS Nginx、PostgreSQL、本机四个命名业务卷。只支持声明的 `local-assets-v1` 和 `reader-jobs-v1`。外置数据库、S3、绕过网关的入口、共享可写卷、源码 bind mount、未证明来源的旧镜像，不接入。
- 已有管理员、`.env`、Compose、代理配置、固定卷名和生产指针保留。API/Web 宿主端口必须只监听回环，PostgreSQL 不对外。审计也要包括 Docker 以外的写入者（宿主机定时脚本、其他网关）；不能独占写入则不启用此流程。
- 应用和 worker 不拥有 Docker socket、签名私钥、GitHub 凭据、宿主机备份或发布目录。只有 API 得到控制 socket 的只读目录挂载和专属补充组；命令对端还检查 API 数字 UID。Nginx 只加入独立进度组，不得加入控制组。
- 接入前从**仓库以外的可信渠道**取得该发行方 Ed25519 公钥（PEM），独立核对指纹、仓库全名、不可变数字 repository ID。不要从待验证镜像或同一下载页自举信任。没有来源证明的实例默认按定制版对待。私有源可把仓库 Contents read 的最小凭据仅写到宿主机 `/etc/chat-reader/updater/release-read-token`（root:root 0600）；公开源无需凭据。此凭据不用于个人 Git 操作，不复制个人 SSH 私钥。

### 首次安装（运维，维护窗口）

1. 离线取得同一 Release 的 `chat-reader-updater-linux-amd64.tar.gz`、`updater-kit.sha256` 和 `.sig`，在空的工作目录验证**签名及精确文件名**后解包。此处 `issuer.pem` 是独立取得的公钥。不要执行下载页上的脚本。

   ```sh
   set -eu
   umask 077
   base64 -d updater-kit.sha256.sig > kit.sig.bin
   openssl pkeyutl -verify -pubin -inkey issuer.pem -rawin -in updater-kit.sha256 -sigfile kit.sig.bin
   test "$(wc -l < updater-kit.sha256)" -eq 1
   grep -Ex '[0-9a-f]{64}  chat-reader-updater-linux-amd64\.tar\.gz' updater-kit.sha256 >/dev/null
   sha256sum -c updater-kit.sha256
   tar -xzf chat-reader-updater-linux-amd64.tar.gz
   sh deploy/updater/install.sh deploy/updater/updater-linux-amd64 nginx
   ```

   Nginx 用户按机器选择 `nginx` 或 `www-data`。安装器只安装文件和 systemd 单元，不下载、不注册、不启动升级。

2. root 配置 `/etc/chat-reader/updater/source.json` 和 `host.json`（目录 0700，文件 0600，以下为结构示例，不含真实配置）。`public_key` 是该 Ed25519 公钥 32 字节原始值的标准 Base64；`command_uid` 是**可信 API 镜像内实际的非 root UID**，不要猜；两个 GID 分别取安装器创建的 `cr-update-control`、`cr-update-status`。默认选择 `stable`；明确同意 RC 才用 `preview`。

   ```json
   {"repository":"OWNER/REPO","repository_id":123,"channel":"stable","public_key":"<RAW_PUBLIC_KEY_BASE64>","command_uid":10001,"command_gid":28001,"status_gid":28002}
   ```
   ```json
   {"project":"chat-reader","project_dir":"/srv/chat-reader","compose":"/srv/chat-reader/docker-compose.production.yml","env_file":"/srv/chat-reader/.env.production","origin":"https://reader.example.org","release_state":"/etc/chat-reader/release-state","backups":null,"protected_files":["/etc/nginx/conf.d/chat-reader.conf","/usr/local/lib/chat-reader-updater/nginx.conf"]}
   ```

   除可选的 `backups` 外，路径必须是已存在的绝对真实路径，不用 symlink。`backups` 省略或为 `null` 即禁用；启用时必须给出已存在、由 root 独占的绝对目录。`project` 必须是现有 Compose 项目名；`protected_files` 列全生效的入口/依赖片段。操作系统证书库必须信任真实站点证书。本地 API 探针以外的验收不使用 `-k`。私有 Release 的临时 CDN URL 不进入日志。

3. 使用现有部署的**精确镜像指针**和项目名，一次性把 `/usr/local/lib/chat-reader-updater/api-socket.yml` 作为生产 Compose 的最后一个 `-f` 加入；保持同一 `.env`、原 Compose、卷、数据和镜像，不使用默认 `latest`，不重建数据库。在对应 TLS `server` 内 `include /usr/local/lib/chat-reader-updater/nginx.conf;`，核对所有写入口经过它；`nginx -t` 成功后让新 worker 获得进度组再接流量。API 必须是包含新路由和界面的版本；老版先走原有合格镜像手动部署一次。以后手动 Compose 操作也应使用相同 override。不要只把 socket 暴露给 API 却绕过访问围栏。
4. 将已经验证的**当前安装版本** `update-v1.json` 及其签名放到 `installed-update-v1.json` 和 `installed-update-v1.json.sig`（在上述 `/etc` 目录）；不要用候选版本代替当前版本。旧实例有独立可信证据时才可构造 `baseline.json`：`version:"legacy"`，不可变 `revision`、`repository`、`repository_id`、`schema`、`provider_abi`、`job_abi`，以及 API/Web 各自的 `config`、`engine_ids` 和 `rootfs`。这些必须来自**原发布制品及独立检查**，不能从可疑的运行容器抄回后自认官方。
5. 执行 `/usr/local/lib/chat-reader-updater/updater enroll`，然后 `systemctl enable --now chat-reader-update-status.service chat-reader-updater.service`。接入会拒绝覆盖已有登记。无票据访问 `/__updates/status` 应为 404；未登录访问 `/api/admin/updates` 应为 401；普通用户不能读取；确认 Web/worker 没有控制挂载且三个服务都没有 Docker socket。上线前在非生产副本验证停写和恢复。签名根、配置、部署挂载变更要按新实例审计并重新接入；不要编辑宿主机 journal 绕过拒绝。

## Fork 发布（官方也遵循同一规则）

Fork 自己同步上游、合并、测试、签名、发版。应用不自动合并源码，不能下载 URL、切换发行方或上传更新包。一个签名清单同时声明源码 SHA、Actions run/attempt、制品 ID/digest、镜像 config/RootFS、GHCR digest、归档大小与 SHA-256、变更、来源和最低更新器协议。

1. 对稳定 `vX.Y.Z` 和预览 `vX.Y.Z-rc.N` 标签启用仓库 ruleset，限制创建/修改和 workflow 变更；启用受审核的 `signed-releases` 环境，只允许受保护发行标签。使用 Fork **自己的** numeric repository ID，将仓库变量 `UPDATE_DISTRIBUTION` 设为 `OWNER/REPO:ID`。
2. 在受保护的 `signed-releases` 环境配置 `UPDATE_SIGNING_KEY`（Base64 编码的 Ed25519 PKCS#8 PEM 私钥），并钉住 `UPDATE_PUBLIC_KEY`（原始公钥 Base64）。要签发快路径，还要把同一个**公钥**设为仓库 Actions 变量 `UPDATE_PUBLIC_KEY`，让无签名权限的兼容测试能验证旧发布。不要把私钥设为仓库变量。签名器独立核对密钥配对；普通 CI 和演练均无签名/发行写权限。
3. 在开发者自己的经授权测试命名空间验证发行流程：完整原 CI → 此精确提交的独立制品检查 → 隔离更新演练 → 推送同一制品内的镜像到 GHCR → 按 digest 回读并比对 → 以 draft 上传并核对所有文件 → 公布 Release。发布确认同时检查发起运行、尝试和关联资格运行；不选“最近成功”。仅首次完整资格运行的 attempt 1 可用于发布，重试须重新发起完整资格验证。历史 image-only 修复白名单不适用于 Fork。实例首版只从签名 Release 包升级，不另走可变镜像标签。
4. 修改 schema/Provider/job 合同时先验证迁移、备份和上一版的读写语义，再显式维护 `deploy/updater/compatibility.json`。v1 只接受已知 ABI，只允许相同 schema/ABI 的程序回退。旧读取语义不明时宁可拒绝。更换公钥/发行方是单独维护操作，不由待升级版本自行授权。

## 失败、恢复与磁盘

| 现象 | 处理 |
|---|---|
| 无可用宿主机、验签失败、磁盘不足、定制状态不符 | 原版继续运行。查主机时间、信任、实际磁盘和凭据；不以删除备份或改写登记作为重试手段。 |
| `refused` / `restored` | 前者未切换；后者只有重核旧程序/数据成功才会报告。读取具体原因，排除后从“检查更新”开始。 |
| `recovery_required`、指针/卷不一致或检测到异常写入 | 保持围栏。保存 `/var/lib/chat-reader-updater/state.json`、`jobs/<job>/`、原新镜像指针、备份和安全日志；不要重复启动迁移、清维护标记、降库或覆盖卷。 |
| 宿主机在迁移/确认中重启 | systemd 启动后先核对真实程序、挂载、schema、持久指针和维护记号；不能证明安全则隔离，不盲目重放。 |
| 需要验证或实际恢复 | 用复制出的备份在**新的隔离 PostgreSQL 和四个新业务卷**中先运行原 `verify_backup.sh`、恢复并核对 schema、关键行、四类文件、worker 和 HTTPS。先备存事发数据。人工选择数据权威版本后再制定切流步骤，不向生产卷就地解包。 |

只有独立 root 完整维护流程使用 `<backups>/update-<job>/chat-reader-<UTC>`，其中含 `postgres.dump`、四类归档、TOC、清单和校验和。归档落盘时算 SHA，发布备份目录前独立读回并检查文件摘要、gzip 完整性、tar 结构，PG 另验 TOC。旧备份格式和手动路径保留；该流程不自动删除旧恢复点，需按[单份部署回滚规则](../deployment.md#king-one-rollback)人工核验轮换。**网页应用更新与回滚不生成、不读取、不恢复数据备份。** 镜像准备目录位于宿主机状态路径，不在应用卷中；网页更新只预算完整下载包、镜像装载临时包、新层及余量。`king` 的历史容量不能证明下一次准入，本功能不在 `king` 演练。

性能目标：制品传输并落盘 30 秒、确认重启到健康恢复 15 秒；分别记录网络传输、准备总时间、用户视角恢复和实际维护间隔。大数据备份、繁忙 worker、慢链路/磁盘、慢启动或 schema 变化都可能超过目标；绝不按计时器提前报成功。当前实测、截图、失败与尚未验证的边界见[隔离验收记录](../evidence/online-update-2026-11-18/verification.md)。
