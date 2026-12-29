# Adaptive Import Contract

<a id="standalone-transcript"></a>
## 独立 TXT 和 HTML 文件

网页上传和替换支持 UTF-8 的 `.txt`、`.html` 和 `.htm`。TXT 使用现有 Markdown 角色识别和映射流程。普通正文没有可识别的角色边界时，按一条助手消息预览。只有原生 Markdown 文件会自动参与 JSON 配对。TXT 或 HTML 默认各自独立，用户可手动把一个正文文件和一个 JSON 设为同一组。

HTML 按块提取静态正文、角色标题、链接和代码块。脚本、样式及显式隐藏的内容不参与提取。转换不会联网或运行网页脚本。相对路径保留，外部图片变为链接，单独上传 HTML 不会补齐本地附件。需要随正文保存附件时使用带资源的 ZIP。临时 Markdown 在本次读取结束或中断时释放，来源文件名和摘要仍指向原件。

只有脚本、无法完整提取或包含不支持的内嵌图片时，`HTML_TRANSCRIPT_INVALID` 提示换文件。混选的其他分组可以继续设置，提交前须修复或排除坏分组。暂时缺少处理资源沿用原有等待流程。

网页分片按服务端偏移追加写入。重试时只截去尚未确认的尾部，拒绝跳过缺失数据。每片仍检查长度和摘要并落盘，收齐后再顺序读回核对分片顺序、组合摘要和原件摘要。

<a id="attachment-recovery"></a>
## 附件校验和提交回执

网页和插件使用相同的 `reader-chat-v1` 来源索引。哈希不符会直接结束分析，网页可按 `READER_PACKAGE_INVALID` 的 `asset_digest` 原因和从 1 开始的附件序号定位问题。更换 ZIP 后重新分析并确认。修改列映射不能修复来源校验失败。

| 提交失败原因 | 处理方式 |
| --- | --- |
| `IMPORT_ATTACHMENT_BLOCKED` | 安全检查拒绝或匹配隔离对象。检查附件后替换来源。 |
| `IMPORT_ATTACHMENT_UNAVAILABLE` | 匹配对象不可用。检查存储或更换来源。 |
| `IMPORT_SCANNER_UNAVAILABLE` | 扫描未完成。服务恢复后可重试保留的原任务。 |

内联和后台提交在写入回滚后按任务、尝试次数和开始时间核对执行权。只有仍处于处理中的同一次执行可以写失败回执。后续请求已经接管时返回当前进度，已经提交时读回原结果。无法核实结果时，先查询原任务。对外只投影已登记的错误信息。

资源不足时后台任务按 15、30、60 秒退避，随后每分钟再检查，等待没有固定时限。活动任务保留来源。停止并保留或失败后，原件的 24 小时期限仍从首次上传起算。

<a id="small-server-routing"></a>
### 小内存服务的启动与实测

API 启动时检测宿主与可见 cgroup 的有效容量。容量不超过 1 GiB 时先注册健康检查和各组路由的位置，首次有权访问相关路径时再加载对应模块。相同前缀的路由按原顺序匹配。认证、处理配额、请求体校验和错误处理仍使用同一个应用。首次访问会承担冷加载时间，已加载模块在进程内复用。容量未知或高于 1 GiB 时直接注册全部路由。生成 OpenAPI 或在应用上反查路由名称会加载全部路由。

有效容量不超过 512 MiB 时，每个进程的 SQLAlchemy 引擎把编译语句缓存目标设为 96，超过库的回收阈值时淘汰旧语句。有效容量不超过 256 MiB 时，PostgreSQL 池最多保留 3 个空闲连接，优先复用最近的连接，可临时再借 12 个。峰值仍为 15 个。请求槽按池大小调整。其他容量及探针不可读时沿用各项原有默认值。

