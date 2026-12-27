# 故障排查

## Web 可打开但显示 Failed to fetch

浏览器 Network 中业务 Request URL 应是当前 Web origin 下的 `/api/*`，例如 `http://192.168.1.10:3000/api/conversations`，而不是远端设备自己的 `localhost:8000`。

检查：

```powershell
Invoke-WebRequest http://localhost:3000/api/health
Invoke-WebRequest http://localhost:3000/api/conversations
```

确认 Next.js 进程环境中的 `API_INTERNAL_URL` 指向服务器可达的 FastAPI：本地开发通常为 `http://127.0.0.1:8000`，production compose 为 `http://api:8000`。修改后必须重启 Web。

## API 无法连接 PostgreSQL

检查 `DATABASE_URL`、数据库进程和 migration：

```powershell
Set-Location apps/api
alembic current
alembic upgrade head
```

Docker 中数据库 host 必须是 service 名 `postgres`，宿主机开发通常是 `localhost`。不要在容器内使用 `localhost` 指向另一个容器。

## Migration 服务失败

```bash
docker compose --env-file .env.production -f docker-compose.production.yml logs migrate postgres
```

常见原因是数据库密码不一致、旧 volume 使用了不同初始化凭据、数据库未 healthy 或 migration 代码与镜像版本不一致。不要通过删除 production volume 解决 migration 错误。

## 端口占用

PowerShell：

```powershell
Get-NetTCPConnection -LocalPort 3000,8000 -ErrorAction SilentlyContinue
```

停止旧进程或为临时开发实例选择其他端口。根脚本固定使用 Web 3000 和 API 8000；修改前确认 Next rewrite 和公开 URL 配置一致。

## LAN 访问

Web 已监听 `0.0.0.0:3000`。Windows 防火墙需允许 Node.js 或 TCP 3000。浏览器只需访问 `http://<server-ip>:3000`，不要求直接访问 API 8000。

PWA service worker 只在 secure context 注册。普通 LAN HTTP 作为响应式 Web 使用，不注册是预期行为。

## CORS 或 OPTIONS

使用同源代理时浏览器不会直接跨域请求 FastAPI，通常无需为每个 LAN IP 添加 CORS。只有绕过 Web 直接请求 8000 时才检查 `CORS_ORIGINS`、Origin 和 OPTIONS response。不要在 `allow_credentials=true` 时使用不受控的 wildcard origin。

## 导入被拒或长时间等待

在任务详情核对阶段和错误码。上传受理后可重新打开任务查看进展，避免重复提交。

