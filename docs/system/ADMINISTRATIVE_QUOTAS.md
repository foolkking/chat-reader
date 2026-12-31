# 管理员额度合同

<a id="policy-snapshot"></a>
## 开发版只读额度查询

一次查询同时读取实例默认值和指定账号的特例。尚无默认行时仍保留个人设置，显式 0 仍表示不限。只复用查询结构，每次绑定当前账号，按事务可见性重新取值。已加载的旧对象不会掩盖外部已提交的调整，当前事务修改过的额度行优先，不会提前写入或被只读查询覆盖。初始化、管理员修改、并发冲突和容量计费仍走原有流程。见[两会话验证](../execution/DEEP_OPTIMIZATION_2026-12-30.md#simultaneous-requests)。

<a id="staging-space"></a>
## 上传暂存与断点

账户配额决定能否写入业务数据。上传时还需要真实的临时盘空间，不能把两种错误混为一谈。网页、插件、固定追加、附件和个人或系统归档在表单溢出到磁盘时按文件内容检查。HTTP 边界、表单字段和未写入的整片不算作文件。支持匿名文件发布的导入目录可以直接接收原件。其他情况先写临时目录，在导入卷复制时再检查该卷。对象隔离区与发布工作副本分别核对，S3 模式检查其本机暂存目录。

单个接收进程按文件系统计算并行在途写入，保留 32 MiB 安全余量。没有跨进程的空间保证，写入、刷新和发布阶段仍需处理系统返回的容量错误。写入不完整报 503 `UPLOAD_WRITE_INCOMPLETE`，磁盘空间不足或文件系统配额耗尽报 507。普通接收保留 `IMPORT_STORAGE_FULL`，固定目标表单保留 `APPEND_STORAGE_FULL`。归档预检沿用原有归档错误格式。管理员调高账户容量不能解除临时盘不足。

分片回执只确认经过长度、摘要、落盘和数据库提交的前缀。提交结果不明时先按同一请求核对。重传从已确认位置继续，去掉前次未确认的尾部。用户关闭面板可以保留本页选择，刷新页面不保证保留本机文件句柄。附件已取得上传条目后，加入对话时遇到明确的空间拒绝可以重试同一条目。已受理任务的原件保留与过期规则仍按任务阶段执行。

<a id="recheck-limits"></a>
## 额度变更后继续原操作

开发版账户特例留空继承，明确填写 0 按对应字段规则生效。后台并发分为继承、自动、1 和 2，全站设为 1 时账户仍只可运行一个任务。表单区分当前生效值与尚未提交的输入，未完成的数字不能保存。全站插件额度可跟随单文件，账户特例通过留空继承。

网页核对额度只读取当前账户的能力。导入保留已选文件，批量导出保留顺序，整项目同时重新核对成员。批量每条对话占一个 ZIP 条目，单批上限取对话数和归档条目数中较小的正数。两者均为 0 时没有这两项限制。降额后仍可核对已受理的任务。

直接下载或后台导出收到明确拒绝后，在原位置提示检查范围或核对额度。只在有关数值提高且选区条数符合条件后重新开放原操作。分包目录、单个成员与分包大小按各自约束判断。核对不下载、不入队。最终字节数和内容完整性仍须在用户再次提交时验证。如果拒绝后的首次额度读取失败且没有可用的原值，先成功读取一次作为比较起点。批注同步见[失败和重试](PWA_OFFLINE_RESILIENCE_CONTRACT.md#sync-rejection)。

<a id="export-integrity"></a>
## 导出、下载与恢复

开发版在实际导出范围内检查活动消息和当前版本的归属。全量下载遇到缺失、悬挂或指向其他消息的当前版本时，直接导出返回 `409 EXPORT_MESSAGE_INCOMPLETE`，后台导出不发布部分文件。选区只校验所选内容，Context 从指定起读点开始校验。个人和系统 `.cr` 生成与预检使用 `ARCHIVE_MESSAGE_INCOMPLETE`，单对话离线包生成使用 `OFFLINE_MESSAGE_INCOMPLETE`。修复来源后可重新生成。已保存的本地副本和旧格式读取路径不变。

`export_selected_count` 检查显式选择的消息数，`export_batch_count` 检查批量导出的对话数。CanJSON 每个对话分别检查消息数，单行按最终 UTF-8 字节含换行校验。gzip 同时检查压缩前后的总量。批量 ZIP 检查成员数及总量。容量模式停用旧的传输业务上限，仍执行格式、路径、摘要和访问检查。

相同请求键和参数可以在降额后找回原受理结果。查回执不启动新任务。首次创建、重新生成与 worker 实际处理按生效策略检查。获取下载凭据、整文件和 Range 取回分别核对当前来源归属。转移、删除等导致来源不可访问时，旧凭据不能继续取文件。旧无属主对话沿用服务端已验证的访问范围和请求账户额度。

批量导出被明确拒绝时保留选区。响应丢失时先核对旧请求，不能根据一次网络错误丢弃。若旧来源已不可访问，可选择放弃本机回执，再单独提交新选择。详见[解压、回导、并发与授权验收](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-export)。

<a id="mutation-budget"></a>
## 合并、正文与批注同步

开发版对手动合并、整理对话和后台合并使用相同的账户生效上限。手动合并计入所有选中消息，整理计入实际参加合并的消息，后台合并统计所有来源的活动消息。等值可执行，0 不限。整理预览超额时直接显示条数和上限。确认时重新检查，超过返回 `422 MERGE_MESSAGE_LIMIT`。已受理的后台合并沿用受理时记录的上限，同键重试返回原任务。

实时分享只包含组内部分消息时，手动合并返回 `409 MERGE_SHARE_SCOPE_CONFLICT`，整理对话自动保留该边界。全组选中时，实时分享改为指向合并后的消息。固定分享继续使用原快照。批量移除附件会核对归属和当前引用，再撤销相应公开链接。历史版本仍可引用原对象。

编辑、插入和拆分按每条新写入的正文检查 `message_edit_chars`。已有批注和笔记在降低限额后仍可读取，更改颜色或重定位不会把旧评论当成新输入。同步先核对归属和已提交的回执，再校验新内容。新内容不符合要求时整批返回 422，不返回原文，也不留下部分修改。笔记引用必须属于当前账户、当前对话且未删除。

同账户的批注写入串行。读取回执每批最多 500 个，原请求内的顺序和逐项结果保持不变。新回执按编号顺序写入，跨账户争用同一编号时回滚未取得编号的一方。详见[边界实测](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-edit)。

<a id="scan-scope"></a>
## 清理范围与插件传输

开发版的设置页可以直接扫描全部活动对话，也可以按标题搜索、分页选择。手动扫描的 `batch_action_count` 按当前账户实际参加扫描的不同对话计算。全库请求忽略旧客户端携带的本页 ID，排除已归档和已删除对话。指定范围必须非空且仍可访问。重新扫描保持原范围，重新核对额度和归属。导入时自动分析不占用手动批量选择额度。

`POST /api/content-cleanup/scans` 在批量选择时接受 `Idempotency-Key`，与设置中的全库扫描共用回执查询。同键重试可找回原结果，修改范围必须换键。浏览器刷新后若服务端未受理且本机已无选择，需重新选择。任务运行和应用修改时再次检查归属。

配套插件开发版在单成员大小、偏移或成员数量需要时写入 ZIP64，仍使用 `reader-chat-v1`，按块计算摘要。短读中止打包。服务器保留原有格式、归属、扫描、容量与资源检查。参见[跨 4 GiB 实包与入库](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-transfer)及[清理范围回归](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-scan)。

<a id="selection-budget"></a>
## 分享、排序和正文请求

开发版 Nginx 模板将分享预览、单对话和批量导出请求交给 API 执行 `content_request_mb`。显式上限包含整个 JSON 请求体，按字节计算。定长和分块提交都允许等值，超过返回 413。未覆盖的管理请求和无关路径继续使用原有网关限制。旧部署须更新站点模板才能解除代理先行拒绝。

分享选区按 `share_selected_count` 校验。节选的消息数和轮数只反映选中内容，预览、访客响应和新固定快照省略原对话首问，读取旧固定快照时也过滤该字段。固定分享保留纯文本和快照资源检查，缺少当前版本时整笔回滚。撤销分享每个请求最多 100 个，网页分批发送并逐项核对回执。

手动排序按账户校验，先核对全部标识和归属，再分批更新变更行。排序冲突返回 409，刷新目录后重试。单个标签的成员变更只使增减成员的离线副本失效，改名更新全部成员，合并更新两个标签的并集。参见[分享与目录实测](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-share)。

<a id="effective-capacity"></a>
## 保存与读回

管理员向 `PUT /api/admin/features` 发送变更的字段和读取时的 `base_revision`。版本冲突返回 409，重新读取后核对差异再提交。部分保存夹带只读字段、任意请求含未知字段或类型错误时，整次请求返回 422，已保存的值和修订号保持不变。

已有客户端可以直接回写 GET 返回的完整快照。只有同时包含全部可写字段和 `updated_at`、`revision`、`deployment_bounds`、`transfer_override_accounts` 时，服务端才忽略这四个只读值并重新计算。快照的 `revision` 描述来源版本。要避免覆盖并发更改，调用方需显式提交目标的 `base_revision`。

容量模式下，`GET /api/admin/features` 的 `maximum_storage_bytes` 是全站默认值。登录账户的 `GET /api/auth/capabilities` 同名字段返回该账户生效的上限，与 `GET /api/me/storage` 的 `limit_bytes` 一致。单独设置为 0 表示不限，清空覆盖才会继承默认值。切回分项管理时沿用已保存的分项值。

开发版在同一 SQL 快照中合计各项。每本笔记的标题只计一次，空本也计标题，正文按 Markdown 的 UTF-8 字节计量。同账户多个历史引用共用一个附件对象，重新关联已移除的附件时会重新计量。已有对话、消息或版本只改修订号等非计费字段且归属关系未变时，略过该次刷新触发的全账户计量。后续正文、归属、引用、新增、删除或批写仍触发原有保护。有限容量写入仍在账户锁下核算原用量并在提交前重算，失败随事务回滚。参见[最后 7 字节并发写入实验](../execution/DEEP_OPTIMIZATION_2026-12-30.md#storage-write)。

<a id="import-minimum"></a>
## 导入时提前检查剩余容量

创建对话时，写入事务取得账户锁并按最新策略计量。能确定的正文和历史版本按 UTF-8 字节计算，可能因附件标识替换而缩短的版本留给最终结算。只有预计可能超额时，才在暂存、扫描和发布附件前分块读取选中的有效成员，计算 SHA-256 和实际字节数。临时磁盘索引按哈希与大小去重，再扣除该账户仍持有的对象。缺失占位和其他账户的引用不抵扣新增用量。

只在最低新增量大于零且已证明超额时返回 `ACCOUNT_STORAGE_EXCEEDED`，缺口可能小于完整导入所需空间。预览值、原件大小、ZIP 声明和客户端提供的摘要都不能直接拒绝导入。调额或释放空间后可在原件有效期内重试原任务。多对话的累计增长、笔记、接续文件及选择性追加仍由提交时的净增长检查兜底。插件整条新建和另存副本走相同检查，已存在对话的同步不会按整个包重复收费。

<a id="account-picker"></a>
## 按账户调整限制与插件授权

仅根管理员可以展开账户选择器。它通过 `GET /api/admin/access/users/page?view=identity` 每页读取 20 个账户，只返回 ID、邮箱和显示名。普通目录的默认 `full` 视图保留使用量统计。两种视图使用相同的排序、权限和字面搜索规则，`%` 与 `_` 不会扩大范围。

超过一页时可按姓名或邮箱查找。搜索、翻页、没有匹配结果以及重试读取都保留正在编辑的账户。只有明确切换才更换修改对象，有未保存的限制时先确认。关闭分组会取消目录读取。

<a id="capacity-controls"></a>
## 容量、全站并发与已有上限

开发版「功能与默认值」首屏提供容量模式和全站后台任务并发。选择 1 后新任务串行领取。自动或最多 2 个仍要通过账户并发、资源和读写隔离检查。改变并发不撤销正在运行的租约。

按账户存储时，原传输分项及相应的账户特例停用，切回分项限制后恢复。独立生效的「对话操作上限」显示已设上限的项数，可单独修改合并、编辑、正文请求、批量操作、分享选区、标注、笔记块数和单块字符。选择「全部设为不限」只将这八个默认值改为 0，保存前可恢复。已保存的账户特例、功能权限、解压比例和路径层级等检查不变。

保存只发送当前模式中修改过的字段及读取时的修订号。当前模式不适用的草稿会列出名称，可取消并切回编辑。确认放弃且保存成功后才清除。遇到修订冲突或未收到回执，先读取服务器状态，仍有差异时保留输入供比较，不自动重提。详见[管理页验收](../execution/DEEP_OPTIMIZATION_2026-12-30.md#quota-admin)。

<a id="account-storage"></a>
## 按账户存储管理（0072）

空库首次使用 `scripts.owner_auth provision` 或 `ensure-configured` 建立管理员时，默认按账户存储，容量 `0` 表示不限，全站后台任务默认单槽。合并消息数、编辑字符数、内容请求和批量操作默认不另设上限。开发版首次初始化还将分享选区、批注字符、笔记块数、单块字符设为 0。下方字段表保留数据库原始默认值。已有账户、对话或已保存策略的安装不会被初始化覆盖。重启、修改管理员配置及重设密码均保留管理员的选择。

在「设置 → 管理 → 功能与默认值 → 容量管理」可切换两种策略。切换确认显示有独立传输设置的账户数。系统和账户原来保存的分项值都保留，切回时恢复。切换不会删除历史内容。

| 选择 | 保存的字节值 | 效果 |
| --- | --- | --- |
| 继承系统 | 账户 `storage_bytes = null` | 使用当前 `maximum_storage_bytes` |
| 不限 | `0` | 该账户没有容量上限 |
| 指定容量 | 正整数 | 可用 B 至 TiB 输入，换算结果须为安全整数，允许 1 B |

个人 `.cr` 在预检时显示当时可用空间、预计新增量和缺口。恢复前在目标账户锁内重新核算，提交时按实际占用结算。空间不足时，可先释放空间或申请调额，再在原件保留期内重试。系统 `.cr` 在写入第一个账户的附件前核对全部目标账户，按管理员本次选择的设置和各目标账户的有效额度计算。既有账户的单独设置保留。不同账户共用同一物理对象时分别计量。

配额按一个账户持久保存的逻辑内容计量。附件按尚有有效引用的资产对象去重，含多个对话共用的资源。正文按所有消息版本和描述的 UTF-8 字节计。还计入有效评论、笔记标题及正文、续写版本引用的内容对象、用户 Skill 及其去重文件。可恢复的历史仍占用空间。上传原件、临时索引、下载和导出副本、本机离线库、数据库索引及缓存不计入。该用量与服务器文件系统占用不同。

普通写入和 PostgreSQL COPY 批写都在首次修改前记录账户用量，提交时按有效策略核算。账户已经超额时仍可执行不增加占用的操作。大包可能在提交阶段才提示空间不足。释放空间或调额后，可在原件保留期内重试原任务。见[超额回滚、调额与重试实测](../testing.md#core-c5a531ff)。

- 启用后，Web、插件、追加、离线包和归档导入导出的旧文件大小、合计、目录、附件、消息数及选区数量等分项额度停用。合并、编辑、Skill 和设备策略仍可单独配置。压缩比、路径与嵌套、哈希、扫描和授权继续检查。上传块大小只决定传输方式。
- 下载离线包时，容量模式根据服务端写入的实际压缩大小、最大成员和展开总量，分别向上取整到 MiB 后发送给浏览器。旧任务缺少统计时只读取 ZIP 目录。分项模式继续按账户有效设置发送。浏览器仍检查实际解压长度、CRC、附件摘要和本机剩余空间。无响应头的老服务沿用原有安全边界。
- `GET /api/me/storage` 提供当前账户的分类用量、上限、剩余量及按大小排序的附件引用。`offset` 和 `limit` 支持分页，`limit=0` 仅取摘要。只有最后一个有效引用释放后才会减少该附件计量。第三方账户的引用不可见。
- PostgreSQL 在持久写入前按账户序列化，提交前再次核对有效策略和实际用量。恰好用完允许提交，只有增加用量且超限才拒绝。超额账户仍可阅读、导出和清理。失败、取消或回滚不会保留配额预扣。`ACCOUNT_STORAGE_EXCEEDED` 提供原用量、净增量、上限和缺少字节数。释放空间或调整上限后重试。切换期间收到 `STORAGE_POLICY_CHANGED` 时按新策略重试。

下面的导入分项、解析数值和默认值表适用于沿用分项限制的实例。

2026-12-07 已核对生产 API/worker、59 项系统及账户字段、普通文件和合并字段、
受控上传网关与只读有效政策。[交付证据及真实账号未验收边界](../evidence/admin-quotas-2026-12-06/production.json)。

<a id="import-limits"></a>
## 导入额度（分项限制模式）

设置 → 管理 → 功能与默认值。主区集中展示普通单文件、批次总量、来源文件数、单附件和 Markdown 单条正文；「归档与长对话」披露归档压缩/展开大小、单项大小、条目数、附件对象数和标准消息数。该组摘要只显示当前启用项数，避免挤成长串数值；批量取消会先改成待保存草稿，可恢复到本次读取的已保存值。合并消息不控制导入轮数。账户留空才继承，标记为 `0 = 不限` 的字段不再施加该项业务上限；已有正值和新实例默认值不自动改变。

- 「归档与长对话」中的六项归档业务额度均可分别调整，也可用批量操作设为 `0`：归档压缩大小、展开总量、单个 ZIP 文件、ZIP 条目数、归档附件对象数、标准格式消息数（不是轮数）。此操作不修改普通上传、来源文件数、单附件和 Markdown 单条正文限制。
- 手工上传 ZIP 的单文件额度只看压缩包本身。ZIP 内单项默认为 256 MiB，取消后仍受展开总量约束；选定的附件还需符合单个附件额度。默认展开总量 2,048 MiB，目录/清单元数据 8 MiB。设备包附件见下节。
- 「插件、追加与附件下载」和「高级：解压与格式安全」按需展开。插件及固定目标追加可以使用独立上传值。压缩比、路径/嵌套、目录元数据、校验、扫描和实际资源准入与业务容量额度分离，不由批量解除额度关闭。

<a id="archive-object-limits"></a>
## 个人和系统 `.cr` 的对象限额

使用分项配额时，导出和恢复预检按包内实际文件统计 `assets/objects/`、`skills/objects/`、`context/objects/`。同一文件多次引用只计一次。目录占归档条目数，不占对象数。单个对象按解压后的大小校验，流式 JSONL 表按单条记录和解压后总量校验，清单大小使用 Canonical 单行上限。等于上限可通过。

任务会区分归档上限和目标账户空间不足。调整归档上限后，预检上传仍可用时可直接重试，过期或已移除时需重新上传。账户容量模式仍按[账户空间规则](#account-storage)执行。

## 优先级与边界

- 系统值由 `InstanceFeaturePolicy` 保存；`UserLimitOverride` 非空值覆盖系统值，可高于或低于系统值。账户 `null` 才是继承，`0` 不是继承。
- 标有「0 为不限」的字段没有额外业务额度。普通单文件和普通批次总量独立执行；取消单文件额度不自动取消批次额度。
- 系统追加/插件上传的 `-1` 继承普通单文件，`0` 不设业务额度；账户对应字段留空继承系统，不能填写 `-1`。
- 可取消的归档压缩/展开/单项大小和数量限制用 `0` 表示不限；结构安全、目录元数据等内部解析预算仍是正数，位于高级区，不作为普通用户导入配额。它们属于格式完整性或临时处理准入，不代表系统容量；发现它们阻挡合法的大包时，应验证资源单位处理方案并调整对应管理值，而不是要求用户拆小数据。
- 上传所有者、授权、路径穿越、哈希/格式/来源完整性、真实磁盘和内存准入、取消及租约校验不因额度放宽而取消。内存不足/磁盘不足是可重试的资源状态，不伪装成固定大小超限。
- `2147483647` 是数据库整数字段的可表示边界，不是已验证上传大小。浏览器测试保存 20 GiB 额度不代表实际传输了 20 GiB。
- 后台并发上限适用于全站。1 让所有账户排队串行，2 允许符合资源和读写隔离条件的两个任务并行，0 由执行器自动决定，最多两个。账户可以进一步限制自己的并发。Context 每包大小默认 480 MB（十进制）。详见[执行与分包合同](INCREMENTAL_INDEX_AND_CONTEXT_PARTS.md)。
- 全站改为 1 时，每个账户显示的有效并发都为 1。已运行的任务保留原租约，后续任务按新上限领取。账户原有设置会保留，全站放宽后重新生效。
- 项目导出预览、批量提交和后台生成均按当前账户的归档额度检查。每条对话占一个 ZIP 条目。新请求超额时在入队前返回 413，已有回执仍可按原键查询。Markdown 和 CanJSON 直接下载在同一只读快照核对归属、额度和内容。
- 服务端读取 Context 包时采用当前账户的归档和单行设置。独立 Skill 的默认值只适用于独立运行。回传整包时仍校验路径、膨胀率和目标对话。超出包大小或条目数时可分别上传 Current 和 Index。接续文件自身上限分别为 1 MiB 和 8 MiB，拆开上传仍会校验。

<a id="plugin-assets"></a>
## 插件对话包的附件

设备上传、分块续传和选择消息导入共用以下规则。额度按导入所有者计算，后台分析和提交分别读取当时的生效值。

| 检查对象 | 设置 → 管理 → 功能与默认值 |
| --- | --- |
| 插件上传的整个包 | 「插件分块上传」控制传输大小，系统值 `-1` 继承普通单文件 |
| `reader-chat-v1` 清单中声明的单个附件 | 「单个附件」控制附件字节数，`0` 不设单附件业务额度 |
| `conversation.md`、`reader/source.jsonl`、`manifest.json` | 「ZIP 内单个文件」继续生效，清单还受目录元数据预算约束 |
| 整个归档，包括每个附件 | 展开总量、条目数、压缩比、路径及资源准入继续生效 |

服务器必须保有已认证设备的上传记录，并验证包头、文件集合、消息引用和附件摘要链。文件后缀及 `assets/` 路径不能单独决定配额。附件作为文件流写入隔离区，核对来源摘要、长度和扫描策略，ZIP 附件不递归解包。手工导入的 ZIP（包括同样的 Reader 包）、Context 和 `.cr` 仍执行各自的归档限制。

## 实际执行点

普通 Web 超过 4 MiB 自动[分片](ADAPTIVE_IMPORT_CONTRACT.md#web-import-parts)，各片重查当前策略，清单和二进制分开计量。普通 multipart 在落盘过程中按当前账户文件数、单文件和总量中止超额接收；创建任务前再次核对，避免传输期间设置变化。`0` 文件数不再被 Starlette 的 1,000 文件默认值覆盖。固定目标追加保留独立额度；修改来源、旧插件及分块插件使用各自原请求的额度，不退回环境变量。

解析的现有 `get_settings()` 由请求/任务局部 ContextVar 适配为当前所有者预算；不修改进程全局配置。后台分析、写入及导出任务重新读取账户政策，彼此不串用额度。正文 Markdown 原先硬编码的 1 MiB 单条限制亦成为显式设置。完整性失败仍保留原件，不截断正文。

附件对象写入中 `None` 表示不设单文件业务额度，不再将 `0` 当成零字节。Skill 与 legacy 内存型上传按块读取，并在实际大内存处理前做资源准入。清单创建、编辑、标注、批量操作、固定分享和导出选择均从有效政策读值。

Nginx 配套配置对后端鉴权的上传及内容写入路径取消旧静态上限，并补齐来源替换及旧插件路径。内容 JSON 请求由管理员 content_request_mb 在鉴权后流式计数；身份/纯控制请求仍有传输安全预算。身份字段长度、分页响应大小、预览/搜索摘要长度、图表/表格编辑工作集和单进程内存保护不属于保存额度，本轮未移除，不宣称可关闭完整性或资源保护。

## 字段表

普通单文件：`maximum_import_size_mb` / `import_size_mb`，0 不限；合并消息数：`maximum_merge_message_count` / `merge_message_count`，范围 0..2147483647，0 不限。值 1 合法，会拒绝包含两条及以上活动消息的合并；它不限制导入轮数或普通导入。其余如下。单位在界面标签中展示。

| 账户字段 | 系统字段 | API 最小值 | 分项模式的原始默认值 |
| --- | --- | ---: | ---: |
| `background_tasks` | `maximum_background_tasks` | 0 | 2 |
| `context_part_mb` | `maximum_context_part_mb` | 1 | 480 |
| `append_legacy_indexes` | `maximum_append_legacy_indexes` | 1 | 250 |
| `append_ranges` | `maximum_append_ranges` | 1 | 4096 |
| `append_decision_kib` | `maximum_append_decision_kib` | 1 | 256 |
| `markdown_message_mb` | `maximum_markdown_message_mb` | 0 | 1 |
| `offline_compressed_mb` | `maximum_offline_compressed_mb` | 1 | 512 |
| `offline_expanded_mb` | `maximum_offline_expanded_mb` | 1 | 512 |
| `offline_entry_mb` | `maximum_offline_entry_mb` | 1 | 256 |
| `offline_checklist_targets` | `maximum_offline_checklist_targets` | 0 | 50 |
| `support_message_chars` | `maximum_support_message_chars` | 0 | 20000 |
| `attachment_queue_count` | `maximum_attachment_queue_count` | 0 | 100 |
| `archive_catalog_mb` | `maximum_archive_catalog_mb` | 1 | 8 |
| `archive_catalog_links` | `maximum_archive_catalog_links` | 1 | 32768 |
| `spool_record_mb` | `maximum_spool_record_mb` | 1 | 16 |
| `content_request_mb` | `maximum_content_request_mb` | 0 | 60 |
| `draft_line_mb` | `maximum_draft_line_mb` | 1 | 1000 |
| `share_selected_count` | `maximum_share_selected_count` | 0 | 10000 |
| `batch_action_count` | `maximum_batch_action_count` | 0 | 10000 |
| `notebook_blocks` | `maximum_notebook_blocks` | 0 | 5000 |
| `notebook_block_chars` | `maximum_notebook_block_chars` | 0 | 50000 |
| `annotation_chars` | `maximum_annotation_chars` | 0 | 20000 |
| `skill_members` | `maximum_skill_members` | 1 | 256 |
| `skill_member_mb` | `maximum_skill_member_mb` | 1 | 8 |
| `skill_expanded_mb` | `maximum_skill_expanded_mb` | 1 | 32 |
| `skill_upload_mb` | `maximum_skill_upload_mb` | 1 | 16 |
| `skill_text_kib` | `maximum_skill_text_kib` | 1 | 512 |
| `canonical_ratio` | `maximum_canonical_ratio` | 1 | 200 |
| `canonical_depth` | `maximum_canonical_depth` | 1 | 64 |
| `canonical_line_mb` | `maximum_canonical_line_mb` | 1 | 32 |
| `canonical_messages` | `maximum_canonical_messages` | 0 | 100000 |
| `bundle_depth` | `maximum_bundle_depth` | 1 | 4 |
| `bundle_ratio` | `maximum_bundle_ratio` | 1 | 100 |
| `bundle_objects` | `maximum_bundle_objects` | 0 | 2000 |
| `bundle_entries` | `maximum_bundle_entries` | 0 | 5000 |
| `bundle_object_mb` | `maximum_bundle_object_mb` | 0 | 256 |
| `bundle_expanded_mb` | `maximum_bundle_expanded_mb` | 0 | 2048 |
| `bundle_compressed_mb` | `maximum_bundle_compressed_mb` | 0 | 512 |
| `frozen_share_mb` | `maximum_frozen_share_mb` | 0 | 24 |
| `frozen_share_blocks` | `maximum_frozen_share_blocks` | 0 | 50000 |
| `frozen_share_headings` | `maximum_frozen_share_headings` | 0 | 5000 |
| `frozen_share_messages` | `maximum_frozen_share_messages` | 0 | 5000 |
| `conversation_tag_count` | `maximum_conversation_tag_count` | 0 | 100 |
| `offline_checklist_count` | `maximum_offline_checklist_count` | 0 | 20 |
| `reading_list_count` | `maximum_reading_list_count` | 0 | 500 |
| `export_preset_count` | `maximum_export_preset_count` | 0 | 20 |
| `saved_search_count` | `maximum_saved_search_count` | 0 | 20 |
| `message_edit_chars` | `maximum_message_edit_chars` | 0 | 200000 |
| `import_files` | `maximum_import_files` | 0 | 500 |
| `append_size_mb` | `maximum_append_size_mb` | -1 | 0 |
| `plugin_size_mb` | `maximum_plugin_size_mb` | -1 | -1 |
| `import_total_mb` | `maximum_import_total_mb` | 0 | 0 |
| `attachment_size_mb` | `maximum_attachment_size_mb` | 0 | 0 |
| `attachment_batch_count` | `maximum_attachment_batch_count` | 0 | 500 |
| `attachment_batch_mb` | `maximum_attachment_batch_mb` | 0 | 2048 |
| `export_batch_count` | `maximum_export_batch_count` | 0 | 5000 |
| `export_selected_count` | `maximum_export_selected_count` | 0 | 100000 |
| `extension_devices` | `maximum_extension_devices` | 0 | 32 |
| `extension_grant_days` | `extension_grant_days` | 1 | 30 |

## 升级与发布

Alembic 单一 head 为 `20261219_0074`（0068 额度、0069 Context 分包、0070 并发账户政策、0071 插件项目权限、0072 账户存储、0073 归档偏好显式采纳、0074 合并消息上限允许 0/1）。从 0072 升级需要[独立维护](../deployment.md#storage-0074)。0074 只放宽实例及账户合并消息上限的数据库检查，降级时若存在值 1 会明确拒绝。0068 迁移将原追加 `-1` 的环境相关含义物化一次，保留旧显式账户追加选择。已有解析环境设置物化到新增实例字段。之后环境不再是隐藏上限。单文件账户数据库检查放宽至 int32。

降级遇到旧版无法表示的账户额度、新字段的非默认设置或账户覆盖时明确拒绝，不截断或默默丢弃。需先人工恢复兼容政策，或使用完整升级前镜像和数据集回滚。

API、worker、Web 必须同版，部署前备份并恢复验证；部署还需安装本仓库 Nginx 上传路由，`nginx -t` 后 reload。只发 Web 或只改管理员输入不能解决旧网关拦截。生产保留当前服务加一套已验证升级前镜像/数据，不以本地测试替代上线证明。

验证与保留失败见 [本地整改记录](../evidence/admin-quotas-2026-12-06/README.md)。
