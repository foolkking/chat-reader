# 核心数据差分备份（0074，生产未启用）

此功能由独立的宿主进程执行，未配置时默认关闭。配置文件中的 `destination` 决定存放位置。网页切换程序和回滚版本都不触发备份或恢复。跨实例迁移请使用[个人或系统 `.cr`](DATA_ARCHIVE_CONTRACT.md#current-cr)。
旧版完整快照不可就地转换；切换前把原验证集复制到独立盘并校验，旧恢复点必须保留至新演练成功。

## 数据范围和切换

- 以 deploy/core_backup/capture.py 的 CORE、EXCLUDED、OMIT、OBJECTS 为精确清单。未知表、schema 漂移、publication 变化、复制槽丢失均拒绝继续。保留业务记录、认证哈希、偏好及 Reader headings/render blocks；搜索索引从恢复库重建。排除临时认证、导入运行状态、任务、日志及导出/离线制品。仅保存核心引用的本地附件、Skill、Context 文件；其他对象后端未获验证，拒绝备份。
- 首次一致性快照与持久 pgoutput 槽对齐；随后按事务顺序读取到新的快照截点，记录起止 LSN、schema、引用清单。4 MiB 加密内容块复用，旧对象不重新上传。清单发布并读回后才确认 LSN。失败不跨越丢失段；必须检查槽和最后恢复点，缺段需用新命名空间重新建基线，严禁强行推进旧槽。
- PostgreSQL 16+ 需配置 wal_level=logical、容纳持久和临时槽及发送进程，规划有限 max_slot_wal_keep_size，按每日 WAL 峰值和可用磁盘核算；维护窗口重启后确认生效。监控槽滞后、保留 WAL、目标容量、心跳及最近成功时间。停止服务不自动删除槽，停用时由 DBA 核实归属后处理，长时间不消费可能撑满磁盘。
- 仅宿主维护身份可创建 publication、使用复制槽、读取快照及连接独立演练库。Web 身份只需 chat_reader_backup schema 的 USAGE、control 表的 SELECT 和 UPDATE(requested)。该表由宿主创建，位于 public 之外。不要将复制权限、密钥或目标挂载授予 Web 容器。

## 宿主启动

使用当前仓库根目录，Linux x86_64 Python 3.11 环境先安装 API 锁定运行依赖（含 psycopg、cffi、SQLAlchemy、Alembic），再运行
`python -m pip install --no-deps --require-hashes -r deploy/core_backup/requirements.lock`。
配置与 32 字节随机二进制密钥分别由运行用户持有，权限 0600，均在目标和对象树外；独立离线托管密钥，丢失后不可恢复。数据库认证走受保护的 libpq 配置，不把秘密写进仓库或命令行。示例：

```toml
enabled = false
name = "reader_core"
database = "service=reader_backup"
assets = "/srv/reader/assets"
destination = "/srv/reader/backup"
key_file = "/etc/reader/backup.key"
timezone = "Asia/Shanghai"
time = "03:00"
r2 = false
capacity = 0
```

目标与对象根必须是现存、不重叠、无符号链接的绝对路径。按部署时区设置 timezone（省略使用 TZ 或 UTC）。
在进程管理器中以低 CPU/IO 优先级执行 `python -m deploy.core_backup --config /etc/reader/backup.toml serve`，异常退出重启。
每日到点或当日错过后补跑一次；请求按单行锁合并。管理员「运行状态」可查看和手动触发，不提供恢复或删除。
命令末尾换为 run 可立即执行一次，compact 仅供维护时压缩变更链，按主键排序生成新基线并复用相同块，不是定时全量归档。

<a id="r2-admission"></a>
## R2 整批容量检查

**2026-12-29 生产核对。** 只读目标已有两个旧备份，合计 9,438,955,520 字节。按 10,000,000,000 字节上限计算，剩余 561,044,480 字节。只读抽查前 416 个不同的引用附件，按实际顺序打成 4 MiB 块并去重，仅已完成的 189 个块按压缩和认证加密开销计算就需 784,642,716 字节，尚未计入其他附件、数据库和清单。现有 `r2-upload` 只支持不可变上传。未向目标上传或删除文件，未重启 PostgreSQL，仍为 `wal_level=replica`，复制槽为零。0072 加密归档已重新验哈希，不能恢复其后新增的数据。

启用前须准备足够的独立过渡空间及异地密钥托管，验证新基线并完成隔离恢复，之后才可用受控工具回收旧备份。若目标保持 10 GB 且没有经过授权的回收通道，需先增加目标容量或明确指定新的备份目标。不得用保留 WAL 代替可用恢复点。

`r2 = true` 时，宿主进程先在私有临时目录中暂存本次缺少的加密块。`TMPDIR` 应指向单独的本机磁盘目录，避开对象树、备份目标和内存盘，首轮需能容纳新增密文。每个块只暂存一份。上传前重新读取目标全部用量，核算所有待上传密文和带大小索引的加密清单。空间不足时不开始上传，清除本次暂存，不推进已有槽。首次快照在发布前失败时，仅释放本轮创建且仍处在原截点的槽。

每次调用 `r2-upload` 前再检查可用空间，读回验证成功后才发布清单。上传中途断网或其他写入占用空间，可能留下未发布的内容块。重试会核对并复用同名块。当前恢复点发生变化时拒绝覆盖。此检查不授予远端删除权限。

## 验证与回收

- 恢复在独立主机、相同 schema 代码、隔离 PostgreSQL 和空的演练父目录执行。命令末尾换为
  `restore --directory /srv/reader/drills --admin-url postgresql://127.0.0.1/postgres`。
  只创建新的随机库和资产目录，复核事务链、外键、对象及搜索重建；成功才写 verified.json。另做业务抽查，旧演练库与目录由操作者逐项核对后处理。
- 对同一最新恢复点用 `gc-plan --receipt /absolute/path/verified.json` 列出仅属该命名空间的旧清单和无引用块；本地文件系统经批准后才可使用 gc-local。拒绝过期、伪造回执或校验失败的恢复点。备份目录必须独占；不能跨实例共享同一前缀。
- 当前 R2 必须设置 r2=true，先检查只读挂载及 ls -lah /mnt/r2。只通过 r2-upload /root/<file> 上传，按现有所有文件加本次密文字节核算，合计最多 10,000,000,000 字节。容量不明或不足则停止，禁止直接写或删挂载。R2 只生成 GC 计划，需经授权的独立删除工具复核后执行；未演练不得回收。当前程序不自动迁移旧 R2、切换生产或启用生产 GC。
