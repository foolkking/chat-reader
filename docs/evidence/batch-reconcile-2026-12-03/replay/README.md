# 在隔离 Reader 上复现

不需要个人 ChatGPT 登录，不连接生产。该 Windows 测试从真实扩展按钮开始，不能替代现场测试 ChatGPT 网页采集。`lab_api.py` 只是包裹正式 FastAPI：收到指定标记时让**一次 GET** 返回 503，记录 POST 次数；不伪造预览、写入、绑定或 worker 回执。

1. 检出 Reader `b0d8c7baa0ea555f1bb79defa1431412c9aa9ca3`，安装 API 的测试依赖和 Alembic；准备 PostgreSQL 17、Node 24、Edge 和项目 Playwright。检出插件 `a9e06764e698a1f05473a59f80bd55889d55f457` 和 `6a6929eca8d1e2d78817dfee3477f972ac7bb446`。分别在两次插件检出中运行 `node scripts/package-reader.cjs http://127.0.0.1:18792 <新目录> --zip`；不要把为测试绑定到 loopback 的包安装为正式桌面版。
2. 在当前 PowerShell 进程设置下表变量为绝对路径（不改机器环境）。`TEMP` 和 `TMP` 同为 `REPLAY_TEMP`。安装测试依赖时使用项目规定的临时目录。确保本机回环端口 18791、18792 未被占用；脚本会拒绝复用既有服务。

| 变量 | 含义 |
| --- | --- |
| `REPLAY_TEMP` | `E:\chat-reader-temp` 或桌面 `wkkk` 下的独立任务目录，不是根目录 |
| `REPLAY_READER` | Reader 检出目录 |
| `REPLAY_OLD`、`REPLAY_NEW` | 对应版本已解包的 loopback 扩展目录（内有 `manifest.json`） |
| `REPLAY_PG` | PostgreSQL 的 `bin` 目录 |
| `REPLAY_NODE`、`REPLAY_EDGE` | Node 24、Edge 可执行文件 |
| `REPLAY_PLAYWRIGHT` | 已安装的 `@playwright/test` 模块目录 |

3. 在本目录运行 `python -B -u isolated.py`；它生成随机的隔离凭据、初始化独立 PG、运行正式迁移、创建测试账号、启动正式 API/worker。Edge 使用新建的专用配置目录。服务器、worker 和 PostgreSQL 在结束时停止，不读取生产数据或操作桌面 Chrome。
4. 检查返回码 `0` 和新 `accept-*` 子目录的 `result.json`、`before.png`、`after.png`、`browser.log`。应同时看到 5 个原请求复用、0 次重新上传、4 次提交并分别核对最终绑定、跳过 1 条、下一次为 `appended`。另外须有 `separate_copy`、跳过实时分享、独立新建与 `unchanged`。同一批的 synthetic POST 台账只用于计数；共享证据不包括账号、运行凭据、原始请求标识或浏览器配置。