| 症状 | 处理 |
| --- | --- |
| `ACCOUNT_STORAGE_EXCEEDED` | 从账户存储查看净增量与差额。释放空间或调整容量后重试。需要提高上限时可按[支持申请流程](system/SUPPORT_REQUEST_CONTRACT.md)处理。 |
| 页面显示不限却收到 413 | 先区分[按账户存储和分项额度](system/ADMINISTRATIVE_QUOTAS.md#account-storage)，核对该账户实际生效的设置。无业务错误码时检查命中路径的代理请求体上限。插件分块大小和账户容量分开判断。 |
| `waiting_resources` | `UPLOAD_MEMORY_PRESSURE` 表示内存余量不足，队列满或等待超时另有错误码。自适应任务依次在 15、30、60 秒后重试，此后每次间隔 60 秒。若同一阶段反复回到起点，检查 worker 心跳、容器 OOM 和内存记录。参见[单核实测](testing.md#core-e8dc4879)。 |
| 文件写入失败 | 核对导入卷、临时目录和对象卷的可写性与实际可用空间。重试前查看[原件保留时间](system/RETENTION_CONTRACT.md)。 |
| 预览不匹配或 422 | 检查检测出的格式、配对文件和归档成员提示。参见[自适应导入](system/ADAPTIVE_IMPORT_CONTRACT.md)。个人与系统 `.cr` 走[归档预检及恢复](system/DATA_ARCHIVE_CONTRACT.md#current-cr)。 |

插件传输中断时，先核对[已授权的实例和设备](system/BROWSER_EXTENSION.md)，沿用原请求查找已接收的位置。权限被撤销时须先恢复授权。

## 长会话或 TOC 跳转问题

确认 `/api/conversations/{id}/reader-turn?anchor_message_id=...` 返回目标所在完整轮次，且每条消息满足 `render_blocks.length === block_count`。检查 Reader 稳定 DOM 是否不超过 3 个轮次，以及滚动容器的 `data-navigation-stage` 是否最终为 `settled`。若只有特定导入失败，记录脱敏后的 conversation/message/block 标识，不要上传 raw 私密正文。

刷新恢复失败时同时检查 reading-position payload 是否为 `anchor_data.position_mode=block-relative-v2`（旧数据可为 v1），以及保存发生前导航和 ResizeObserver 是否已稳定。极长消息若目标 block 在测量时反复卸载，检查 virtual range 是否在事务期间固定目标 index。`pagehide` 只应发送最后缓存的稳定位置，不应现场重新读取正在变化的 DOM。

## CanJSON 下载失败

先直接检查 `/api/conversations/{id}/exports/canjson` 是否返回 `200`、`Content-Type: application/x-ndjson` 和安全的 `Content-Disposition` 文件名。若响应可完整读取但 Chrome 下载仍失败，检查浏览器下载目录的磁盘配额；磁盘写满属于客户端保存失败，不应误判为服务端导出失败。gzip 模式应返回 `.canonical.jsonl.gz`。

## Library 重复下载或增量摘要不正确

- 确认 `/api/offline/catalog` 中 conversation `revision` 与 Dexie 中保存的 `offline_revision` 可比较。
- package 请求必须提交 `known_revisions`；相同 revision 应得到 `estimated_bytes=0` 和可安全导入的空增量。
- 变化 conversation 应在一个 Dexie transaction 中替换，未变化 conversation 不应被重写。
- 如果下载后界面仍显示旧内容，检查 package job 完成状态、SHA-256、导入事务和自动更新去重 key，而不是删除整个 IndexedDB。

Dexie 当前为 version 2，并兼容读取既有 v1 数据；Offline package 当前写 v3、读 v1/v2/v3。不要用升级/清库处理普通 revision 不一致。Offline package 与系统归档 `.cr` 是不同协议。

## Offline Library reports `bulkPut` / `AbortError` or opens with 0 messages

`searchDocuments.bulkPut(): ... AbortError` means the browser aborted the
IndexedDB transaction. It does not by itself prove that the server package is
invalid. Check browser storage quota/eviction state and whether another Library
tab is writing the same database. Do not immediately delete the whole Chat
Reader IndexedDB, because that also removes valid offline packages and local
annotation state.

The current importer writes large stores in bounded chunks and verifies each
conversation's message rows before committing package metadata. Recovery order:

1. Keep the server package and reload `/library`; retry the failed update once
   with other Chat Reader Library tabs closed.
2. Check browser site-storage availability. A quota denial needs space or
   persistence permission; repeated `AbortError` without quota pressure needs a
   browser console/IndexedDB error capture.
3. If one package still fails, remove or update that package through the
   Offline Library UI. Do not clear unrelated stores manually.
4. If the package is marked current but Reader shows `0 / 0`, treat it as an
   import-integrity failure. The local `messages` store must contain rows for
   the selected conversation before the package is accepted; retry the package
   and preserve the error evidence without recording message text.
5. If retry still produces zero rows, record the package schema version,
   conversation count, store counts, and browser version only. Do not put
   titles,正文, IDs, attachments, or credentials in diagnostics.

Offline package v1 read compatibility remains mandatory; this procedure must
not be replaced by a database-version reset.

## 附件显示“未扫描”或无法使用

先检查运行时能力，而不是仅检查环境文件：

```bash
curl -fsS http://127.0.0.1:3000/api/capabilities
```

King 的预期状态是 `scanner_provider=disabled`、`scanner_enabled=false`、`allow_unscanned_attachments=true` 和 `unscanned_status=scanner_disabled`。这不是 clean/safe。若策略不允许未扫描对象，上传可以完成暂存，但 canonical 提交应被拒绝。

确认 `ASSET_STORAGE_DIR` 位于 Web Root 外且 API/worker 使用同一 volume。附件对象只能通过鉴权 API 读取；不要把存储目录映射为静态站点。HTML、SVG、Office 和压缩包在未配置隔离预览时下载降级是预期行为。

S3-compatible 后端需要安装 API 的 `s3` 可选依赖，并配置 bucket、endpoint、region 和 prefix；缺少 `boto3` 时服务会给出明确配置错误，不应静默回退到本地路径。

## 合并后附件引用失效

先运行只读完整性报告，不要按文件名或出现顺序自动替换 UUID：

```bash
cd apps/api
python -m scripts.attachment_integrity_report
python -m scripts.attachment_integrity_report --conversation-id <conversation-uuid>
```

全局模式只输出问题代码聚合；指定一个 Conversation 后才输出该对话的
message/version/attachment/occurrence/block identities。该命令会 rollback
会话且不会修复正文。`TEXT_REFERENCE_WITHOUT_ATTACHMENT`、
`ATTACHMENT_WITHOUT_CURRENT_OCCURRENCE`、`OCCURRENCE_WITHOUT_BLOCK` 和
`OCCURRENCE_ON_STALE_VERSION` 需要分别判断，不能把历史 occurrence 当作当前
定位权威。只有旧 UUID 到同一对话 Attachment 的映射唯一且正文引用明确时才可
进入单独修复流程；歧义结果保留人工确认。

单对话报告中的 identity 仅用于当次受控排查。不要把真实 Conversation、Message、
Attachment UUID 或对话正文复制到长期文档、截图、工单和普通应用日志；长期证据只
记录聚合问题代码、数量、命令结果层级和是否完成复核。

## Markdown 间距或字号切换无效

检查 `/api/preferences` 是否返回 `reader_density_mode` 和 `reader_font_size_px`，以及页面根节点是否应用对应 CSS data attribute/variable。间距应影响 paragraph、heading、list、blockquote、table、code、KaTeX/Mermaid 容器和相邻 render blocks，而不只是消息外层 margin。字号允许 15-22px，默认 17px。

## Markdown、Mermaid 或代码块显示异常

- Mermaid 仅客户端渲染，语法失败时应回退为代码块。
- 未知 Shiki language 应回退 plaintext。
- 页面横向滚动通常表示某个 table/code/diagram 容器缺少自身 overflow；在 390px viewport 检查 `scrollWidth === clientWidth`。
- KaTeX 样式由根 layout 引入，构建产物缺失时重新安装依赖并 build。

## 前端检查失败

```powershell
corepack pnpm install
corepack pnpm --filter web typecheck
corepack pnpm --filter web lint
corepack pnpm --filter web build
```

若 build 后只有 `apps/web/tsconfig.tsbuildinfo` 变化，它是增量缓存，不应作为功能改动提交。

## 分享链接失效

检查 link 是否已 revoked、`expires_at` 是否已过期，以及 `PUBLIC_WEB_BASE_URL` 是否与公开域名一致。可从会话的 share 管理界面延期；token 原文不会从数据库重新读取。

## Docker 页面返回 502

```bash
docker compose --env-file .env.production -f docker-compose.production.yml ps
docker compose --env-file .env.production -f docker-compose.production.yml logs --tail=200 migrate api web
curl -v http://127.0.0.1:3000/api/health
```

先确认 Web health，再检查 API 和 migrate。Nginx upstream 应为 `127.0.0.1:3000`，不是容器内部 service name。

## Nginx returns `400 The plain HTTP request was sent to HTTPS port`

This response means the request used plain `http://` against a TLS listener,
commonly `http://<host>:443`. It is an entry-protocol error, not a Conversation
route or Reader data failure.

- Use the configured HTTPS hostname, for example
  `https://chat.example.com/`; do not use `http://IP:443`.
- If an IP address is required, its TLS certificate and SNI/Host routing must
  still match the configured ingress. A successful raw IP TCP connection does
  not prove valid HTTPS routing.
- Port 80 should only redirect to the same HTTPS origin. Port 443 must be
  accepted by a TLS listener; never forward plain HTTP into it.
- Verify the public boundary without touching application data:

```bash
./deploy/verify_https_entry.sh https://chat.example.com
```

The script requires HTTPS health 200 and an HTTP 301/302/307/308 redirect to
the expected HTTPS origin. Do not interpret that transport check as an
authenticated Reader acceptance pass.

## Repair uniquely mapped attachment references

When the read-only attachment integrity report shows stale UUID text references
after a merge, first create a repair plan. This dry run does not change the
Conversation:

```bash
cd apps/api
python -m scripts.repair_attachment_references --conversation-id <conversation-uuid>
```

The plan is applicable only when every stale UUID maps to exactly one current
Attachment through `source_attachment_id` in the same Conversation. Missing or
ambiguous provenance is refused; filenames, ordering, and similar content are
never used as substitutes. After taking a current backup and reviewing the
reported identities and counts, apply only with the fresh token from that exact
dry run:

```bash
python -m scripts.repair_attachment_references \
  --conversation-id <conversation-uuid> \
  --apply \
  --confirm-token <fresh-confirmation-token>
```

Apply revalidates the token while locking the relevant message and attachment
rows. A valid repair creates a new current MessageVersion, preserves historical
versions, rebuilds attachment occurrences plus Search/TOC derivations, and
commits atomically. Run the read-only integrity report again afterward. Do not
run this command for an ambiguous plan; repair that data manually with source
evidence instead.

必须停止自动修复并转为人工核对的情况：

- 旧 UUID 没有同一 Conversation 内的 `source_attachment_id` 来源映射；
- 一个旧 UUID 对应多个候选 Attachment；
- 只能根据文件名、附件顺序、相似内容或历史显示位置猜测；
- 正文引用、RenderBlock 和 occurrence 的证据彼此冲突，无法确定哪个是当前真值。

人工核对不得直接覆盖当前版本。先保留当前数据库与 asset-storage 备份，再用可验证
的源对话/导出证据确定映射；通过正常编辑或专用、可审计的修复流程生成新
MessageVersion。完成后再次运行只读报告，并在 Reader、源码、Files、Viewer、Search
和 TOC 中核验。没有唯一证据时保持 `NOT VERIFIED`，不要为了消除报告项而猜测。
