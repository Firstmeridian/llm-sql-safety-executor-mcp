# v3.8.3 SQLite 授权回调兼容性补修（2026-11-28）

基于 `631e0a57b64ee9df4193d2f8c7085e6c451cf5f9`。在相同的 SQLite 3.53.1 运行时，父提交 `d26c439` 和 Apps 提交 `631e0a57` 均复现云端的 45 项误拒。补修让授权器在有目录证据时识别新版带 schema 的补充计数回调，并继续按既有策略审查实际数据读取。

## 云端失败与提交对照

`tests-and-wheel` 和 `release-contracts` 均通过前端构建及 24 个 Chromium 场景。两个流程随后在 `fast` 阶段得到相同的 **4161 通过、45 失败、4 跳过**。32 项失败属于授权视图的读取场景，13 项属于受管 `EXPLAIN` 的触发器或 CTE 场景。两次发布报告均为 `release_ready=false`，后续 SQLite 和 MySQL 验收矩阵处于 `not_run`。以下本地对照仅选取两次云端共同失败的 45 个 pytest 用例 ID。[tests-and-wheel](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/actions/runs/46152705492) · [release-contracts](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/actions/runs/46152705535)

| Git 快照 | CPython 3.12.3 / SQLite 3.45.1 | CPython 3.12.14 / SQLite 3.53.1 |
| --- | --- | --- |
| `d26c439`（父提交） | 45 通过 | 45 失败 |
| `631e0a57`（Apps 提交） | 45 通过 | 45 失败 |

两组源码使用 `git archive` 分别展开到隔离目录。新版解释器按 `uv` 0.12.19 的下载清单取得 CPython 独立构建 `20260924`，归档 SHA-256 为 `269b2c99e4db15b242bf01832f4fea1e8f1a664f273cff519393f296e9820b41`。内嵌 SQLite 源码身份为 `2026-05-05 10:34:17 c88b22011a54b4f6fbd149e9f8e4de77658ce58143a1af0e3785e4e6475127e9`，`PRAGMA compile_options` 的集合与 CI 指纹一致。对照复用本机测试依赖，核对 SQLGlot 30.22.0、pytest 9.1.1、FastMCP 4.0.10 和 SQLAlchemy 2.1.1 均与 CI 指纹一致。结果将失败归属于 Apps 提交之前已存在的 SQLite 运行时兼容性问题。[uv 下载清单](https://raw.githubusercontent.com/astral-sh/uv/0.12.19/crates/uv-python/download-metadata.json) · [SQLite 3.53.1 发布记录](https://sqlite.org/releaselog/3_53_1.html)

## 回调差异与修复

用独立内存 SQLite 对照授权回调。视图 `COUNT(*)` 和 CTE 中的视图计数都先看到带视图来源的真实列读取，随后收到一个列名为空的补充读取。SQLite 3.45.1 的补充读取中，数据库字段为 `None`，SQLite 3.53.1 则填入 `main`。触发器 `EXPLAIN` 的补充读取也有相同变化，来源字段保持触发器名，两版原生执行计划均为 27 行。SQLite 的文档及源码将该回调的空列名用于未提取实际列值的表，同时说明它可能与真实的空列名重合。[SQLite authorizer 文档](https://sqlite.org/c3ref/set_authorizer.html) · [3.45.1 源码](https://github.com/sqlite/sqlite/blob/version-3.45.1/src/select.c#L7336-L7338) · [3.53.1 源码](https://github.com/sqlite/sqlite/blob/version-3.53.1/src/select.c#L7662-L7672)

| 要点 | 本轮行为 |
| --- | --- |
| 识别和权限 | 保留无 schema 回调原有证明。带 schema 且常规授权尚未通过的空列回调，须符合计数来源条件，并命中当前语句已解析且唯一的完整关系绑定及已授权的视图依赖。直接读底表、访问不同 schema 的同名对象及未知来源仍按既有授权决策。 |
| 目录证据 | 首次遇到候选回调先拒绝编译。在回调退出后，用固定目录查询核对关系身份、类型和列元数据，再确认该关系没有实际空名列。证据缺失或有歧义时继续拒绝。存在真实空名列的关系仍可走已有的明确授权路径，其带 schema 的补充计数回调可能保持拒绝。 |
| 重试边界 | 仅在候选计数回调引发 `SQLITE_AUTH` 编译错误时重试原语句和原绑定。列目录核对、重新编译及取行使用同一个 SQLite 读快照，操作结束后释放。目录探查、计划证明和计数证明共享既有预算与截止时间。函数求值与后续取行错误不会触发这项重试。 |
| 多版本行为 | 按回调形态和当前语句的已验证对象决定，兼容性路径无需检测或固定 SQLite 版本号。 |

实现见 [SQLite 授权器](../../../src/sql_safety_executor/database/authorizer.py) 和 [SQLite 适配器](../../../src/sql_safety_executor/database/sqlite.py)。

## 修复后验证

使用上述 CPython 3.12.14 / SQLite 3.53.1，读快照修订前的定点回归 **64 通过**，覆盖云端原失败的 45 项及 SQLite 计数授权组。新增断言验证同名临时表、直接底表读取、未知来源和真实空名列的拒绝路径，并检查函数求值失败后不会重试已开始求值的语句。读快照修订加入事务范围及释放验证，SQLite 3.45.1 的计数授权测试 **20 通过**。[SQLite 计数授权回归](../../../tests/test_sqlite_cte_count_v382.py)

最终 wheel 的独立 WAL 夹具在列目录核验后、查询重新编译前，从另一个连接新增真实空名列并插入数据。当前计数仍读取原快照的一行。下一次计数看见新目录后因回调歧义被拒绝。另一个双版本夹具确认，通过已授权视图可读出真实空名列的值。

### 最终安装版完整发布矩阵

正常安装的 wheel 在本地 CPython 3.12.14／SQLite 3.53.1 上通过全部 **7 个发布阶段**，报告为 `release_ready=true`。与原云端 `release-contracts` 指纹核对，Python、SQLite 编译选项及 81 个 Python 分发包的名称与版本一致。MySQL 使用独立环回实例 MySQL 8.0.46。验收后核对没有遗留临时 schema，关闭实例，移除数据目录和临时凭据。[验收清单](evidence/sqlite_runtime_compat_20261128/manifest.json)

| 范围 | 结果 |
| --- | --- |
| 完整 Python 回归 | **4211 通过、0 失败、4 跳过**。原云端失败的 45 项全部通过。4 项可选 MySQL 测试随后在实库阶段显式运行并通过。 |
| SQLite 发布矩阵 | 语义 130 条记录、读边界 74 条记录、写路径 216 次调用，均通过。 |
| MySQL 发布矩阵 | 写入与故障、提交结果未知、读取三项均通过，分别覆盖 36、12、128 次客户端调用。 |
| Apps 与打包 | Chromium **24/24**，包外 stdio 双协议与 Apps 双态通过，Pyright 零错误、零警告。86 个运行文件与源码和安装包逐字节一致。和 `631e0a57` 对应 wheel 比较，仅 SQLite 授权器与适配器两个运行文件改变。 |

读快照加入前的首次本地发布运行已中止，未计入最终矩阵。当前结果归本地修订后的 wheel。GitHub Actions 的两条失败记录仍对应原提交，新修订尚无云端运行记录。归档 wheel 和原始日志位于 `local_archive/v383_review/sqlite_runtime_compat_20261128/`。