管理与对话接口会按子路径加载，保留动态路径与固定路径重叠时的匹配顺序。实验性 Linux 入口 `python -m app.workers.compact_server` 在 `apps/api` 目录运行，监听 `127.0.0.1:8000`。仅在同机网关、独立资源组内用它代替独立 API 和监督器。二者共用模型与连接池，仍须启动 Web、网关及 PostgreSQL。默认部署与容量工作流保持原有入口。该入口仍需[热态验证](../testing.md#compact-diagnostic-20261227)。

这个实验入口在有效容量不超过 256 MiB 时，将密码计算与监督器的执行周期互斥。密码准入只对自身 cgroup v2 额外估算可回收的干净文件页，排除共享内存、不可回收页、脏页和待写回页，保留至少 12 MiB 或映射量的四分之一，取较大值。宿主和上级资源组继续独立约束。常规入口、解析工作区和账户配额均不使用此估算。

有效容量已知且不超过 512 MiB 时可试用 `python -m app.workers.compact_server --web-entry /front/apps/web/server.js`。路径指向同机可信的 Next standalone 构建，需包含静态资源、public 和 Node。网关应将 `/api/` 直达 `127.0.0.1:8000`，其他请求交给 `127.0.0.1:3000`。此时不要另起 Web。监听套接字一直开放，子进程继承该描述符，仍由原 Next 应用处理 HTTP、方法限制和登录重定向。Web 只接收明确列出的运行参数，数据库和登录密钥留在后端。

没有连接 750 毫秒后释放渲染进程。有效容量不超过 256 MiB 时，验密申请或监督器等候 5 秒会请求停止接收新连接，已经接收的响应继续发送。新连接留在内核队列。长任务和长响应可能延迟页面打开。超过 256 MiB 且不超过 512 MiB 时，网页监听、验密和监督器独立调度，防止归档恢复长期占着验密锁。此时三者可以同时占用内存，仍执行常规的验密和导入准入检查。

短时间内连续切换可能反复冷启动。此模式依赖 standalone 的监听方式，每次升级需在 Linux 复验交接、页面回访和身份保护。仅用于[独立实验](../testing.md#compact-web-20261227)，默认生产部署不启用。

低内存 Linux 实例在流式预览完成后可释放空闲堆页。独占执行器提交 v2 草稿前，如果余量接近准入线，可尝试回收一次。两种路径都以重新读取的实际可用量为准，回收请求本身不抵扣准入要求。

仅在上述合并入口且有效容量不超过 256 MiB 时，监督器会在启动独立执行器前释放空闲堆页和编译语句缓存，并停用第二执行槽。连接归还时若流式可用量低于 96 MiB，已有空闲连接的池会关闭刚归还的多余连接。活动事务、租约和连接数上限保持不变。

此时受监督的独占执行器和持有同一互斥锁的普通文件预览可使用磁盘分段路径。进入时须测得 24 MiB 可用量。执行器可用自身匿名页增长解释最多 8 MiB 的下降，每次检查须保留至少 16 MiB。预览不能把 API 进程的增长算在自己名下。未知余量、首次匿名页探针缺失均拒绝准入。旧版整段草稿、非流式解析、独立部署和并行执行继续使用原有检查。

独占分段提交已经通过准入后，Linux cgroup v2 还会跟踪本次实际发布并关闭的本地对象。每批写库后，可用量估计最多计入同一叶组 `slab_reclaimable` 相对准入时增量的三分之一、每个新对象 1 KiB、总计 12 MiB 三者的最小值。16 MiB 保留量中至少 4 MiB 必须来自其他可用空间。计数缺失、相互矛盾或换组时不计入。上级组限额、主机余量仍独立约束提交。已有对象复用、缺件、未完成的批次、密码计算和预览均不产生此额度。该值估算可回收的文件系统元数据，无法保证特定文件系统一定回收相同比例。

在独立容量实验中，分析或提交连续出现三个不同的内存重试期限，期间处理量与进度均未超过原有最高值时，本组记为 `resource_blocked / memory_retry_loop`，保留记录并继续测试下一版本。重复轮询同一期限只算一次。任一版本未完成时不能给出同机成功对照。实际服务的任务重试策略不受此实验规则影响。

<a id="commit-progress"></a>
### 大包提交与进度读回

受监督的 v2 提交先核对全部草稿记录，再核对来源文件。首次写入前检查 ZIP 的来源哈希、目录与缺件声明。同一次提交复用该检查结果，分卷仍逐件验哈希。重试、重新入队和独立读取均重新验证。写入附件时仍逐项核对内容。

`processed_messages` 始终表示已处理的消息数。核对草稿、校验原件、保存附件时，导入状态可另带 `progress_units`，其中 `stage` 对应 `checking_draft`、`checking_sources`、`saving_attachments`，`done` 和 `total` 分别以消息数、字节数、当前对话的附件数计量。搜索索引使用 `search` 和已写入的文档数，没有预估总数。任务中心沿用 `result.indexed_documents`。只返回当前尝试、当前阶段的有效计数。刷新进度不提交导入。

监督器轮询主执行槽时不占用控制行的写锁。判断可能停滞时，按执行令牌加锁并重新读取进度。可见进度按批次采样，停止检查、提交时的租约和取消校验保持独立。`committing` 仍是处理中，只有提交成功的回执才表示已导入。

### 串行提交期间的磁盘写回

独占流式导入在发布首批附件或写入首批消息后，若提交中途遇到内存压力，先执行短时复查。若仍保有当前路径要求的最低余量，且当前 cgroup v2 的脏页和写回页能解释缺口，可在同一事务中再等。所有中间批次共用最多 32 次、每次 1 秒的复查机会，后续批次不会重置。最终检查点保留独立的 32 次复查。每次延长等待后都复查任务控制、取消和真实可用量。脏页不计入可用量。常规独占路径仍要求 128 MiB 准入和 64 MiB 工作区。探针不可用、压力持续或低于硬底线时退回资源等待。分析、首批写入前和共享槽不增加中间等待。

流式附件暂存按 1 MiB 窗口读取。每个完整窗口和最后未满的窗口各刷盘一次，空文件也刷盘一次。同步失败会终止暂存并清理本次临时文件。长度、哈希、扫描和授权检查不变。

容量实验分别记录各服务的匿名 RSS 和可读取的 PSS，缺失样本不计为零。通过隔离数据库套接字读取连接、事务、锁等待、WAL 写入位置和 worker 心跳时间差，排除采样连接。导入诊断从本次容器日志提取固定阶段、检查点和内存计数，准入与执行中各保留最后 256 条及总次数。此前版本的实测范围见[容量复测](../testing.md#source-lookup-20261227)。

### 账户容量预览

[按账户存储](ADMINISTRATIVE_QUOTAS.md#account-storage)启用时，完整导入在生成草稿的同一次遍历中估算正文、版本、描述和可识别的附件。READY 会话可带 `storage_preview.estimated_bytes` 和 `partial`。Context 按声明的对象摘要及字节长度比对本账户已有对象。未知摘要的普通归档仅按来源成员估算，批注、续写及实际去重差额在提交时结算。估算不会拒绝导入。选择性追加不使用整个来源的估算。

通用结构格式（识谱）不得覆盖用户已有的精确/兼容、歧义或漂移判断；净稿只修改工厂显示名。[五种结构和六个检测器](../evidence/reader-import-reading-2026-12-02/README.md)。

<a id="web-import-parts"></a>
## 普通 Web 分片与资源边界

普通 Web 新建和固定目标追加按**这一批文件的总字节数**选择传输。合计不超过 4 MiB 仍发原 multipart；超过则逐文件切成不超过 4 MiB 的分片。这个值是协议粒度，不是账户配额。小文件原接口、来源替换、旧 `.cr` 恢复、插件自己的传输协议不因此改变。

直接上传完整来源时，支持 `O_TMPFILE` 和 `linkat` 的 Linux 导入卷可把超过内存暂存阈值的文件直接写入匿名文件。接收时逐块计算 SHA-256，发布前刷盘并核对长度、目录和单文件额度。发布复用同一文件，不覆盖已有名称。卷或运行环境不支持时仍可按块复制，复制前另查可用空间。连接中断、超额和写入失败均关闭本次持有的文件。Web 分片继续走独立的偏移校验。

- `PUT /api/adaptive-import/requests/{request_id}/chunks` 发送有序文件名、字节数、逐片 SHA-256 串联后的摘要及目标。控制清单受 `content_request_mb` 约束；不把正文当作清单计费。相同所有者、请求键、清单重试返回已确认偏移或已接收会话，清单冲突不复用。
- 服务器从文件清单计算累计字节偏移和最大单文件大小。每片按偏移定位当前文件，继续按整批数据核对最新额度。完成最后一片后，按服务器文件序号一次核对并保存来源顺序。旧接收记录缺索引时从原清单重算。降额后仍可核对已受理的原请求，未接收完的文件遵守新额度。账户权限和目标状态始终有效。
- `POST` 同路径，携带 `offset`、`X-Chunk-SHA256` 和单个 `chunk`。落盘前按当前账户重查权限、配额、目标和磁盘；按顺序校验，每个文件结束后分段复核全文件及分片摘要。未完成的接收记录不发布分析任务，最后一片与任务回执在同一事务确认；未确认尾部可重写。超过 24 小时未更新、未发布的接收记录由维护任务分批清理。此处不承诺关闭浏览器后自动找回本机文件。
- 反向代理模板将该路径直连 API，不缓冲完整请求。没有业务错误码的 HTTP 413 提示检查网关，不推断为单文件或整批超额。检查[账户与归档额度](ADMINISTRATIVE_QUOTAS.md#import-limits)时，区分单文件、整批、ZIP 成员、单附件、展开总量与格式校验。

**规模验证**：在独立任务目录设置 `TEMP`、`TMP` 和测试存储后，从 `apps/api` 串行运行 `python -m pytest -q -s tests/verify_import_scale.py --basetemp="$env:TEMP/scale/pytest"`（使用全新子目录、预留至少 1.5 GiB 磁盘）。标准合成检查覆盖 447.1 MiB ZIP（512 附件、1,200 轮、112 片及偏移恢复）、5,000 轮 Exporter JSON、2,100 附件/轮的设备包。

需要显式复测 4 GiB 和 15,000 轮时，再设置 `READER_SCALE_ZIP64=1`，至少预留 16 GiB 并单独串行运行同一测试。该路径实际上传 ZIP64 内含 `4 GiB + 17 bytes` 附件、15,000 个附件对象和 15,000 轮（30,000 条消息），验证分片、服务端分析/提交、对象哈希与引用。2026-12-15 的合成实测完成：4,296,300,637-byte ZIP，30,000 条消息、15,000 轮及15,000个对象哈希一致，1 passed / 418.57 秒。它是显式容量测试，不纳入普通 CI，也不代表生产机器一定有相同磁盘/内存余量。

另对同一规模的合成数据库执行了独立 Context 导出与 ZIP 目录恢复检查：导出 **4,308,134,792 bytes**，15,003 个 ZIP 条目、3,077,516-byte manifest、15,000 个唯一附件哈希、30,000 条消息；磁盘目录索引写入后重新读取并接受，1 passed / 192.82 秒。该本地合成检查将导出对象/条目/消息可选额度设为 0；不表示默认额度被修改，也不等同于当前 CI 的独立导出回归。

上述测试只证明记录的合成输入在当次策略及本机存储上通过；会话、提交、消息、附件引用和摘要均核验。测试明确取消相关可选业务额度，不代表默认政策、生产网关或真实用户文件的验收。

上传以有界块写入导入目录，不先把一批文件整体读进
Python 内存。单文件标准 JSON/Exporter JSON 使用 JSON 字节索引和磁盘消息 spool；
Context CanJSON v2 使用包校验、磁盘索引及消息级 draft；独立 Markdown 使用
消息解析/spool。相互独立的同类 JSON 或 Markdown 文件按组顺序处理，而非同时展开。
附件正文以顺序流读取/校验/复制，内存只保留当前处理所需内容及附件元数据，不累计
整批正文。规范化 draft 的索引、长正文 sidecar 与消息记录存盘，确认前做完整性
验证，canonical 写入继续采用原有事务。`.cr` 兼容预览也先落盘再验 ZIP；已有对话
追加改为原生分页读取所选消息与附件索引，不生成完整 Context 导出，也不复制附件
正文。管理员配额默认值、附件扫描、重复识别和 `.cr` 恢复语义未变。

**配对与兼容边界：** 普通 JSON+Markdown 在两边均生成消息 spool 时按消息对齐；
Exporter 的身份、时间和歧义校验使用磁盘暂存，旧同步 `/api/imports/preview` 的
Exporter 组合也传入磁盘路径。关闭 `IMPORT_BOUNDED_ZIP_ENABLED` 时，来源替换
仍按 64 KiB 写入受控磁盘，再执行原同步分析/提交。泛用自定义格式、旧 v1 草稿、
不符合流式条件的混合批次不能一概按流式预算准入。
服务器仍会在每个消息/记录、解包、总上传量等现有管理员额度和格式合同处拒绝不合规
输入；这里消除的是“按总文件大小预留同量常驻 RAM”的错误模型，不是取消所有安全
边界。可轮换处理仍须检查当前可用内存并在每个处理单元间让出/重检资源；资源确实
不足时可排队等待/稍后重试，而不是继续把整批数据塞入内存。不可静默改变配对语义、
额度默认值或失败恢复。专项本地测试、精确 CI、发布和部署状态以 `PROJECT_STATE.md`
为准。

**从已有 Reader 对话选择性追加（2026-12-14，本地未发布）：** 替换原有
`POST /api/conversations/{target}/append-imports/from-conversation` 的来源构建，
沿用该入口、同一 `ImportRecord`、分页选择、复核、确认和幂等回执；旧客户端
附带的 export artifact 字段仅为 rollout 兼容接收，不再读取。服务端不再生成
Context 导出、排队 export job、创建 artifact、暂存完整草稿或复制附件正文；
它只按页读取当前消息摘要与附件索引。复核和 worker 提交均绑定源对话版本、
选中消息版本/摘要、附件链接及对象状态；worker 按页锁定并重新核验后，安全的
同账户附件直接引用原 `AssetObject`，失效附件继续显式标为缺失。目标消息、
附件索引、重复收据、统计、离线 revision、hash 与搜索/目录索引在原子事务内
提交；不合并源私密 notebook。文件上传及插件节选导入路径不变。详见
[原生追加合同与实施边界](#native-conversation-append)。

<a id="native-conversation-append"></a>
## 原生追加与项目归属

普通 JSON、CanJSON Gzip 和自适应导入在排队前检查项目归属与归档状态，将目标写入同一个导入记录。重试省略 `project_id` 时保留已确认的选择，明确传 `null` 表示未归类。排队和执行中的重复请求不能改写目标，写入时再检查项目是否可用。

追加工作区在当前标签页按账户和导入请求保存消息范围、页码和来源标识。重开时核对版本、固定目标、分卷、数量与当前选择能力，已提交的选择以服务端为准。无法核对的本地记录清空勾选并提示重选。切换来源或成功后清理旧选区。草稿不含消息内容、确认回执或授权选择，涉及分享、缺件和变更时需重新确认。

The existing-conversation entry point stages a zero-byte, zero-file source book.
`GET /api/append-imports/{id}/choices` pages current canonical rows and short
previews; it never exports or stages the full source conversation. Review and
worker commit revalidate the source conversation revision, the selected current
message/version signatures, attachment-link descriptors and the selected
destination tail. Source/target tail locks and conversation locks use a stable
order. Attachment and asset rows are checked under locks before reuse, so the
append does not copy file bodies or revive a deleted/quarantined object.

Only selected current messages are inserted. Existing `AppendItem` duplicate
recognition and worker failure recovery remain in use. Search/heading rebuilding
uses an import-scoped database subquery instead of retaining every new message
ID in Python memory. Conversation counts, turn count, last-updated fields,
content hash, offline revision and search/TOC state are committed with messages.
This is not a continuous sync, does not merge private notebooks, and does not
change file-upload or plugin-excerpt import flows. No migration or new endpoint.
Verification and release status are recorded in `PROJECT_STATE.md`; this is not
evidence of CI, publication or deployment.


**Web 固定目标追加（0066）。** `POST /api/conversations/{cid}/append-imports` 先核对登录会话、目标和管理策略，再接收 multipart。除显式的管理员额度外，不设固定文件或总字节上限；每进程最多两个暂存接收，按实际余量检查 spool 及目标卷，有资源压力时明确返回 429/507。流不完整不生成部分收据；重复请求仍须同账号、目标、幂等键及相同文件指纹。设备、普通导入、附件校验、解包安全和确认追加仍执行各自原合同。服务端已接收绝不等于已追加。反向代理的精确匹配要求见[部署](../deployment.md#fixed-target-append)。

<a id="bounded-plugin-pair"></a>
## 小插件包的有界双槽（2026-11-29 候选，未部署）

只有一个被选举的监督者。普通导入、维护、选择性追加和旧上传仍按单槽处理。完整文件校验后，对不超过 512 KiB、展开量不超过 1 MiB、最多 128 个成员的小包读取有界包头；无法证明来源及资源独立就不发第二个租约，不影响其后正常单槽执行。相同来源、已有同目标、共享资产根、部分包一律不配对。新目标的目录位置在同一提交事务尾部分配；正文与目录不存在中间可见提交。

二槽还要求有效容量至少 640 MiB、可用至少 448 MiB；该预算不是大包保证。两个子进程各持自己的 PostgreSQL 会话租约、token、心跳、停止标记和发布前最终栅栏。停止/接管以 token 和实际数据库租约核验。结束时遇到监控短锁仅核对原回执，不再次运行导入。资源不明、内存不足或有旧执行时不并行。全局资产唯一性和可访问状态检查保留。无 migration，不增加插件授权范围。[测量方法与结果](../evidence/batch-markdown-2026-11-29/README.md)。

<a id="reader-long-message-candidate"></a>
## Indexed Reader long messages — local candidate, 2026-11-25

Reader `reader-chat-v1` archives are recognized by their verified byte index,
not reparsed using generic Markdown headings or the generic per-message text
limit. Source membership, byte ranges, UTF-8, SHA-256, tree lineage and resource
references are still checked before canonical persistence. Existing ordinary
Markdown / JSON parsers and their admission rules are unchanged.

In the streaming path, `RecordSpool` may externalize long `plain_text` and
`display_text` into checksum-named UTF-8 sidecars. The descriptor explicitly
adds `text_sidecars: 1`; metadata keeps its original 16 MiB record guard.
Equal plain/display bodies share one file and one decoded value. Each read
checks the exact local path, length and digest; it never accepts caller-supplied
external paths. Block iteration preserves original `splitlines(keepends=True)`
offsets without materializing every line. Resource and workspace checks remain
active, including inside a long code block, not only between messages.

The current program still reads old descriptors with inline text. **Old workers
cannot read new sidecars:** deploy API and worker together, complete or preserve
new pending drafts before reverting, and do not advertise a Web-only compatible
rollback. No user-visible export schema or canonical database schema changes
for this storage change. Resumable extension upload reuses ordinary import
sessions and only queues analysis after whole-file acceptance.

[Extension contract](BROWSER_EXTENSION.md#capture-streaming-candidate) and
[reproducible local evidence](../evidence/extension-capture-2026-11-25/README.md)
separate this candidate from production and retain failed memory checks.

<a id="message-sized-work-under-fixed-memory--candidate-2026-11-21"></a>
## Message-sized work under fixed memory — shipped in v0.1.5

An import still has one serialized worker and one atomic canonical commit.
Smaller internal units do **not** publish Markdown first and leave attachments
missing while another task finishes. Low memory uses the existing disk spool,
per-message writer and bounded file I/O; ample headroom retains the bulk parser.
No dependency, schema, source format or production memory setting changes.

<a id="exporter-draft-admission"></a>
**Exporter v1 admission (December 9 candidate, not yet deployed):** The bulk estimate
charges the larger of the proposed read and stored sources, as the actual parser
does. A headroom sample does not reserve memory. If the first materializing read
is refused for memory, a non-ZIP commit can try the separately admitted, fully
validated bounded reader **before** returning any conversation. It does not
resubmit the import, replay a prefix, bypass a busy lane, discard private fields,
or borrow the slot held by a selective append. Insufficient bounded headroom still
refuses the commit. [Measured controls and release boundary](../evidence/domain-plugin-2026-12-09/README.md#v040-gates).

- Standalone `.md` / `.markdown` adaptive sources use the existing streamed
  Markdown parser when live headroom cannot satisfy normal admission. It reads
  bounded lines/messages and publishes the already-supported v2 internal draft.
  Format detection and mapping remain authoritative; a suffix does not make
  invalid content acceptable. Replacement admission uses the replacement's
  actual extension, not the previous source's parser.
- A server-created v1 canonical JSONL draft normally stores an entire
  conversation on one line. Under low headroom, non-ZIP commit first validates
  the whole file, checksum, constructors and exact preview counts, indexing
  message byte spans and SHA-256 on disk. It then reuses the v2 message writer
  without copying all bodies. Each encoded message is at most 2 MiB, cumulative
  conversation headers at most 64 KiB, and nesting at most 64. Temporary indices
  are task-owned and removed on completion or failure; reviewed sources/drafts
  are not rewritten.
- Nonempty conversation-level annotations, notebooks, source references or
  attachments, and oversized units, return to the **unchanged** whole-record
  admission before any canonical write. The new stream writer preserves the
  bulk writer's fallback source positions/metadata as well as explicit v2 refs.
  It does not silently strip private content to qualify for a lower budget.
- This bounded lane reuses the existing effective-capacity reserve
  `min(512 MiB, max(128 MiB, capacity / 8))`, plus a 64 MiB workspace for
  admission, continuous live-headroom checks and a 64 MiB process-RSS growth
  limit. The global 512 MiB materialization reserve is **not** lowered.
  Unavailable probes, pressure during processing, cancellation and disk failure
  fail closed; late failure rolls back canonical writes, retaining the source.
  Storage exhaustion remains `IMPORT_STORAGE_FULL`, not a misleading 500.

**Boundaries:** arbitrary source JSON/mixed-format analysis still needs its
original materialization budget; optimizing an already-generated JSON draft is
not a streaming JSON source parser. `.cr`, rich private-content v1 drafts and
the source-qualified legacy ZIP lane do not borrow this admission. Existing ZIP
attachment transfers already stream in 64 KiB chunks; no attachment thread pool,
shared-session concurrency or partial-publication protocol was added.

[640 MiB Linux measurements, semantic/rollback tests and failed attempts](../evidence/import-units-2026-11-21/README.md)
are isolated tests. The [v0.1.5 production receipt](../deployment.md#v015-production) independently
binds the installed API and worker to the qualified release; no synthetic production import was run.

## Auxiliary heartbeat must not wait for canonical work — worktree 2026-11-12

Task heartbeat updates now lock only the matching task ID with
`FOR UPDATE SKIP LOCKED` before the existing status/execution-fenced update.
A busy row retains its last confirmed task heartbeat; this is not progress or a
business failure. Worker liveness remains independently committed, and existing
transaction-local deadlines stay in force. Canonical progress already skips
locked import rows; neither auxiliary lane may wait for its own caller.
The production incident was recovered by guarded statement cancellation, not
by deploying this change. See the [receipt](../execution/SERVER_QUEUE_RECOVERY_2026-11-12.md)
and [current goal status](SMALL_HOST_IMPROVEMENT_STATUS.md).

## Admission cleanup and canonical result reads — worktree 2026-11-11

Legacy preview (including `.cr`) no longer removes source/draft bytes after
COMMIT has been attempted: a missing acknowledgement is not proof of rollback.
The request still fails with an unconfirmed-preview error, not a fabricated
success. Pre-COMMIT rejection retains its original status/code even if scoped
cleanup fails; parser admission is released in an independent finally.
Adaptive initial-admission rollback and private source/draft temporary unlink
follow the same primary-error preservation. Sanitized warning events contain
only the failure class. Leftovers are not claimed removed or automatically
enrolled in a purge; explicit disposal/retention boundaries are unchanged.

After canonical queue/retry acknowledgement, the Panel uses a new local read
identity alongside the original import and authentication generation. A fresh
failed/cancelled cache from an earlier attempt cannot stop the new read.
Observer retirement aborts that GET and its inactive cache is not retained.
Status GET keeps its existing10-second limit, now covering the whole response;
caller cancellation, identity and authentication checks fence late data.
Read-only recovery does not resubmit commit/retry. Queued archive restoration
disables its restore action and is labelled as importing, not format analysis.
No archive format, migration, duplicate policy or worker concurrency change.

The last-import session-storage value is only an optional navigation hint.
Getter/get/set/remove rejection cannot fail a confirmed upload, resume, commit
or explicit disposal. Current-page state still updates; a full reload relies
on the existing owned unfinished list/Tasks, not promised local persistence.
Confirmed completion releases pending/workspace even if pointer removal fails.
Selecting another file clears only this hint, never server input or a task.
Task-prompt dismissal also works in-page when local persistence is unavailable;
stored IDs are type-checked and limited to100 in memory and on disk.
This hides a prompt, not a task or cleanup obligation.

Archive submission uses one progress action, rather than two disabled copies.
A failed status GET says “Progress unconfirmed” with the existing read retry;
it does not claim the job is still running. Confirmed completion removes the
old check/restore actions while retaining result/preview and allowing a new
explicit file selection. No new normal-path warning or persistence store.

Release status: `3564cbf`, exact CI `42828329240`, deployed **2026-11-11**.
See the [release and cleanup receipt](../execution/RECOVERABLE_OPERATIONS_RELEASE_2026-11-11.md).
Earlier dated checkpoints below are historical, not pending release work.

## Initial-upload identity and interruption — worktree follow-up 2026-11-11

The initial multipart POST optionally accepts a UUID `Idempotency-Key`; older
clients remain compatible. New Web operations retain the original key, ordered
File references, repair-profile and destination in the existing account-epoch
query cache. The server stores a bounded digest of its own ordered filename,
byte-count and SHA metadata plus the original request options in the initial
analysis job. It does not trust a client hash or missing-resource marker.
Same-owner/key admission takes a non-waiting PostgreSQL transaction lock before
fresh-instance policy initialization. An in-flight repeat returns409
`IMPORT_UPLOAD_REQUEST_PENDING`, not another task or an unbounded wait.
Explicit repeats stream-hash the incoming spooled bytes in64-KiB chunks and
return the original session only when the original binding matches. Different
content/order/options return409 `IMPORT_UPLOAD_REQUEST_CONFLICT`. Analysis
retry/canonical commit remain separate explicit actions; terminal admissions
are not resubmitted. Existing upload/scanning/path/source/admission rules remain.

`GET /api/adaptive-import/requests/{UUID}` returns a no-store nullable receipt
containing only import ID, original task ID and task status. It queries indexed
owner/type/key metadata plus owned import identity, without scanning files,
loading source relationships, hashing, writing or locking the worker. Null
does not prove that a late initial request failed. An owned receipt whose
import is no longer available returns410; no foreign import ID is disclosed.

Upload feedback distinguishes byte transfer from waiting for admission;
100% transferred is not an import success. The XHR has no20-second total
deadline:120seconds with no increasing upload bytes or300seconds with no
response activity after sending ends only local waiting and creates an
unconfirmed result. User stop has the same uncertainty, never implies server
cancellation. Closing the panel keeps transport running; reopening shares its
receipt. Unknown results offer an explicit read-only check then same-intent
retry only after a missing receipt. A rejected repeated request cannot erase
the earlier unknown write. Once an import ID is confirmed, subsequent read
failure offers only opening that original import, never reuploading to refresh.

An unresolved batch can explicitly be retained while selecting other files.
At most three parked batches plus one current operation retain File references;
switching checks swaps them rather than locking older recovery at the cap.
Nothing is replayed/discarded by the switch. A410 owned receipt or a404 when
reading a confirmed import is shown as unavailable, not a transient read loop.
Confirmed admission releases both cached and picker File references. Failed/
unavailable checks offer a collapsed, explicit local-release confirmation:
it removes only the current page check and selection, never cancels server work
or deletes sources. Stale confirmations, account changes, in-flight transport
and active checks cannot release a newer/current operation. Other parked
checks remain. The explanation advises checking Tasks before another import.
Account changes retire transport,
callbacks and private cache. Whole-document reload cannot preserve these File
references: use Tasks/unfinished imports to find durable server work. No Blob
database, migration, automatic source deletion, resumable-byte protocol, or
changed `.cr`/source-replacement protocol is introduced.

Pasted input retains its original immutable text reference with the same
bounded intent, rather than switching to a file-only picker or re-decoding the
generated File. Uploading/unknown text remains read-only but focusable and
selectable for copying. A first explicit rejection permits editing; editing
clears that rejection, and the next explicit analysis uses a new identity.
An uncertain retry still uses the original File/key/bytes. Text references are
released with confirmed/local-ended/account-retired intents, never persisted
to a new draft database. Byte-length calculation is memoized by text, not
repeated on every transfer progress event. A chosen file named
`pasted-transcript.md` is still an ordinary file, not inferred pasted input.

## Known-operation result and catalog reads — worktree follow-up 2026-11-11

Each task-result GET and ZIP-catalog page GET has a20-second complete-response
deadline, including error bodies and non-cooperative transport. Normal queued
work can last longer: only the individual read is bounded, not the whole
operation. The1500ms polling interval and worker resource-wait budgets remain.
Cancellation retires the read, not the server job; authentication changes
reject late task/catalog results. Catalog offset, version, loaded pages and
unsaved classification ownership are unchanged.

After an acknowledged health/preview task's read fails, the same-page control
keeps its task identity and says “Continue reading … result”. It does not
submit another POST; existing mapping values and previous health results stay.
Timeout copy says input is retained and nothing was resubmitted. A missing
task, unknown/mismatched task identity/status, or malformed committed result
ends polling with the existing unconfirmed/Tasks recovery, not success or an
infinite loop. Terminal failures and a lost initial POST acknowledgement still
do not permit blind resubmission. No automatic retry, upload/write deadline or
claim of task-ID/draft persistence across a full page reload is added here.

## Bounded stale recovery and canonical lease — worktree follow-up 2026-11-11

Each worker iteration reads at most100 stale ImportRecords and100 stale
BackgroundJobs in stable oldest-heartbeat/creation/ID order. PostgreSQL skips
row locks and refreshes existing ORM identities before checking attempts. A
following iteration handles the remaining batch; normal job/import FIFO and
the deliberately lower noise-scan priority are unchanged.

Canonical commit, including the legacy inline and `.cr` entry, holds one
nonblocking PostgreSQL transaction advisory lease per import before reading
sources. Stale recovery must obtain that same lease: elapsed heartbeat time
alone cannot authorize replay while a canonical transaction remains alive.
Commit/rollback/connection loss releases the lease automatically. This follows
the existing analysis lease pattern without a table, migration or new service.
SQLite compatibility does not claim the same distributed guarantee.

A duplicate worker invocation leaves the live task unchanged. Failure publication
rechecks processing status and the claimed attempt/start time under a row lock
and execution lease, so a retired failure cannot fail a newer execution.
Unclaimed queued work is not executed by a stale direct invocation.
Inline HTTP contention returns409 `IMPORT_ALREADY_PROCESSING` with task-status
guidance; it neither claims success nor changes the original task to failed.
An already-processing inline request returns its existing202 task projection,
without resetting the current phase/start time or calling the writer again.
Source validation, scan/CRC checks, transaction rollback, retry limits and
explicit manual recovery remain unchanged. No source is automatically deleted.

Canonical progress publication uses the existing1500ms statement/250ms lock
transaction limits and skips locked task rows. A warning written by the
canonical transaction can hold that same row: the auxiliary connection must
not wait for its own caller to finish. It also checks the current attempt/start
identity. SQL failure publishing progress retains the last confirmed progress
and logs one redacted warning per failure spell; it does not abort canonical
work. Real source/persistence failures still roll back. This is not a guarantee
that arbitrary connection or OS calls can be interrupted within1.5seconds.

## Commit transport correction — released 2026-11-11

The dedicated five-minute Pages API commit proxy now forwards the complete
options body (bounded to16KiB), content type/length and existing origin/cookie.
Previously it disabled parsing but never forwarded the body, silently dropping
duplicate policy, explicit destination and image-lane options. Commit uses a
fresh upstream connection rather than the default pooled keep-alive socket;
a reset or incomplete response is never automatically replayed as another POST.

The import pane retains an unknown-result control by account/import identity
across dialog remounts in its query cache. It prevents duplicate submission,
offers a finite read-only result check and allows leaving for Tasks. A confirmed
queued/processing/terminal status resumes the existing path. An adaptive
previewed status offers explicit retry of the same import identity and captured
options, guarded by the existing server row lock/status idempotence; it does not
upload again. A legacy archive previewed read alone does not establish that
admission guarantee, so its unknown restoration retains checking/Tasks rather
than offering an unsafe repeated POST.
Source/destination edits are blocked while submission is unresolved. This
in-memory control is not a new durable server receipt or crash-proof client log.

## Retained-stop and task recovery — released 2026-11-11

Explicit stop-with-retention is available, without changing the
previously deployed no-body cancellation contract. The Import pane and Tasks
send `source_disposition: "retain"` for adaptive analysis. Queued work stops
immediately; processing first enters `cancelling`, then the worker acknowledges
at safe boundaries. Acknowledgement changes its owned current session to
`PAUSED`, preserving sources, grouping and settings. Separate confirmed session
disposal retains the old cleanup behavior. No automatic canonical commit occurs.

`POST /api/adaptive-import/sessions/{id}/resume` requires the paused session's
`expected_updated_at`, owned retained sources and an explicit action. It queues
a new analysis identity, verifies source hashes and reuses only valid saved
configuration. The unfinished-session list includes paused sessions. A fresh
Import entry offers, but never automatically restores, the previous session.
Closing or choosing new files does not dispose of retained server work.

Task control and status reads have a 20-second whole-response deadline, excluding
file upload transport. Timeout is an unknown write, not proof of rejection.
Import/Tasks offer read-only checking, no automatic re-send; a stop still
unconfirmed after 30 seconds explains that state without locking new imports.
Tasks have independent action locks and retain unconfirmed action state across
closing/reopening within the same authentication generation. Heartbeat changes
alone do not prove that a retry was accepted or that work advanced.

Analysis claims carry a server-generated execution token. The worker captures
the claim before commit and fences processor entry, progress publication,
heartbeat, unstarted compensation and final publication against it. A live
PostgreSQL transaction lease prevents time-only stale recovery from cancelling
an active writer. Existing bounded IO checkpoints observe cancellation, while
`progress_updated_at` advances only with meaningful progress rather than every
heartbeat. This is cooperative stop, not forced parser interruption.

Source selection order is stored separately from filenames and family grouping;
old sessions have deterministic legacy order without claiming recovered user
intent. Recognition, validation and draft passes visit units in that order,
including interleaved format families. A unit is one loose file, an explicitly
paired JSON/Markdown source, or an archive-derived document with its ZIP
dependencies. ZIP documents do not implicitly pair with loose JSON. Ambiguous
groups do not prevent analysis of independent resolved groups; they still block
canonical commit until resolved.

Worker JSON/mixed analysis and stored-source review actions hold one existing
parser lane, then require the unchanged fixed reserve plus input factor for
only the current materializing unit **before** reading it. Previous source/
draft/sample objects and caught exception tracebacks are not retained into the
next unit. The pure-ZIP lane retains its session-wide live 64-MiB workspace
budget and source guards. Mixed JSON/ZIP still uses standard materialization
admission, not the bounded-ZIP reserve. Legacy synchronous replacement retains
its existing prospective-input admission. This is not a promise that an
individual oversized JSON fits a small host or that all phases are resumable.

Task/session GET may project optional `analysis_progress` with stage
`archives|recognition|validation|draft`, one-based `unit_index`, `unit_total`
and completion of that unit. The count describes the named pass, not imported
conversations. No canonical write occurs until full review and explicit commit.
Only memory/slot contention receives the existing 15/30/60-second bounded wait,
now also for adaptive JSON/mixed work; 30 minutes accumulated waiting requires
an explicit continuation. Format, workspace, scanning, storage and integrity
failures are not automatically retried.

Session GET also adds optional original `sources` metadata (identity, filename,
extension, bytes and server-owned `source_revision`; no storage paths). Replacement accepts FAILED/PAUSED,
requires `expected_updated_at` for those states and queues a new analysis when
the worker path is enabled. Other actions do not inherit this expanded state
permission. A missing old source can be replaced. Active/canonical/derived-ZIP
edits are rejected before staging; old failed retries re-lock the ImportRecord
and reject a newer task association with HTTP409 rather than HTTP500.
Unknown replacement responses keep an authentication-scoped read-only check
across pane close/reopen; they never auto-upload again. A confirmed new analysis
identity or an increased revision of that exact source reconciles the lock.
Changing only the session timestamp does not prove replacement. A late
acknowledgement updates the same account's query cache, including an already
reopened pane; old-account results are fenced.

Before upload, the ordered source list supports append, per-file replacement
in the same position and removal. Nothing is uploaded until Analyze is chosen.
Same filenames are not silently deduplicated. Unsupported/empty/oversized files
have row-local explanations; removing them leaves valid siblings selected.
Inputs and source-method switching are disabled during upload.

`DELETE /api/adaptive-import/sessions/{id}/artifacts/{artifact}` explicitly
excludes one **original** source, including an entire ZIP and its derived
groups; it never skips an unsafe ZIP entry and imports the rest of that ZIP.
The request requires the observed `expected_updated_at`, ownership, editable
state and at least one remaining source. FAILED/PAUSED are supported; active/
canonical states and generated ZIP documents are rejected. The worker flag
returns202/new analysis identity; legacy200 remains supported. Admission counts
only remaining inputs, whose hashes are verified before a new preview. Unchanged
group identities/order are retained; a retained half of a pair is analyzed under
its remaining format, not falsely accepted under its old pairing. All still
need whole-batch review and explicit canonical commit.

Excluded staged files/catalogs are removed only after the owning outer
transaction commits. Savepoint rollback, failed analysis or cancellation retain
old bytes. This exclusion publishes v1 drafts to a fresh filename too, so a final
commit/cancellation race cannot overwrite the old database revision's draft;
the old v1 draft is cleaned only after successful outer commit. Unknown COMMIT
acknowledgements preserve the potentially published new file and require a
status read. Committed cleanup failure retains an orphan and emits safe telemetry
without reporting a failed edit. Source/path checks reject symlink escapes or
sibling indirection. This never changes the user's local original. An unknown
exclusion response offers only a status check; a fresh read proving that exact
source absent, or a new analysis identity, reconciles it. Remaining source/
integrity failures still block, and no partial canonical import is introduced.

Broader recovery, completion review and exact-source CI remain in the
[implementation ledger](../execution/RECOVERABLE_OPERATIONS_2026-11-10.md).
No schema migration or `.cr`/offline/Dexie format change is involved.

Initial task shipped in source `f3b331a`; the body-retention and compressed-input
bounds below ship in current source `50f6de4`. See the
[accepted release and low-memory limits](../execution/OOM_RELEASE_2026-10-19.md).
The initial-analysis task type itself needs no migration; release schema 0052
belongs to protected cleanup review.

## Durable initial analysis task

Creating a multi-file adaptive import no longer parses/analyzes the batch
inside the upload request. The synchronous upload handler performs admission
checks and streams each multipart file to temporary source storage in bounded
chunks, then commits an `adaptive_import_analysis` job on the existing
single-worker BackgroundJob lane. The response contains the import session in
`ANALYZING`/queued state and its task ID; it does not wait for format detection,
grouping or family analysis. The Task Center is the durable progress and result
surface, and the import dialog can close without cancelling work.

The Web clears its in-memory `File` objects after the server acknowledges the
staged source and keeps a same-tab session pointer for recovery. Reopening from
Task Center reads the owned task/session; it does not upload a second copy.
Failures retain staged sources and can retry the same task identity. Explicit
cancellation of a queued task safely removes its temporary sources. Once a
worker has begun processing, cancellation is only requested; the worker
acknowledges at safe progress/transaction boundaries before cleanup. The
canonical import commit is rejected until initial analysis has reached a
reviewable terminal state.

Upload failures before the creation transaction attempts COMMIT roll back and
remove only that session's partial staging. Once COMMIT has been attempted,
staged inputs are retained even if its acknowledgement, the subsequent refresh
or response preparation fails: a failed HTTP response does not prove that no
task was saved. Such responses say to check Tasks before re-uploading, rather
than claiming that persistence definitely failed. A successfully queued task
remains discoverable and processable through Task Center. If the commit did
not persist, the retained files are orphans rather than grounds for deleting a
possibly durable job's inputs.

Cancellation source cleanup is tied to the outer database transaction. Queued
HTTP cancellations and worker acknowledgements remove their staged directory
only after that transaction commits; rollback, abandoned sessions and rolled-back
savepoints retain it. A successful savepoint transfers pending cleanup to its
parent rather than deleting immediately. The configured storage root is captured
when cancellation is scheduled, and resolved-directory guards still apply.
Worktree follow-up (2026-11-11, not deployed): explicit disposal also commits
a versioned private source-cleanup receipt in the existing `analysis_summary`.
The receipt binds a server-generated request revision and storage-root digest.
After-commit deletion records completed/failed/blocked in a separate short
transaction; an unknown receipt write remains pending, never fabricated success.
Only a canceled, uncommitted, conversation-less session can be cleaned. Changed
roots, directory symlinks/junctions and non-directory replacements are protected.
Missing directories reconcile idempotently; stale receipt revisions cannot delete.

The session response exposes only optional `source_cleanup` state/revision/
retryable, not the private root binding. Task Center projects up to20 unfinished
disposals independently of active jobs and terminal-result expiry, suppressing the
same session's old terminal analysis task. An explicit original ImportRecord task
retry repeats only disposal, not analysis/canonical import. No automatic retry is
introduced. A failed filesystem operation does not undo committed cancellation.
An approved account deletion transfers these already-authorized unfinished
receipts to its Root task owner rather than losing them to cascade deletion.
This does not create disposal intent for other retained/successful sources.

The new task type uses the generic BackgroundJob model and worker; it adds no
migration. Other adaptive routes such as stored-source replacement,
reanalysis, grouping and mapping validation remain synchronous FastAPI
handlers executed in the thread pool with bounded admission. This change
specifically removes the initial multi-file analysis from the request path; it
does not assert that every parse path is queued or that a single oversized
source has constant memory cost.

## Import responsiveness and bounded retention

Ordinary import preview and stored-source replacement/reanalysis are synchronous
FastAPI routes: parsing and analysis run in the thread pool, not directly on the
ASGI event loop used by authentication/session requests. Stored-source
reanalysis, grouping, mapping validation/preview, health checks and profile
selection use the same bounded analysis admission. Initial adaptive session
creation is the exception and follows the durable task contract above.

Both maximum individual size and aggregate source bytes determine heavy
admission, including replacement/reanalysis of a previously saved batch. Queue
capacity remains serialized. Memory admission requires the configured fixed
reserve plus `UPLOAD_ANALYSIS_MEMORY_FACTOR` (default 32) times aggregate input
bytes; the factor is an estimate, not a hard bound. Linux headroom accounts for
the lower of host availability and visible cgroup v1/v2 availability. Heavy
analysis fails closed when memory cannot be measured and returns retryable HTTP
429 immediately when the estimate cannot be met. Neither successful parsing nor
a 429 is evidence of production OOM acceptance. Moving work to a thread pool
does not remove CPU/GIL or per-file memory costs.

Family analysis retains a representative analysis and group metadata rather than
every full parsed result. Draft planning streams one group at a time into JSONL;
a group may still contain several conversations. Canonical commit reads and
converts one draft conversation at a time without changing partial-conversation
failure policy. A malformed/expired/truncated stream rolls back the outer
transaction rather than leaving earlier streamed conversations committed.
SQLite regression setup explicitly begins that transaction before savepoints;
PostgreSQL already uses a real outer transaction.

No user import files or production configuration were changed. See
[implementation, synthetic regressions and incident evidence](../execution/IMPORT_STABILITY_2026-10-18.md).

### Draft serialization and admission bounds — released 2026-10-19

Draft writing now incrementally serializes existing dataclass/list containers,
instead of cloning the entire conversation with `asdict` and creating complete
JSON text/bytes copies. The JSONL bytes, hash and draft schema are unchanged.
Commit measures the next conversation record with reads no larger than 1 MiB,
checks its existing size limit before materializing it, and independently
rechecks current memory headroom through the shared admission gate. Even small
commit records require a measurable fixed reserve plus the configured input
multiplier. The slot is held while that conversation is converted/persisted and
released before the next one; independent conversations are not summed.
Both nested generators close explicitly on persistence failure, so retained
exception tracebacks do not keep the slot occupied until garbage collection.

Insufficient/unknown headroom fails the existing import task with an explicit
retry/split message and leaves its durable inputs available. An admission
failure later in the stream rolls back earlier conversations in the outer
transaction. This is not an automatic busy-loop retry or an OS memory
reservation. Search rebuild reads full bodies in batches of eight and flushes
pending index rows after 500 records or roughly 2 Mi text characters, whichever
comes first; one oversized row can exceed that soft batch target.
See [local evidence and remaining limits](../execution/OOM_IMPORT_EXPORT_FOLLOWUP_2026-10-19.md).

### CanJSON gzip round trips

Direct downloads and background jobs write one `.canonical.jsonl.gz` member.
The writer checks the active CanJSON expansion ratio on bounded blocks of
original JSONL. When a block compresses too well, it stores a prefix of the
original bytes without compression and compresses the remainder. This
preserves the input and the expansion check without buffering the entire
conversation. The delivery ZIP stores an already compressed gzip file as-is.
The direct `.canonical.jsonl` filename is distinct from the
`conversation.canjsonl` member inside a Context package.

The receiver still enforces its own current limits. A tighter policy on a
different instance or after export can reject a previously generated file.
See [round-trip tests](../testing.md#gzip-replay-20261227).

### Compressed-input expansion admission — released 2026-10-19

CanJSON JSONL reads are bounded to 64 KiB per read, preserving the existing
line-size/compression-ratio limits and bytes. For gzip, cumulative expansion
beyond the larger of compressed size and heavy threshold triggers the same
fixed-reserve/input-factor headroom estimate, then repeats after roughly each
additional MiB. The check runs before extending/decoding an unadmitted large
record; gzip source detection uses the same path for its manifest. It does not
reacquire a parser slot already owned by the outer request/worker.

Insufficient/unknown headroom remains a resource failure, not mapping drift.
Synchronous preview/mapping handlers return the existing retryable 429; initial
analysis fails its existing task transaction, retains staged sources and can
retry the same job ID after capacity returns. Native CanJSON's absent generic
selectors no longer cause `KeyError`; its matched built-in normalizer remains
authoritative. No source, protocol or migration rewrite is involved.
See [the continuation and exact test boundaries](../execution/OOM_SEARCH_GZIP_FOLLOWUP_2026-10-19.md).

## Plain Markdown and drop-based destination

Markdown that does not contain reliable repeated message boundaries is treated
as one conversation with the complete source file preserved as a single
assistant message. Ordinary file/session validation still rejects empty,
invalid-UTF-8, instruction-package/rescue inputs and malformed structures that
the analyzer identifies as unsafe; this fallback never invents message splits.
The generated conversation title uses the first Markdown H1 when available,
otherwise the existing filename fallback.

Dragging files over an owner workspace dims and lightly blurs non-target
content, while a dedicated central import target and the sidebar Import button
remain available. Only dropping on either explicit target opens the existing
import dialog with those files preselected; dropping on ordinary page content
does not import. The page route supplies the destination snapshot:
the all-conversations surface defaults to unclassified, a project page uses
that project, and a Reader opened with project context retains that project.
Dropping directly on the sidebar Import button follows the same destination
rule. Local drop owners are not intercepted: the Markdown source editor keeps
its attachment-at-cursor behavior, and Context continuation targets keep their
own update behavior. The import dialog shows an active-project/unclassified
selector; the selection is sent with initial upload and, for an existing adaptive session,
saved through its destination endpoint before commit. Ownership and archived
project checks are enforced on the server. A selected destination is immutable
once canonical commit has started. Existing `.cr` routing remains the archive
restore flow.

This feature adds no migration and shipped in source `f3b331a`. The dated
[implementation record](../execution/IMPORT_DESTINATION_MARKDOWN_2026-10-18.md)
retains its focused tests and the then-pending mounted-browser test; release
and production acceptance limits are in the
[accepted release record](../execution/FEATURE_RELEASE_2026-10-19.md).

## Adaptive handling classes (2026-08-25)

The analysis response exposes an explicit `handling_class` for every
StructureFamily. The UI uses this field for its primary action:

- `SUPPORTED`: a verified Chat Reader or CanJSON profile is available; show a
  direct-import state and do not open Mapping.
- `MAPPABLE`: deterministic message boundaries were found, but a profile or
  role/content mapping still needs one user confirmation; open the existing
  Mapping Workspace.
- `NOT_MAPPABLE`: the source is not a safely segmentable conversation (for
  example an instruction/document file or invalid source); do not create a
  mapping plan or learned profile. Keep it in the current Import Session and
  offer diagnosis, replacement, exclusion, or the format-conversion Skill.

The Web treats this required server field as the only handling authority. It
does not derive capability from `resolution_status`; that status remains a
more detailed lifecycle/profile explanation within the selected class.

`handling_reason` is explanatory metadata with a stable code, detail and
recovery action. `resolution_status` remains the profile/session state and is
not a substitute for the user-facing handling class. A mixed session keeps
resolved families and only blocks import for unresolved retained items.

Repeated role-looking labels alone are not sufficient evidence that Markdown
is a transcript. Context or instruction packages that combine explicit package
markers, instruction sections and line-reference records are classified as
`NOT_MAPPABLE`, even when their historical text contains labels such as
`用户:` or `Assistant:`. They remain eligible for replacement, exclusion and
external format conversion, but never enter Mapping. Conversion must preserve
available history and must not invent missing messages.

The current external conversion default is `chat-transcript-normalizer-skill.zip`.
It produces ChatGPT Markdown Transcript Profile v1, a project-defined interchange
format, not an official OpenAI export schema. Personal Skill selection still wins.
Chat Reader does not execute the uploaded scripts or call an external model.

Ordinary import also exposes a collapsed conversion guide before analysis; the
same three steps serve NOT_MAPPABLE recovery. It resolves the selected Bundle,
offers retry/manual copying and returns to file selection. Archive/Context/Skill
routing and permission, quota or transport failures do not use conversion as a
recovery action. A selected batch survives closing the guide. During analysis,
new file selection/drops are disabled; the existing exit remains available.

The adaptive import entry recognizes its ordered bold header and complete message
signatures before generic mapping. Unknown timestamps and assistant model labels
are metadata, not body text. Same-role adjacency is retained; fenced/HTML literal
headings remain body. Model/timestamp displays and historical header values persist
in private SourceMessageRef metadata, separate from canonical message content.
Generated `transcript:N` locators represent file order, not original provider IDs.

The compatibility parser/detector uses the same boundaries. The old
`/api/imports/preview` still requires standardized JSON; standalone transcripts use
`/api/adaptive-import/sessions`. Historical Markdown Skill URLs remain compatibility
resources but are not the current default delivery. Full external serializer and
Context/Offline source-metadata roundtrip acceptance is still pending.

最后核验：2026-08-22。

## 产品边界

Chat Reader 只有两个导入入口：

- `JSON / Markdown`：确定性分析已知或用户学习过的对话格式；支持单 JSON、单 Markdown、JSON + Markdown 和批量文件。
- `.cr` 归档：独立的完整归档恢复流程，不进入 Mapping 或 Profile 匹配。

Chat Reader 是唯一产品。原 AI Conversation Normalization Gateway 已退役，不存在独立品牌、页面、转换结果、下载后再上传或 `.crbundle` 产品流程。它的确定性 Analyzer、候选检测与 Mapping 思路被内化为 Chat Reader 能力；不使用 LLM、爬虫或用户脚本。

## 稳定数据流

```text
SourceFile[]
-> ImportSession
-> InputGroup[]
-> StructureFamily[]
-> ImportProfileRevision match or Mapping
-> CanonicalConversationDraft[]
-> full-family validation
-> ImportPlan / ImportDraft
-> existing canonical persistence service
-> PostgreSQL
```

`CanonicalConversationDraft` 是格式适配与数据库实体之间的稳定边界。Mapping 不接触 ORM entity，也不通过生成临时 Chat Reader export 再调用旧 importer。Profile 验证成功与数据库提交成功是两个状态：提交失败不会把已经验证的 Profile 标记为无效。

<a id="analysis-recovery"></a>

## Session、Group 与 Family

分析等待资源时，导入窗口与任务中心使用同一份 `resource_wait`，显示服务端报告的原因及下次重试时间。等待时隐藏旧进度，用户可以停止并保留来源。已暂停时优先显示继续分析，来源已失效时引导重新选文件。取消只表示任务已停止，只有清理回执为 `completed` 时才显示临时来源已移除。

上传、停止或重试后，若原控件消失且焦点落到页面主体，键盘焦点回到分析状态标题。用户已移到其他控件时保留当前位置。导入位置未确认时，识别出受支持格式仍需等待位置确认后才能提交。

`ImportSession` 使用 `COLLECTING / ANALYZING / NEEDS_GROUPING / RESOLVING / READY / IMPORTING / COMPLETED`，并可进入 `BLOCKED / FAILED / CANCELED`。`INVALID` 是 Family/InputGroup 的条目级状态，不会把整个 session 变成 `BLOCKED`；同一批次中其他 UNKNOWN/DRIFTED Family 仍可完成 Mapping。`BLOCKED` 只保留给旧会话恢复或真正无法继续的 session 状态。关闭 Overlay 会在当前浏览器会话中保留可恢复的 session；明确重新选择文件会取消 session 并清理该 session 的临时来源。

一个 `InputGroup` 是最终形成一个 Conversation 的 JSON、Markdown 或配对文件集合。文件名只作保守 pairing hint。一个 JSON 和一个 Markdown 可直接配对；多文件混合时只有 normalized stem 唯一匹配的 pair 自动成立，其余进入 Group Resolver。

未提交 session 可以随时重新打开 Group Resolver。分析失败的 Group 可以原位替换单个来源文件，或从本次导入中排除；最后一个 Group 不能被排除，必须替换来源或取消 session。替换/排除完成后自动重建 Family 与 ImportPlan。数据库状态先提交，随后才删除被替代的 session 临时文件，因此恢复失败不会先破坏原选择。

`StructureFamily` 只属于当前 session。系统按无正文的结构签名聚类，让同一 Family 只 Mapping 一次，再对 Family 的全部 InputGroup 执行 normalization 和 validation。

来源文件数、单文件和本批总字节数分别取当前账户生效值，不存在所有账户通用的固定 500/512 MiB 批次限制。multipart 的内存 spool 阈值控制何时转入临时文件，不是可导入大小。分片路径、网关与资源准入见[普通 Web 分片](#web-import-parts)。

## Profile 与 Revision

Profile 分为：

- `BUILTIN`：Chat Reader Native JSON / Markdown、CanJSON v1、CanJSON v2、Prompt/Response Markdown。可查看，不可改名、禁用或删除。
- `LEARNED`：用户对 UNKNOWN Family 完成 Mapping 并通过全 Family 校验后获得版本授权。可修改个人显示名称、停用自动识别、查看有权使用的历史版本及重新学习；不提供独立新建或上传格式包。

修复 DRIFTED 格式时，完全等价配置复用已有 revision；配置变化才创建新的 VERIFIED revision，不覆盖旧 revision。Matcher 在用户有权使用的 VERIFIED/SUPERSEDED revision 中进行匹配，因此旧来源结构仍能继续导入。

Migration `20260930_0035` 引入个人版本授权、系统发布、个人偏好与旧 ID 别名。学习立即授予该版本；通过系统版本成功提交 canonical 导入后，在同一事务授予所用版本。格式身份独立于来源账户，删除原作者将来源关联置空，保留历史及他人授权。

管理员发布明确且通过全 Family 验证的 revision，个人修复不会自动更新系统发布。撤回仅取消公共可用性，不撤销既有授权。导入已选定的版本保留在该 session，重新分析时仍可匹配；永久授权仍需成功提交。用户列表按稳定身份合并个人持有和系统提供，并标明实际可用的当前版本。个人名称和启停不影响他人。

配置身份包含规范化结构、映射、受控转换、验证规则和 matcher/normalizer 版本。名称、样本和来源账户不参与等价比较。相同结构但映射或转换不同保持独立，继续走歧义确认。历史重复格式只有完整 revision 配置集合一致时才建立别名，保留旧 ID 和 revision 父关系。迁移先建立旧用户授权，且不自动发布全系统。

管理员候选只返回白名单映射、验证计数和来源账户是否存在；不返回原作者私人名称、样本正文、来源文件名或对话信息。发布名称由管理员明确设置。旧 DELETE 接口只隐藏该用户的格式入口，不删除身份、版本或授权；新用户界面不再提供此操作。

匹配结果为 `EXACT_MATCH / COMPATIBLE / DRIFTED / AMBIGUOUS / UNKNOWN / INVALID`。Hard requirements 与 semantic guards 不满足时不能自动套用；unknown role、required mapping 漂移、关系不完整或竞争 Profile 会阻断自动导入。文件名只能影响候选排序。

Profile 只保存结构、selector、role value mapping、relation、noise rule、受控 transform 和 matcher metadata，不保存用户正文或完整样本。原 Gateway 的 SQLite Profile/Revision/Mapping 表在合并前为空，因此没有历史用户 Profile 可迁移；开发 fixture 不进入正式 schema。

## Mapping 与验证

### Full-family health checks (working tree, 2026-10-01)

Settings' Relearn / repair entry accepts representative source files through the
existing import session. Its health action checks the session's pinned saved
revision (or built-in parser), independently of an unsaved mapping draft. It
normalizes every group, reports each group's issues and exposes a repair entry.
Results and check time persist in the owned Family's `match_evidence.health_check`;
source replacement/regrouping creates a new Family and invalidates the result.
This is a check of the submitted batch, not a claim about every future source.
It creates no conversation, grant or profile revision and does not change the
published format's verification status. Missing sources are reported without
exposing server paths. A pinned session can still be checked after withdrawal.

Recognition, health, mapping preview and confirmed learning use one full-family
validator. A failing member does not stop the remaining groups or copy its error
onto valid groups. Only a bounded selected sample is retained for preview; a
failed selected source never silently displays a different source's preview.
Repair preloads the saved mapping and allows selecting another source content
field from analyzer-provided field paths. New configurations still require full
batch validation before a version is learned. Health result pages contain up to
20 groups, with an optional failed-only filter. No new migration is needed.

统一 Mapping Workspace 根据 `source_mode` 显示 JSON、Markdown 或 JSON + Markdown。JSON Mapping 包含 message locator、role/content/title/timestamp source；Markdown Mapping 使用 Analyzer 候选 boundary；配对模式额外支持 `ORDER / ID / ROLE_TIMESTAMP` relation。

Role source 与 role value conversion 分开保存。`human/ai` 等来源值可映射为 canonical role；未知值必须由用户确认，不能静默降级为 assistant。Noise v1 只支持确定性的 `KEEP / IGNORE`。Transform 仅允许系统定义、可序列化且不可执行任意代码的操作。

Markdown Analyzer 只把已识别的角色标签作为消息边界。当前确定性词典包括常见英文标签以及 `用户`、`提问者`、`助手`、`AI助手` 等中文标签；`ChatGPT *(model-name)*` 一类模型装饰不属于角色身份。Normalization 必须复用 Mapping 已确认的标签集合，因此消息正文里的同级标题或以冒号结尾的普通句子不会被切成伪消息。

Preview 展示 canonical title、message sequence、role、content 和 timestamp。验证覆盖当前 Family 的所有 InputGroup；Diagnostic 包含 layer、pointer、阻断状态和 action。Mapping 内的 Diagnostic 可定位到来源结构、locator、role mapping 或 relation；文件级错误在 Import Overview 显示只读位置上下文以及替换、排除和重新组合动作，不提供无效的 Mapping 定位按钮。

`handling_class` 同时是服务端能力边界。`NOT_MAPPABLE` Family 对 Mapping preview、Mapping save 和已保存 Profile selection 均返回结构化 `FAMILY_NOT_MAPPABLE`，不生成 canonical preview、Mapping draft 或 Learned Profile；前端隐藏入口不是唯一保护。

## UI 与设置

Import Overview、分组和 Mapping Workspace 的操作文案跟随账户语言；来源正文、
文件名和角色原值保持原样。Mapping 未保存时关闭或返回需明确放弃，取消后保留
草稿并恢复焦点；页面卸载提供浏览器保护。验证/保存期间禁止修改映射、切换示例、
重复提交与关闭。连接失败显示可重试说明并保留输入；验证覆盖完整 Family，
成功后才允许保存。文件级诊断只提供实际可执行的修复动作。

普通导入停留在现有轻量 Dialog。复杂 grouping、UNKNOWN、DRIFTED 或 AMBIGUOUS 时扩展为 Chat Reader 内的大型 Overlay，只有三个工作视图：Import Overview、条件式 Group Resolver、统一 Mapping Workspace。没有独立转换产品导航或结果下载页。

设置中的“我的导入格式”优先展示已学习及系统提供的结果，随后展示内置格式。个人改名显式保存并有草稿退出保护；来源、可用版本与验证摘要合并为一条记录。发生结构漂移时，通过重新导入代表性来源进入“重新学习／修复”。管理员专区的“系统导入格式”支持候选分页、配置查看、明确版本发布和撤回。

设置页的“修复格式”会把下一次代表性 JSON/Markdown session 显式绑定到目标 Learned Profile。来源必须形成恰好一个相同 source mode 的 Family；否则安全拒绝。验证通过后创建新 Revision，不通过删除旧 Profile 来重建。

## 安全与兼容

- `.cr` 保持独立兼容恢复。
- 已有 Chat Reader JSON/Markdown 与 CanJSON v1/v2 通过 Built-in Profile 接入统一 resolution contract。
- Profile signature 不包含正文；来源临时文件沿用受控 Import artifact 生命周期。
- `.crbundle` import route、UI、parser、测试 fixture 和 download-first 产品流程已删除；普通附件、AssetObject、Share/Offline 附件以及 `.cr` 中的附件关系保持不变。
- 批量提交沿用现有 ImportDraft 与 canonical persistence 的事务/worker 语义，不把失败项误报成功。
