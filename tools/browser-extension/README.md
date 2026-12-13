# Chat Reader 浏览器插件

Reader 的插件模块，源自 `c42f68003d5f6d7f6e1ac6c294395b7d32240b9d` 的已跟踪代码、依赖锁和测试。`reader/` 是 Reader 客户端，`extension/` 包含复用的导出器及其回归所需的资源。打包器只选定清单成员。保留原 MIT 许可、第三方声明与上游导出器隐私说明；Reader 的授权和导入见[客户端合同](../../docs/system/BROWSER_EXTENSION.md)。不提交个人样本、浏览器配置、实例 ZIP 或桌面安装目录。

使用 Node 24，在此目录运行 `npm ci --ignore-scripts --no-audit --no-fund`、`npm test` 和 `python tests/reader_release_test.py -v`。本地临时目录遵循根目录 AGENTS.md。每次构建指定未占用的新输出目录：`node scripts/package-reader.cjs https://reader.example.test <新目录> --zip`。产物是中性模板，不是面向用户的安装包。

版本来自 `scripts/package-reader.cjs` 中的 manifest，不是上游 npm 的版本。仅从测试通过的提交发布 `reader-v<版本>`，不改程序 Latest。见[单仓库发布流程](../../docs/system/EXTENSION_DISTRIBUTION.md)。
