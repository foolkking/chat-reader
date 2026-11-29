# 854 条消息的跨对话合并：生产故障、修复及验收

**生产，只读；2026-11-29，北京时间。** `king` 上 API、Web 和 worker 的 OCI revision 均为 `0ffab119f8f1ac3ae83a66277200af991db96b0c`（v0.1.14）。这不是文件追加，也不是阅读页内的同角色消息整理。

| 证据 | 观测 |
|---|---|
| Nginx / PostgreSQL | 22:25:28 `POST /api/conversations/merge` 返回 202；22:35:22 worker 开始，只有一次尝试。 |
| 最后业务进度 | 22:36:46；854/854、88%。此提交里 88% 在 `copy_conversation_history` 进入 `rebuild_search_documents_for_conversation` 时发布，98% 才是发布结果。 |
| 结束 | 22:42:23 `failed / TASK_STALLED`，距最后业务进度 5 分 37 秒。没有目标回执；两个来源仍 active、未删除，分别有 760、94 条消息。该时间段两个来源都没有合并发布事件。 |
| 规模 | 两个来源原有 4,929、785 条搜索记录，共 3,005 条目录标题。只查聚合计数，没有导出生产正文。 |

旧代码在整个搜索阶段不报告批次进度，写入文档后又对同一目标所有记录执行 `UPDATE ... to_tsvector(...)`。看门狗观察不到这段工作的推进。没有当时的逐语句跟踪，不能断言最后五分钟全部耗在某一条 SQL、磁盘锁或网络上。

**修复。** 普通索引文档随插入计算 PostgreSQL 向量；批次受 48 行和 256 Ki 个字符预算约束（不截断单个文档）。标注单条更新，个人笔记与描述保持独立索引。合并分开报告消息复制数和真实写入的搜索文档数，不捏造分母。工作事务仍然只有一次提交；取消栅栏、租约和失活时限不变。没有重置或代替用户重试生产任务。

**可复查的自动化：** `apps/api/tests/test_merge_search_publication_postgres.py` 使用迁移到 head 的一次性 PostgreSQL 数据库，合并 760+94 条合成消息、3,005 个标题和 1,853 个代码项。核验首尾命中、5,713 个向量、独立连接可见的批次进度、目标在提交前不可见、最终 committed 回执及取消后的回滚。两份来源不变。不是生产资料的回放，也不据此预测生产耗时。

在 v0.1.14 的初版 854 条合成回归中检出了旧的整对话 SQL；中途索引取消的测试也失败。原版在本地快速磁盘上能跑完，未声称当地重现了生产的五分钟超时。修复过程中保留过三次红灯：归档调用了已移除的旧刷新函数；归档字节预算测试的写入边界被绕开；一项 PG 测试的引导数据库起初没有迁移。分别修复调用链、统一批量写入入口、使用独立且迁移到 head 的引导库；没有放宽测试或跳过失败用例。

复跑：使用隔离的本机 `DATABASE_URL`，设置 `SETTINGS_POSTGRES_INTEGRATION=1`、`POSTGRES_EXPORT_INTEGRATION=1`、任务专用 `TEMP/TMP`，在 `apps/api` 执行 `python -m alembic upgrade head`，再执行 `python -m pytest tests/test_merge_search_publication_postgres.py tests/test_merge_admission_postgres.py tests/test_derived_rebuild_delete_postgres.py tests/test_search_correctness_postgres.py tests/test_cr_archive_postgres.py tests/test_search_memory_bounds_postgres.py -q`。不要将测试指向生产数据库。

**发布边界。** 23:25 的生产只读容量门禁：完整回滚数据备份单项下界 7,858,560 KiB，可用 4,940,612 KiB，尚差 2,917,948 KiB（未含分发包和镜像空间）；program-only 未启用。此次检查未进入维护模式、未删除备份、未切换服务。Git 分支、CI、签名制品、生产运行版本与真实任务回执须分别核验。
