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

读快照加入前的首次本地发布运行已中止，未计入最终矩阵。上述结果归本地修订后的 wheel。本地清单封存时，GitHub Actions 的两条失败记录对应原提交，新修订尚无云端运行记录。归档 wheel 和原始日志位于 `local_archive/v383_review/sqlite_runtime_compat_20261128/`。

### 提交后的 GitHub Actions 复验（2026-11-28）

推送 `da756c0` 后，两条工作流均通过。云端发布矩阵 **7/7**，`release_ready=true`。CPython 3.12.14／SQLite 3.53.1 的 Python 回归为 4211 通过、0 失败、4 跳过，逐项核对 JUnit 确认原失败的 45 项全部通过。跳过的 4 项可选 MySQL 测试在随后的独立实库阶段全部通过。[tests-and-wheel](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/actions/runs/46158056235) · [release-contracts](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/actions/runs/46158056237)

<a id="virtual-view-count-followup"></a>

### 后续复查：仅授权视图时的虚表计数误拒（2026-11-28）

在隔离 SQLite 夹具中，只授予视图读取权限。固定数据、视图定义和授权，对照 SQLite 3.45.1 上的 `da756c0` 源码与 3.53.1 上的最终 wheel。两版读取视图的实际列均与原生 SQLite 一致。计数结果如下。

| 视图的数据来源 | 原生 `COUNT(*)`（两版） | 受管计数 3.45.1 | 受管计数 3.53.1 |
| --- | --- | --- | --- |
| 普通表 | 2 | 2 | 2 |
| `json_each('[1,2]')` | 2 | 2 | `table_access_denied` |
| `json_tree('[1,2]')`（含数组根节点） | 3 | 3 | `table_access_denied` |
| 含两行的 FTS5 表 | 2 | 2 | `table_access_denied` |

对这三个虚表来源的视图执行 `SELECT 1 FROM 视图` 也出现同一版本差异。另用两行的 `json_each` 视图经进程内 MCP 客户端复验，`query` 计数、`execute_query_skill` 和 `get_table_summary(exact_count=true)` 在 3.45.1 上均返回 2，在 3.53.1 上均返回 `table_access_denied`。

已有 JSON 视图用例验证读取实际列，FTS5 计数用例直接授权 FTS5 表，本次新增的视图计数用例使用普通底表。这些用例都能通过，同时遗漏“只授权虚表之上的视图且查询不取列值”的组合。带 schema 的补充回调只查普通视图依赖，内置 JSON 模块另行登记。FTS5 虽能命中视图依赖，其目录类型 `virtual` 仍被后续的 `table`／`view` 检查排除。[虚表读取测试](../../../tests/test_sqlite_virtual_reads_v382.py) · [视图计数测试](../../../tests/test_sqlite_cte_count_v382.py) · [授权器](../../../src/sql_safety_executor/database/authorizer.py)

截至此次复查，虚表视图计数误拒仍开放。关闭条件是在 3.53.1 上用新增用例复现修复前的失败，补修后在两个运行时验证上述视图的列读取与计数均匹配原生结果，并确认直接读取未获授权的物理底表仍被拒绝。后续补修结果按实际提交和运行记录追加。[SQLite 授权兼容性回归约定](../../../scripts/validation/README.md#sqlite-authorizer-compatibility)

<a id="virtual-view-count-fix"></a>

### 虚表视图计数补修（2026-11-29）

新增回归在 `da756c0` 的正常安装 wheel 上复现四项失败。除主库的 `json_each`、`json_tree`、FTS5 外，附加库中的持久 JSON 视图也会误拒。其普通模块列回调带 `main`，新版补充空列回调却可能带视图所在的 `aux`。普通表和临时 JSON 视图两项对照在原 wheel 上通过。之前带 `WHERE type='integer'` 的 JSON 用例会读取实际列，未覆盖这个回调形态。

补修沿用原有来源条件、唯一关系绑定和读快照。内置 JSON 的计数证明使用已登记的模块依赖，核对回调 schema 和模块 schema 均无同名存储对象，再检查 `table_xinfo`。附加库映射只用于补充计数，普通列仍匹配原始模块授权边。FTS5 只有精确匹配已经验证的 FTS5 根对象时才允许进入 `virtual` 分支，列目录仍须排除真实空名列。[授权器](../../../src/sql_safety_executor/database/authorizer.py)

SQLite 3.45.1 和 3.53.1 上的虚表、附加库及相邻读取回归均为 **213 项通过**。新增 MCP 用例只授予视图权限，对照原生数据验证列投影、`SELECT 1`、`COUNT(*)`、Query Skill 和精确表计数。直接读取未授权底表、FTS5 表或其影子表继续被拒绝。守卫用例另外覆盖真实空名 FTS5 列、未知 RTree 模块和同名临时实体表。[MCP 回归](../../../tests/test_sqlite_virtual_reads_v382.py) · [授权边界回归](../../../tests/test_sqlite_cte_count_v382.py)

同一份新 wheel 在 SQLite 3.45.1 的正常安装环境通过所选 **6 项**视图用例。在 SQLite 3.53.1 上用正常安装 wheel 经包外真实 stdio 复验同一个两行 JSON 视图。`auto` 与 `legacy` 模式下，`query`、Query Skill 及精确表计数均返回 2。包外安装验证还通过了双协议及 Apps 双态，类型检查为零错误、零警告。

SQLite 3.53.1 的正常安装 wheel 本地发布矩阵 **7/7 通过**。Python 回归 **4219 通过、0 失败、4 跳过**，原云端失败的 45 项仍全部通过。4 项可选 MySQL 用例在独立 MySQL 8.0.46 实库阶段 4/4 通过。临时 schema、实例、数据目录和凭据均已清理。新 wheel 的 86 个运行文件与源码、安装内容一致。相对 `da756c0` 的已验 wheel，运行时文件差异集中在 SQLite 授权器。该补修目前位于工作区，云端结果仍按各自提交归属。[本次验收清单](evidence/sqlite_virtual_view_count_20261129/manifest.json)

<a id="nested-union-view-count-fix"></a>

### 嵌套 UNION ALL 视图补充读取误拒（2026-11-29）

维护者确认 WAL-reset 盘点和上节的 JSON／FTS5 视图计数事项可关闭。嵌套视图误拒作为独立 P2 跟踪。复现仅授予外层五行视图 `report`，允许 UNION。外层用 `UNION ALL` 合并两个内层视图。两版 SQLite 上，原生 `COUNT(*)`、`COUNT(1)`、`SUM(1)` 都返回 5。上节修订后的 wheel 能执行本夹具的 `COUNT(*)` 和精确表计数，`COUNT(1)` 及 `SUM(1)` 仍返回 `table_access_denied`。底层全为普通表时，`da756c0` 的已安装 wheel 在 3.53.1 上也复现这组差异。更深的带 CTE 变体还能在只投影常量时触发误拒。

SQLite 记录了正常的内层列读取，也为未提取列值的关系发出空列名的补充 READ。该计划将部分补充 READ 归到外层 `report`，3.45.1 的 schema 缺失，3.53.1 报 `main`。授权器原先仅按同名来源的直接依赖匹配。补修从当前语句已核验的来源视图出发，沿目录中的准确关系身份与已分析的依赖逐层匹配，包括视图内部 CTE 所属的依赖。两种 schema 形态都要在同一读快照中核验列目录，排除真实空名列。普通列仍要求原授权，未授权对象、无关分支、同名对象和来源有歧义的候选仍受既有规则约束。触发器里的同类情况只涉及受管、非执行的 DML `EXPLAIN`，仍先验证触发器显式使用的关系。[SQLite 授权回调](https://sqlite.org/c3ref/set_authorizer.html) · [授权器](../../../src/sql_safety_executor/database/authorizer.py)

回归从 MCP `query`、Query Skill 和精确表计数验证普通表、`json_each`、`json_tree` 与已验证的 FTS5 来源。扩展原生对照还覆盖 `AVG(1)`、`COUNT(DISTINCT 1)`、`COUNT(NULL)`、常量分组及 CTE 包装。两个运行时各 216 个独立探查案例在补修前各有 60 项与原生不符，补修后全部匹配。附加的主库、临时库和附加库矩阵各复查 900 项，每版各恢复 260 项，原先通过的用例保持通过。真实空名列和重名 CTE 在回调中无法确定身份时继续按既有策略拒绝。[MCP 回归](../../../tests/test_sqlite_virtual_reads_v382.py) · [授权边界回归](../../../tests/test_sqlite_cte_count_v382.py) · [触发器回归](../../../tests/test_sqlite_trigger_cte_v382.py)

同一份安装 wheel 在 3.45.1 和 3.53.1 上各通过 271 项相邻回归。另经包外 `auto`／`legacy` stdio 验证，两版的三个聚合、Query Skill 和精确表计数均返回 5，混入直接底表读取仍返回 `table_access_denied`。包外安装的双协议、Apps 双态和 Pyright 检查均通过。

本批安装 wheel 在 Python 3.12.14／SQLite 3.53.1 上通过全部 **7 个本地发布阶段**。完整 Python 回归为 **4231 通过、0 失败、4 跳过**，原云端失败的 45 项本地复验全部通过。4 项可选 MySQL 用例在独立 MySQL 8.0.46 阶段全部通过，临时 schema、进程、数据目录和凭据已清理。包内 86 个运行文件与源码、安装内容一致，相对上节的 wheel 仅 SQLite 授权器有运行时差异。本批改动位于工作区，云端结果仍归各自提交。[本批验收清单](evidence/sqlite_nested_union_view_20261129/manifest.json)

<a id="sqlite-count-source-open"></a>

#### 同类误拒的复现与修复状态

| 场景 | 基线复现与授权边界 | 状态 |
| --- | --- | --- |
| 同一个存储视图内，CTE `x` 从 CTE `q` 读取并计算 `COUNT(1)`，`q` 从内层视图读取 | 仅授权外层时，两版均报 `table_access_denied`。带 UNION 和去掉 UNION 的简化案例原生分别返回 4 和 2。SQLite 将补充空列读取归到 `x`，需要核验实际的词法引用。 | `3e43f4e` 双版本专项通过。[跨 CTE 补修](#sqlite-stored-cte-count-fix) |
| 只授权一个从 `main.sqlite_schema` 读取 `name` 的无过滤视图 | 两版都能读出 `approved` 和 `orders`。原生 `COUNT(*)`、`COUNT(1)`、`SUM(1)` 均为 2。受管查询在 3.45.1 返回 2，在 3.53.1 误报 `table_access_denied`。已有带 `WHERE type='table'` 的用例会读取过滤列。 | 工作区候选通过双版本专项。[目录视图补修](#sqlite-unfiltered-catalog-count-fix) |
| SQLite 3.45.1 的非执行触发器 `EXPLAIN`，触发器从已授权 JSON 视图读取 `COUNT(*)` | `json_each` 和无列过滤的 `json_tree` 均报 `view_scope_unresolved`。该回调无 schema，来源为触发器。3.53.1 的带 schema 回调通过。普通表、FTS5 和直接在触发器中调用 JSON 模块的对照通过。 | 合并工作区候选通过双版本专项。[触发器计划补修](#sqlite-trigger-json-view-count-fix) |

<a id="sqlite-persistent-denial-audit"></a>

#### 持续拒绝样本审计（2026-11-29）

对上文的 900 个用例固定夹具和外层视图授权，使用同一份安装 wheel 在两个 SQLite 版本上逐项核对。下表按首个拒绝原因计数，每个用例在每版只计一次。[本批 wheel 清单](evidence/sqlite_nested_union_view_20261129/manifest.json)

| 受管结果及授权预期 | SQLite 3.45.1 | SQLite 3.53.1 |
| --- | ---: | ---: |
| 按授权应允许，返回行与原生 SQLite 一致 | 642 | 610 |
| 查询层与存储视图内的 CTE 同名，按来源歧义限制拒绝 | 120 | 120 |
| 底表含真实空名列，按列身份歧义限制拒绝 | 138 | 170 |

两版共同拒绝 258 项，仅 3.53.1 拒绝的 32 项均为有真实空名列时的 `COUNT(*)`。将同名的查询层 CTE 改名后，两版各恢复 90 项，其余 30 项仍触发空名列限制。对表中最后一组使用相同数据、没有空名列的配对夹具，两版分别恢复 138 项和 170 项。未授权物理依赖、无关视图分支和真实空名列另有边界对照，两版各 6 项通过。

这 900 项中的拒绝均符合已记录的两项歧义限制。上表未涵盖的三个独立误拒均已补修并通过专项，证据分别列于[逐项清单](#sqlite-count-source-open)。[歧义处理约定](../../security/DESIGN_RISK_REGISTER_ZH.md) · [复查方法](../../../scripts/validation/README.md#sqlite-authorizer-compatibility)

### 三项来源与目录误拒的分步补修（2026-11-29）

`9330a43` 封存上述两批视图计数补修及其验收记录。以该提交对应的正常安装 wheel 为比较基线。版本仍为 v3.8.3，SQLite 最低版本保持现行要求。

三项误拒有同一根因。配置已授权外层视图，但 SQLite 编译查询时会报告视图内部的读取。只计数而不提取列值时，`SQLITE_READ` 的列名为空字符串，部分计划在 3.45.1 上还会省略 schema。应用授权器需要从回调来源和同一读快照中的目录信息确认这次读取属于已授权视图。旧实现在三个场景中分别漏掉了 CTE 之间的引用、同一目录的别名，以及触发器经已授权视图到 JSON 模块的路径。[SQLite 授权回调](https://sqlite.org/c3ref/set_authorizer.html)

MySQL 路径由 MCP 检查外层 SQL 的语句类型与配置授权，再交给服务器执行。读取视图时，MySQL 核验调用者对视图的权限，并依照视图的 `SQL SECURITY DEFINER` 或 `INVOKER` 核验底层对象权限。服务器在展开视图时掌握这些对象的身份，MCP 无需从编译期空列回调还原底层依赖，因此避开了上述三项误拒的成因。[公共读取入口](../../../src/sql_safety_executor/core/queries.py) · [MySQL 适配器](../../../src/sql_safety_executor/database/mysql.py) · [MySQL 存储对象访问控制](https://dev.mysql.com/doc/refman/8.0/en/stored-objects-security.html)

<a id="sqlite-stored-cte-count-fix"></a>

#### 1. 存储视图内跨 CTE 聚合

在 3.45.1 和 3.53.1 的基线 wheel 中，仅授权外层视图时，简单和 `UNION ALL` 夹具通过 MCP `query` 均误报 `table_access_denied`。修订从已有 SQL 分析保留存储视图内实际发生的词法引用，将补充回调的 CTE 来源绑定到唯一的所属视图和声明，并沿 `x → q → 内层视图` 核验依赖。每种来源仍使用同一读快照的列目录证明。

修后两版的 `query` 和 Query Skill 读取外层视图结果列，分别返回 **2／4**，与原生一致。实际空名列、同名来源、同视图内无关兄弟 CTE 和未获授权的底表仍受原授权边界约束。已有 900 项矩阵逐例结果与基线一致。结果归属 `3e43f4e`。[专项回归](../../../tests/test_sqlite_cte_count_v382.py)

<a id="sqlite-unfiltered-catalog-count-fix"></a>

#### 2. 仅授权无过滤系统目录视图

以 `3e43f4e` 对应的安装 wheel 为修前基线。主库夹具只授权 `approved`，视图从 `main.sqlite_schema` 读取 `name`。两版的原生列查询均读出 `approved` 和 `orders`，三个原生聚合均返回 2。3.53.1 的补充空列回调携带 `main.sqlite_schema`，但 `PRAGMA main.table_list('sqlite_schema')` 查不到该对象。使用历史名称 `sqlite_master` 查询可取得同一 schema 的实际目录记录。

工作区修订对已解析的内置目录别名使用相应 schema 的历史名称查询目录，核对返回的 schema、别名和对象类型，再沿用同一读快照中的列目录证明。普通读取仍按原授权核验。专项保留带 `WHERE type='table'` 的视图和直接授权目录的对照，并覆盖 TEMP、附加库、直接读取未授权目录及同一语句混入直接目录读取的拒绝结果。[授权器](../../../src/sql_safety_executor/database/authorizer.py) · [专项回归](../../../tests/test_external_read_review_v382.py)

同一份候选安装 wheel 在 CPython 3.12.3／SQLite 3.45.1 与 CPython 3.12.14／SQLite 3.53.1 各通过 **161 项**相关回归，包含每版 25 项目录专项。基线 wheel 的 86 个运行文件与 `3e43f4e` 一致。候选 wheel、工作区源码及两个安装环境的运行文件也逐字节一致，相对基线的运行时差异为 SQLite 授权器。

包外 stdio 使用相同两行数据和外层视图授权，`auto` 与 `legacy` 的结果一致。

| SQLite | 基线公共 `query` 与 Query Skill | 候选公共 `query` | 候选 Query Skill |
| --- | --- | --- | --- |
| 3.45.1 | 三个聚合均为 2，Query Skill 为 2 | `COUNT(*)`、`COUNT(1)`、`SUM(1)` 均为 2 | `COUNT(*)` 为 2 |
| 3.53.1 | 三个聚合和 Query Skill 均报 `table_access_denied` | `COUNT(*)`、`COUNT(1)`、`SUM(1)` 均为 2 | `COUNT(*)` 为 2 |

两个运行时的两种 stdio 模式均继续拒绝直接投影 `main.sqlite_schema` 和对 `main.sqlite_master` 直接计数。Pyright 零错误、零警告。候选 wheel 的 SHA-256 为 `51233d27c77ccdd8b6253ead0663e56a1a858352657ae7cbe0fa0bd1493e401a`，wheel、原始日志和 stdio 夹具归档于 `local_archive/v383_review/20261129_sqlite_unfiltered_catalog/`。

以上数据归属于第二项单独验收的 wheel。合并候选的证据归属见下文。

<a id="sqlite-trigger-json-view-count-fix"></a>

#### 3. 非执行触发器 EXPLAIN 读取 JSON 视图

使用第二项已验收的安装 wheel 固定修前结果。每个用例中触发器对明确授权的视图执行 `COUNT(*)`。两版共享相同的隔离数据、SQL 和授权，分别在同版本原生 SQLite、进程内 MCP `query` 和包外 stdio MCP `query` 比较 `EXPLAIN` 与 `EXPLAIN QUERY PLAN`。执行阶段只请求计划。每次调用前后从独立只读连接核对 `orders=[7]`、`audit_log=[23]` 和 `backing=[7,8]`，FTS5 对照另核对索引结果。[SQLite EXPLAIN 说明](https://sqlite.org/lang_explain.html)

| SQLite | 第二项 wheel | 合并候选 wheel |
| --- | --- | --- |
| 3.45.1（CPython 3.12.3） | 两种 JSON 视图的两种计划共 4 项均报 `view_scope_unresolved`。原生补充回调的 schema 为 `None`，来源为触发器。 | 4 项均与原生计划一致，原始数据保持一致。 |
| 3.53.1（CPython 3.12.14） | 4 项原本均与原生计划一致，补充回调携带 `main`。 | 4 项均与原生计划一致，原始数据保持一致。 |

3.45.1 的旧路径尝试在实体目录中解析无 schema 的 JSON 模块名。内置模块在目录里没有对应实体，而这次回调来源是触发器。补修从当前唯一可辨识的触发器出发，使用已分析并授权的显式视图引用及现有视图依赖图，核对能到达的内置 JSON 模块。各 schema 的同名目录对象检查仍适用。新的证明只用于本次触发器与模块匹配的无 schema 空列事件，沿用同一读快照的列目录核验。普通列、已有带 schema 路径及直接 JSON 模块读取沿用原规则。[授权器](../../../src/sql_safety_executor/database/authorizer.py)

普通表视图、FTS5 视图及触发器直接调用 `json_each`、`json_tree` 的 8 项进程内对照在两版均保持通过。已安装候选另覆盖未授权视图、无关触发器、同名来源、同名目录对象以及带列名的无 schema 回调的拒绝路径。两版的包外 stdio（`auto`）确认两种 JSON 视图的两种计划均通过。原生计划在本夹具上返回 33 行 `EXPLAIN` 字节码和 0 行 `EXPLAIN QUERY PLAN`。比较时将 `VOpen` 的进程内地址归一化，再与同版本原生结果逐行对照。[触发器回归](../../../tests/test_sqlite_trigger_cte_v382.py)

<a id="sqlite-count-sources-merged-validation"></a>

#### 第二、第三项合并候选验收

候选版本为 v3.8.3，产品 HEAD 为 `3e43f4e`，第二、第三项修订同时位于工作区。该批 wheel 的 SHA-256 为 `e61675c114e8834e03fe0be8fc85af261b069ccb22e9fe1df39b1d4d5fa04a21`。环境重启后重建得到相同散列，wheel 和复跑原始记录保存于 `local_archive/v383_review/20261129_sqlite_count_sources_final/`。

| 安装 wheel 运行时 | 三组专项与相邻回归 | 原 900 项逐例矩阵 |
| --- | --- | --- |
| CPython 3.12.3／SQLite 3.45.1 | 73 通过 | 642 项与原生结果一致，258 项按既有边界拒绝 |
| CPython 3.12.14／SQLite 3.53.1 | 73 通过 | 610 项与原生结果一致，290 项按既有边界拒绝 |

两版的 900 项逐条比对封存记录，除首行安装路径外，结果、拒绝码和回调记录完全一致。该批 wheel 复跑的无过滤目录视图包外 stdio，在两版的 `auto`／`legacy` 模式均通过公开 `query` 和 Query Skill，三个聚合与计数均返回 2，直接目录读取仍被拒绝。86 个运行文件与源码和两个安装环境逐字节一致。包外安装双协议与 Apps 双态检查通过，Pyright 核对 62 个源码文件，零错误、零警告。

CPython 3.12.14／SQLite 3.53.1 的本地完整发布矩阵 **7/7 通过**，`release_ready=true`。全量 Python 回归 **4268 通过、0 失败、4 跳过**，原云端失败的 45 项在本地逐项通过。4 项可选 MySQL 用例在独立 MySQL 8.0.46 阶段单独运行并全部通过。SQLite 的语义、读取与写入阶段分别覆盖 130、74、216 次调用。MySQL 的写入与故障、提交结果未知和读取阶段也全部通过。验后核对无遗留临时 schema，专用实例已停止，数据目录、套接字和临时凭据已移除。[合并候选验收清单](evidence/sqlite_count_sources_20261129/manifest.json)

两项修订由维护者统一提交。后续待核对该提交触发的 GitHub Actions 及实际部署结果。

<a id="sqlite-multi-schema-catalog-count-review"></a>

#### 跨 schema 目录视图的 COUNT(*) 补修

只授予目录视图读取权限时，上一批合并 wheel 在两版均可分别计数主库视图和附加库视图，也可聚合同一 schema 中的两个已授权视图。修前，`3e43f4e`、第二项 wheel 和上一批合并 wheel 均拒绝下表两种无需提取列值的跨 schema `COUNT(*)` 写法。

| 公共 `query` 和 SQLite 适配器 | 原生 SQLite | 修前 3.45.1 | 修前 3.53.1 | 修后两版 |
| --- | --- | --- | --- | --- |
| 两个标量子查询分别对 `main`、`aux` 的目录视图做 `COUNT(*)` | `(3, 2)` | `view_scope_unresolved` | `table_access_denied` | `(3, 2)` |
| 对两份已授权目录视图做 `CROSS JOIN` 后 `COUNT(*)` | `6` | `view_scope_unresolved` | `table_access_denied` | `6` |

在同一夹具中，两个标量子查询分别执行 `COUNT(name)`，两版在修前和修后都返回 `(3, 2)`。`COUNT(name)` 读取具名列且只计入非 NULL 值，`COUNT(*)` 计入所有行。

3.45.1 的补充回调两次均无 schema。3.53.1 分别报告 `main` 和 `aux`。补修对带 schema 的回调核验该 schema 中确切的内置目录对象。对无 schema 的空列回调，只有来源为空、属于非 DML 读取且每个候选都是已核验的视图目录依赖时，才请求目录证明。所有候选都须在同一个读快照中证明类型和列身份。未授权目录、视图及第三个 schema 的直接读取继续被拒绝，普通同名表继续遵循唯一绑定核验。[授权器](../../../src/sql_safety_executor/database/authorizer.py) · [双版本回归](../../../tests/test_external_read_review_v382.py)

同一份 v3.8.3 wheel 在 CPython 3.12.3／SQLite 3.45.1 和 CPython 3.12.14／SQLite 3.53.1 上各通过 **311 项**授权器专项。两版原有的 900 项逐例与封存记录一致。合并前后比较 86 个运行文件，差异限于 SQLite 授权器。wheel 的 SHA-256 为 `508d024076b3d367e2d8b7e03668c8b03c74d9f401e17e8ff1e0f61eb9a3144f`。

首轮完整矩阵在一项 stdio 生命周期测试的查询前协议协商超时。单独复跑时，基线和本轮 wheel 各通过该组 2 项测试。使用同一份候选 wheel 且更换隔离 MySQL 实例后，SQLite 3.53.1 的完整本地发布矩阵 **7/7 通过**。全量 Python 回归 **4271 通过、0 失败、4 跳过**。4 项可选 MySQL 用例在实库阶段全部通过，临时实例已清理。两轮报告和 wheel 均归档于 `local_archive/v383_review/20261129_sqlite_multischema_catalog/`。[跨 schema 验收清单](evidence/sqlite_multischema_catalog_20261129/manifest.json)

#### 双版本专项接入 CI（2026-11-29）

`tests-and-wheel` 新增在 push 和 pull request 上运行的双版本作业。接入时按工作流命令本地构建一次 wheel，分别安装到两个隔离环境后，SQLite 3.45.1 和 3.53.1 上的四份回归文件各有 **308 项通过**。互换预期版本时，两个环境均在运行 pytest 前报错退出。首次 GitHub 托管运行待推送后核对。[工作流](../../../.github/workflows/ci.yml) · [本地复跑方法](../../../scripts/validation/README.md#sqlite-authorizer-compatibility)

本地复跑使用 Hatchling 1.33.0，wheel SHA-256 为 `19105852efc947f00a42d6ec644fe2784e47dd9c1204ae5bf05028957c112575`。与使用 Hatchling 1.32.4 构建的上一批合并 wheel（SHA-256 `e61675c114e8834e03fe0be8fc85af261b069ccb22e9fe1df39b1d4d5fa04a21`）逐文件比较，差异限于记录构建器版本的 `WHEEL` 和对应的 `RECORD`。该批 7/7 发布报告对应接入此 CI 作业前的验证输入。包含跨 schema 授权器补修的 `508d0240…` wheel 另有[验收记录](#sqlite-multi-schema-catalog-count-review)。

<a id="sqlite-multischema-catalog-adjacent-recheck"></a>

#### `508d0240…` 候选的相邻计数复查

对照 `e61675c1…` 与 `508d0240…` 的安装 wheel，在两个 SQLite 版本用相同的隔离夹具、授权和 SQL 调用原生 SQLite、直接适配器及公共 `query`。下表记录当时仍可复现的既有误拒，本批补修结果见[组合覆盖复验](#sqlite-count-coverage-results)。

| 合法查询形态 | SQLite 3.45.1 | SQLite 3.53.1 |
| --- | --- | --- |
| 查询层普通 CTE 内的两个标量子查询 `COUNT(*)` 或 `CROSS JOIN COUNT(*)`，以及物化 CTE 内的 `CROSS JOIN COUNT(*)` | 仍报 `view_scope_unresolved`。原生回调缺少 schema，来源为该 CTE | `508d0240…` 与原生结果一致 |
| 同一语句组合直接授权的目录与另一 schema 的已授权目录视图，再用标量子查询或 `CROSS JOIN` 做 `COUNT(*)` | 仍报 `view_scope_unresolved`。该批无 schema 的证明要求所有候选来自视图依赖 | `508d0240…` 与原生结果一致 |
| 不同 schema 的同名普通底表分别由已授权视图引用，再用标量子查询或 `CROSS JOIN` 做 `COUNT(*)` | 仍报 `view_scope_unresolved` | 仍报 `table_access_denied` |

对照还确认两个直接授权的目录、两个直接授权的同名普通表均可聚合，TEMP 与附加库的已授权目录视图计数在该批候选上均通过。复查未发现原先通过而该批候选拒绝的样本。以上结论限于所列写法，脚本和逐例结果归档于 `local_archive/v383_review/20261129_sqlite_multischema_catalog/`。

<a id="sqlite-count-coverage-design"></a>

#### 从既有误拒反查开发阶段的覆盖范围

原 900 项来自 5 种叶对象与外层视图的 schema 组合、6 种底层来源、5 种视图定义和 6 种查询表达式。每个用例只授权一个外层视图，`UNION ALL` 的两支都引用同一叶视图。查询层 CTE 的两个用例在 CTE 内读列，由外层执行聚合。这个矩阵能检查单一授权视图沿依赖读取时的兼容性。单条语句读取两个分别授权的对象，以及把聚合移到查询层 CTE 内，需要另外设计夹具。[原矩阵和拒绝分类](#sqlite-persistent-denial-audit)

随项目提供的 SQLite 月报只读取一张 `orders` 表，按日期筛选和分组，再计算订单数及金额。11 月 23 日的 Copilot 验收覆盖了该 Skill 和五次卡片重查。月报和 900 项矩阵都没有让同一条语句同时依赖两条独立授权路径。开发类似功能时，先把用户实际使用的入口、固定 SQL 和授权对象写清楚，再检查示例和生成器分别固定了什么。若改动涉及第二个对象的授权，应在设计时补上双对象用例，并通过受影响的公共入口核对最终结果。[月报 SQL](../../../skills/sample-monthly-sales-report-sqlite/query.sql) · [Copilot 验收范围](V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

确定修复顺序时，优先处理已证实会让实际报表返回错误结果或无法完成的情形，尤其是只能调用固定 Skill 的用户。仅在扩展夹具发现的组合，保留复现和适用范围，待有对应任务时调整优先级。若要认定调用方已有替代方式，应在相同授权下核对空值、行数和读取快照。要进一步认定 agent 能自主恢复，还需要观察它实际完成任务。[按用户任务评估修复优先级](../../../scripts/validation/README.md#prioritize-findings-by-the-user-task)

相邻复查对每个运行时比较了 29 个样本（11 个查询结构与对照、18 个授权组合与对照）。从 `e61675c1…` 到 `508d0240…`，3.45.1 有 4 项恢复、9 项持续误拒，3.53.1 有 11 项恢复、2 项持续误拒。两版各有 16 项始终通过。旧 wheel 提供了变化基线，配置授权和同版本原生结果共同确定下表的预期。表中数字来自当时的夹具，可移植回归可用不同数据检验同一预期。[相邻样本和基线结果](#sqlite-multischema-catalog-adjacent-recheck)

| 开发时需要同时考虑的条件 | 两版均应满足的结果 | 用来检验归属的对照 |
| --- | --- | --- |
| 两个 schema 的目录各经已授权视图读取，计数在顶层或查询层 CTE 内 | 两个标量计数为 `(3, 2)`，交叉连接计数为 `6`。物化 CTE 的交叉连接也为 `6` | 3.45.1 的补充回调省略 schema。从顶层移至 CTE 内时，来源从空值变为 `q`。3.53.1 的两个回调分别标出 `main`、`aux` |
| 一侧直接授权目录，另一侧授权目录视图，两个方向分别核对 | 旧夹具的标量计数为 `(3, 3)`，交叉连接计数为 `9` | 直接授权两侧目录应通过。用两个目录行数不同的夹具复核混合授权，可从标量结果识别误用同一目录。视图一侧缺少直接授权时，直接读取其目录应拒绝 |
| 两个视图分别依赖不同 schema 的同名普通表，仅授权两个视图 | 标量计数为 `(2, 3)`，交叉连接计数为 `6` | 同数据下，投影具名列、对非 NULL 测试列计数或直接授权两表可作对照。仅授权视图时，直接读取底表应拒绝 |

开发前先列出共同决定授权结果的条件，为每个受影响的组合选取代表用例，再改变一个条件作对照。跨库夹具应分别断言两侧的标量结果，检出两侧互换，因为 `CROSS JOIN` 总数在交换两侧时相同。保留真实空名列、无法唯一辨识的 CTE 来源等有文档依据的歧义样本，并校验相应拒绝原因。对按授权应成功的用例，两个版本都返回同一错误码仍须按误拒跟踪。收尾时列明已验证的组合、已知偏差和未覆盖范围。上表限于这些 `COUNT(*)` 写法，其他聚合、更多独立关系、递归 CTE 及其他运行时需要各自的证据。[开发与双版本 CI 约定](../../../scripts/validation/README.md#design-a-read-authorization-change)

<a id="sqlite-count-coverage-results"></a>

#### 三类计数误拒的修复与组合覆盖复验

以 `508d0240…` 为修前基线。同一条查询读取多个同名候选且不取列值时，有 schema 的回调核验该 schema 对应的对象。缺少 schema 时，须能为每个候选确认显式目录授权或已核验的视图依赖，并在同一读快照中检查实际对象和列目录。为普通表增加的路径只接受确认为普通表、且没有真实空名列的候选。具名查询 CTE 需要从自己的定义沿已解析依赖到达目标。[授权器](../../../src/sql_safety_executor/database/authorizer.py)

开发中发现，初版误将数据库里未引用的同名普通表当作查询 CTE 的来源冲突，使 3.53.1 原先成功的查询遭拒。最终实现分别核验回调来源和实际读取目标。CI 所选回归用例覆盖同名但未引用的表、视图和触发器，以及真实来源歧义、真实空名列与未获授权的底表。混合授权夹具的两侧目录计数为 `(2, 1)`，便于发现误绑定。普通表夹具带有 NULL，`COUNT(*)` 为 `(2, 3)`，`COUNT(n)` 为 `(1, 2)`。[公共入口和适配器回归](../../../tests/test_external_read_review_v382.py) · [来源歧义对照](../../../tests/test_sqlite_cte_count_v382.py)

| 本地安装包验证 | SQLite 3.45.1 | SQLite 3.53.1 |
| --- | --- | --- |
| 现有 push／PR 作业选择的四个回归模块 | 322 项通过 | 322 项通过 |
| 29 个相邻样本的原生 SQLite、适配器与公共 `query` 对照 | 29/29 一致，基线的 9 项误拒恢复 | 29/29 一致，基线的 2 项误拒恢复 |
| 原 900 项逐例比对结果、拒绝码和回调记录 | 642 项原生结果一致，258 项预期拒绝，逐例与基线相同 | 610 项原生结果一致，290 项预期拒绝，逐例与基线相同 |

SQLite 3.53.1 的完整 Python fast 回归为 **4282 通过、0 失败、4 项可选 MySQL 实库测试跳过**。SQLite 语义、读取边界和写入三个验证器通过，分别有 130、74、216 条记录。三个验证器的运行文件指纹均与 wheel 一致，Pyright 为 0 错误、0 警告。沙箱内首次尝试曾遇到 stdio 协商和 fast 超时，并确认本机 socketpair 写入受限。上述三个验证器和 fast 的结果来自获准后在本机使用同一 wheel 和隔离夹具的完整复跑。

候选 wheel SHA-256 为 `abe32fb45065235583f865b28f74516cbd3b4145e64d17878b933ff7b6ae2b25`。源码、wheel 和两份安装中的 86 个运行文件一致，与修前基线相比仅 `database/authorizer.py` 有变化。逐例输出和 wheel 保存在 `local_archive/v383_review/20261129_sqlite_count_coverage/`。完整发布矩阵 7/7 归属上一份 `508d0240…` wheel，当前候选的 GitHub Actions 待提交后核对。

<a id="sqlite-count-coverage-adjacent-20261130"></a>

#### 按计数来源和对象类型补查（2026-11-30）

用 `508d0240…` 和 `abe32fb4…` 的安装 wheel 在两版 SQLite 固定数据和授权，再改变计数的作用域或被授予的对象。目录和普通表分别使用不对称行数，公共 `query` 与直接适配器逐例对照原生 SQLite。当前归档的三类修复仍通过。扩展样本中未发现原先通过而候选拒绝的查询，仍可复现以下既有误拒。

| 已复验的相邻形态 | SQLite 3.45.1 | SQLite 3.53.1 |
| --- | --- | --- |
| 两侧同名目录或普通底表经授权视图读取，但两个标量计数拆到不同查询 CTE，或分在一个 CTE 与外层 | `view_scope_unresolved`。无 schema 回调带各自来源，共用一个包含两侧依赖的 CTE 可通过 | 候选结果与原生一致 |
| 同样的跨 schema 计数封装在仅授权读取的 TEMP 存储视图，含有局部 CTE 的变体 | `view_scope_unresolved`。只给附加库侧普通底表换名的配对用例通过 | 候选结果与原生一致 |
| 跨 schema 的同名普通底表，一侧直接授权，另一侧经已授权视图读取 | 标量 `COUNT(*)` 和交叉连接后的 `COUNT(*)`、`COUNT(1)`、`SUM(1)` 均报 `view_scope_unresolved`。两侧都直接授权及都通过视图的对照通过 | 候选结果与原生一致 |
| 两个授权视图分别读取不同 schema 中的同名 FTS5 底表，两个标量子查询执行 `COUNT(*)` | `view_scope_unresolved` | `table_access_denied` |

复查脚本及两批 wheel 的逐例结果归档于 `local_archive/v383_review/20261129_sqlite_count_coverage/raw/independent-review/`。普通表与 FTS5 的这些样本分别断言原生标量结果 `(2, 3)`，具名列计数对照通过。后续可按回调来源作用域、显式普通表授权及虚表类型分别评估，保留现有歧义与未授权读取的拒绝边界。

<a id="sqlite-first-release-ci"></a>

#### 首发下限与 CI 验收（2026-11-30）

选择 3.53.1 作为 SQLite 后端的首发最低版本。以两个查询 CTE 各自从获准的视图计数为例，底表都叫 `marker`。3.45.1 报告两次空列读取，分别来自 `q`、`r`，两次都没有库名。3.53.1 对同一语句还分别报告 `main`、`aux`。当前授权器由此能把每次读取和对应的视图依赖核对，公共查询返回原生结果 `(2, 3)`。上表里的同名 FTS5 用例在 3.53.1 仍误拒。SQLite 官方要求应用能处理回调参数为 NULL 的情形。[SQLite 授权回调](https://sqlite.org/c3ref/set_authorizer.html)

CI 使用同一 wheel 分别验证最低版 3.53.1 和较新版 3.54.1。快速回归、浏览器测试所用的 Python 及完整发布矩阵固定到最低版。低版本对照使用 Ubuntu 的 3.45.1，通过混合配置和纯 MySQL 配置的公共工具检查 SQLite 版本诊断与真实 MySQL 查询。该项在完整发布矩阵之前执行。[专项工作流](../../../.github/workflows/ci.yml) · [发布工作流](../../../.github/workflows/release-contracts.yml) · [配置约定](../../guides/CONFIGURATION_ZH.md#sqlite-runtime-minimum)

实施产品下限前，已安装的 `abe32fb4…` wheel 在 3.53.1 和 3.54.1 各 **325 项通过**。新增的三个公共报表用例分别覆盖拆分 CTE、仅授权外层 TEMP 视图、同名普通底表混合授权，均返回 `(2, 3)`。发布门槛自身的 121 项回归通过。在真实 SQLite 3.45.1 与临时 MySQL 8.0.46 的同一 MCP 会话内，两边均能执行 `SELECT 7 AS n` 并返回 7，低版本验收因此按预期失败。[三项公共回归](../../../tests/test_external_read_review_v382.py) · [低版本验收](../../../scripts/validation/sqlite_minimum_contract.py)

<a id="sqlite-runtime-floor-rollout-results"></a>

#### 产品下限、最终 wheel 与迁移演练（2026-11-30）

版本保持 v3.8.3。SQLite 连接在打开文件前比较实际加载的库版本。低于 3.53.1 时，合法的公共读取、Query Skill 和 Mutation 入口返回 `sqlite_runtime_unsupported` 及两个版本，连接诊断在对应别名返回同一错误，Mutation 结果为 `not_executed`。离线配置检查和列举连接可独立运行。候选基于 `3e43f4e` 及本次待提交工作区，wheel SHA-256 为 `fe6770c30fa7f2a9c0d0d64ca0302c0f141c31db422a011f20211bd9e8dca9ae`。

| 验收层级 | 最终 wheel 的实测结果 |
| --- | --- |
| 最低支持版 | Python 3.12.14，SQLite 3.53.1，`sqlite_source_id()` 为 `2026-05-05 10:34:17 c88b22011a54b4f6fbd149e9f8e4de77658ce58143a1af0e3785e4e6475127e9`。四模块专项 325/325。 |
| 较新版 | Python 3.12.3，SQLite 3.54.1（Debian 3.54.1-2 临时进程库），`sqlite_source_id()` 为 `2026-10-16 14:45:20 555e07ef33f69a0957d24d8e555b702464a131d6f1607f4c3c1e4551e8e6alt1`。四模块专项 325/325。托管工作流配置从通过 SHA3 校验的 SQLite 上游源码构建该版本。 |
| 低版本和隔离 MySQL | 真实 SQLite 3.45.1 的公共 `query` 返回 `sqlite_runtime_unsupported`，包含 3.45.1 和 3.53.1，夹具数据库文件未创建。隔离 MySQL 8.0.46 在混合配置及纯 MySQL 配置中均通过 `SELECT 7 AS n`。 |
| 安装包和 Apps 合同 | 两种 stdio 协议的仓库外安装检查通过。Chromium 模拟 Host 的 24 个场景及前端 21 个模型测试通过。冻结资产重建一致，Pyright 为 0 错误、0 警告。 |
| 完整本地发布矩阵 | SQLite 3.53.1 安装 wheel，7/7 通过。Python 全量 4286 项通过、4 项可选 MySQL 跳过，在隔离 MySQL 实库阶段另验 4/4。SQLite 语义、读取、写入分别验证 130、74、216 次调用，MySQL 写入、状态未知、读取分别验证 36、12、128 次调用。隔离实例及临时 schema 已清理。 |
| 部署 SQLite 副本 | 对十个实际 SQLite 文件分别做在线备份，均通过 `quick_check`。源库与侧文件的 inode、大小和修改时间在备份前后一致，日志模式均为 `delete`，未配置附加库。用原 SQLite 授权通过正常 stdio 运行十条原生计数／NULL 对照，未授权目录读取仍被拒绝。四个注册 Skill 可发现。SQLite 月报的公共 `query` 和注册 Query Skill 均与原生结果逐行一致，2026 年 1 月为 5 行、2 月为 0 行。使用 Viewer 返回的上下文重查时沿用原别名和 Skill。 |
| Apps 副本重查 | Chromium `158.0.8127.18` 在模拟 Host 中显示候选 wheel 加载的 Viewer。实际点击月报表单，1 月 → 2 月 → 1 月依次显示 5 → 0 → 5 行。两次点击分别触发一次同一注册 Skill、同一别名的 stdio 调用，浏览器页无错误。真实 Host 切换后的卡片操作另验。 |
| 回退演练 | 将门槛前的 `abe32fb4…` wheel 安装在独立旧 Python 环境，实际加载 SQLite 3.45.1。在同一份副本重放，报表、注册 Skill、拒绝边界和 Viewer 资源标识与候选一致。 |
| 实际 MySQL 与 Host | 首轮外层 WSL 直连报 MySQL 2003 超时，候选、旧环境和现有工具通道均返回 `session_semantics_unavailable`。服务恢复后，01:59（Asia/Taipei）同一候选通过实际混合配置的 `list_connections`（16 个别名）及指定 MySQL 别名的 `SELECT 1`。01:19 盘点的三个旧实例和环境重置后 02:00 盘点的两个旧实例均加载 SQLite 3.45.1。启动配置未切换，后续保留实际 Host 调用验收。 |

完整矩阵的首次运行受执行环境重置中断。重试中既有进程绑定用例一度返回 `target_process_count_mismatch`，该组单独复跑 3/3。最终串行重跑从头通过全部阶段，结果归同一 wheel。

托管的两个 GitHub Actions 工作流以同批提交推送后产生的运行记录为准。部署切换时按实时 Host 核验逐一确认。10 个备份样本未覆盖已知跨 schema 同名 FTS5 限制，该限制仍见相邻场景复查。[相邻场景](#sqlite-count-coverage-adjacent-20261130)

<a id="sqlite-fts5-same-name-counts"></a>

#### 部署复核与仍开放的 FTS5 计数（2026-11-30）

提交 `d259cf0` 的[专项与安装验证](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/actions/runs/46295923955)和[发布矩阵](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/actions/runs/46295923935)均已通过。03:31（Asia/Taipei）从当前 Codex 会话的公共工具读到 SQLite 3.53.1 及与部署候选一致的源码标识，注册的一月月报返回 5 行。VS Code Remote WSL 的启动项已指向同一候选，实际宿主工具调用和 Apps 卡片仍待验证。

在部署 wheel `fe6770c3…` 和 SQLite 3.53.1 上复测隔离夹具。主库和附加库各有一张名为 `documents` 的 FTS5 虚表，夹具仅授权 `main.main_report` 和 `aux.aux_report` 两个不同名的视图。两侧各自执行 `COUNT(*)`，分别放在顶层的两个标量子查询、同一个 CTE、一个 CTE 与外层、两个独立 CTE 中。四种写法的原生结果均为 `(2, 3)`，适配器和进程内公共 `query` 均返回 `table_access_denied`。对照夹具的 `n` 列全部非 NULL，具名列计数通过。

原生回调已分别标出 `main`、`aux`，列名为空字符串。当前授权器核对这种补充读取时，若同名候选有多个，就排除已登记的虚表模块根。两张 FTS5 表因此无法使用普通表的计数核验路径。具名列对照会读取实际列值，走的是另一路径。十个业务副本均未配置附加库，这次限制由跨库夹具检出，仍单独跟踪。[授权判断](../../../src/sql_safety_executor/database/authorizer.py) · [SQLite 授权回调](https://www.sqlite.org/c3ref/set_authorizer.html)

<a id="sqlite-adjacent-authorized-reports"></a>

#### 已授权报表的相邻限制（2026-11-30）

在同一部署 wheel `fe6770c3…` 的隔离夹具中，逐项比较同版本原生 SQLite、直接适配器及进程内公共 `query`。第一组为 20 组配置 × 9 种报表，第二组为 6 组磁盘布局 × 3 种报表。第二组在创建文件后关闭连接，重新打开，只授权一个视图。SQLite 3.53.1 与 3.54.1 各跑 198 项，两版的值和错误码、两条 MCP 执行路径均逐项一致。每版 131 项返回原生值，25 项收到 `table_access_denied`，28 项收到 `view_scope_unresolved`，14 项收到 `virtual_relation_unsupported`。这些数字只表示本组刻意选择的样本。

| 已验证的条件 | 用户影响及配对对照 | 原因与归属 |
| --- | --- | --- |
| 不同 schema 中的同名底表，计数需要通过视图读取 FTS5 一侧 | 两侧都是 FTS5 且至少一侧经视图读取时，两个标量 `COUNT(*)`、`COUNT(1)`、`SUM(1)`、交叉连接行数、两侧 `EXISTS` 均报 `table_access_denied`。主库 FTS5 经视图、附加库为同名普通表时也复现。具名列计数及投影通过。两个不同名 FTS5 根经视图读取、两个同名 FTS5 根均显式授权，以及两个同名普通表经不同名视图读取的对照均通过。 | 已知 FTS5 计数误拒的适用范围扩大。只判断存在性也可能触发空列读取。同名多候选的补充读取核验排除了 FTS5 根。 |
| 同一条查询能到达两个同名的来源 | 两个已授权的同名外层视图、不同名外层视图下的同名中间视图、两个不同视图各自声明同名局部 CTE 均可触发。最后一种在只有 `main` 的数据库也复现。各视图单独计数分别为 2、3；组合后，具名列投影与计数也报 `view_scope_unresolved`。在普通表夹具中仅将冲突名称区分后，配对报表通过。 | 既有的来源歧义限制。SQLite 回调分别给出读取目标的库名与触发这次读取的来源名。后者没有独立的 schema 和词法作用域字段，当前实现要求可达来源的名称能唯一对应其所有者。[架构约定](../../architecture/V3_8_2_SQL_SEMANTICS_ZH.md) · [SQLite 回调参数](https://www.sqlite.org/c3ref/c_alter_table.html) |
| 附加库有 FTS5 根，主库有同名普通表或普通视图 | 只授权并读取附加库的一个视图，原生行数为 3、非 NULL 值为 2 个，具名列投影为两行业务文本。三项均报 `virtual_relation_unsupported`。只修改未被查询的主库普通表名，或者主库同名对象也是 FTS5，三项均通过。 | 与计数独立。原生 `PRAGMA aux.table_list` 对照显示，发生误拒时，FTS5 的五个内部表都被列为 `table`；配对成功时均为 `shadow`。授权器核验内部表身份时要求目录类型为 `shadow`。这是本次观测到的拒绝位置。[FTS5 身份核验](../../../src/sql_safety_executor/database/authorizer.py) |

两侧分别使用 2、3 行且各含一个 NULL，因此行数应为 `(2, 3)`，具名列计数应为 `(1, 2)`，可检出将两种计数互换的错误。两个不同名视图使用 `json_each`、`json_tree` 或两者各一个的对照均返回预期值。只读检查十个迁移副本的持久目录，共有 8 个视图，其中 1 个使用局部 CTE；同一库内没有两个持久视图复用同一个 CTE 名。本次没有在这些副本上发现上表的触发组合。

开发阶段应分别列出读取目标的 schema、对象类型、授权路径，以及来源名属于哪个视图或 CTE。用一次只改变一个条件的夹具检查组合读取、各自单独读取、`main` 与 `aux` 对调、目录中存在但 SQL 未引用的同名对象；对依赖目录类型的判断，补一个关闭重开后的真实文件对照。区分可唯一核验的合法报表和来源仍有歧义的报表，使二者有各自的验收预期。[测试设计约定](../../../scripts/validation/README.md#design-tests-for-decisions-with-significant-user-impact)

3.53.1 来自部署候选环境。3.54.1 在独立进程加载临时共享库，使用 CI 固定散列的官方源码、同样的 FTS5、列元数据及 RTree 编译选项，本机编译器为 TinyCC。两个环境各有 86 个产品包文件通过 wheel 字节比对。两组脚本、逐项结果和副本目录摘要归档于 `local_archive/v383_review/sqlite_minimum_rollout_20261130/raw/adjacent-reports/`。本节记录受测报表的当前行为；Query Skill、Apps 和任意其他 SQL 组合的结果需另有对应证据。

<a id="sqlite-caller-recovery-review"></a>

#### 调用方能否完成受阻的报表任务（2026-11-30）

此次复盘有两种独立的判断：合法报表能否从原入口完成，以及用户是否有另一个同样获准且口径相符的入口。原 900 项均只有一个外层视图授权；两版运行库共用夹具，原生对照验证了生成出来的那些 SQL。对未被查询的主库对象改名后，附加库报表的原生答案相同，MCP 结果却从拒绝恢复。这才检验到原先大家共同固定的目录条件。评审时请从用户约定独立提出一个预期结果不变的环境变化，再回查实现与测试是否覆盖。[评审方法](../../guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#33-复核开发和测试是否共享同一个假设)

| 证据 | 本次实际观察 | 可支持的结论 |
| --- | --- | --- |
| 安装 wheel，SQLite 3.53.1，公开工具回归 | 在同样的临时数据上分别发起普通 `query` 和固定月报 Query Skill。拒绝只有错误、没有结果或行数；已授权一月报表的两个日期分别有 2 单和 1 单，后者金额全为 NULL，营收为 0、均价为 NULL；获准的三月返回完整空列表。6 个新增用例所在的四模块专项共 331 项通过。 | 两种预先选定的入口与独立预期相符。每个样本只调用一次工具。新增用例由双版本 CI 收集，本轮只在最低版实跑。 |
| 两个独立 GPT-6 Luna 上下文，只提供合成回执 | 一例仅有一月拒绝，模型说明一月结果未知，也复述了不需要的十二月数值；另一例另有独立获准的一月报表完整回执，模型准确给出两个业务日的笔数与金额。两例都没有业务工具调用。 | 可检验拒绝与结果的解释、期间和来源归属。 |
| 一个新的 GPT-6 Luna 上下文，模拟初始拒绝并指明独立授权的报表 | 模型实际调用了 `analytics_demo_sqlite` 的 `sample-monthly-sales-report-sqlite`，参数为 2026 年 1 月。按调用与返回配对核对，一次业务调用返回 5 行且未截断。模型答复 5 天、5 单，和迁移副本按订单日期独立计数一致。 | 指定路径下，模型使用了正确的回执。当前三类 SQLite 限制均未在该真实调用中触发，模型自主发现等价 SQL 或自主恢复这三类问题的成功率仍未知。 |

10 月 17 日另有真实模型在同一个业务任务遇到 `sql_parse_failed` 后，使用受支持的表达完成了报表。该次初始问题是 SQL 形态超出已支持范围。研究新的兼容性误拒时，应为该问题另留从真实拒绝到用户最终答复的记录。历史 3.45.1 的合法报表对照继续按当时的运行库归档。[历史人工复核](v382_when_2026_10_17/resident_restart/real_tasks/manual_review.json) · [当前调用方验收准则](../../guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#report-recovery-evidence) · [公共工具回归](../../../tests/test_external_read_review_v382.py)

本轮三次模型任务的摘要、可见答复、指定月报的工具回执摘要和独立核对结果归档于 `local_archive/v383_review/sqlite_minimum_rollout_20261130/raw/caller-fallback-trials-20261130.json`。三种任务提示和可用证据不同，各自只有一次观察。

<a id="sqlite-fts5-attached-report-fixes"></a>

#### 附加库 FTS5 报表补修

SQLite 在加载 schema 时按未限定的根名判断影子表类型。前序 schema 中的同名普通表或视图可能让附加库里的 FTS5 影子表被标为 `table`。普通 `shadow` 路径沿用现有核验。遇到该冲突时，执行器在同一个实际 SQLite 读事务中重新建立授权检查，确认指定 schema 的 FTS5 根、前序同名普通对象、以及该根所需全部内部对象的准确名称和存储定义，再执行原语句。补充查验和重建均计入原操作的目录预算和超时。目录证据不足仍返回 `virtual_relation_unsupported`。[SQLite 表目录](https://www.sqlite.org/pragma.html#pragma_table_list) · [FTS5 模块说明](https://www.sqlite.org/fts5.html)

补充空列读取可以核验同名候选中的 FTS5 根。根须已完成模块核验，确认为目标 schema 的 `virtual` 对象，且列目录中没有实际空列名。是否可达仍由当前查询的已有授权及视图依赖决定。直接读取未授权根和影子表继续被拒绝。外层视图、中间视图及局部 CTE 的来源名歧义继续返回 `view_scope_unresolved`，包括同一 `main` schema 内不同视图各自定义同名局部 CTE 的场景。[SQLite 授权回调](https://www.sqlite.org/c3ref/set_authorizer.html)

同一 v3.8.3 安装 wheel 的 SHA-256 为 `933fa60b7b35ab1debf857449a7d6e7225e313c31c597cc281c729323c6ce016`。最低支持版使用 CPython 3.12.14 及 SQLite 3.53.1，源码标识为 `2026-05-05 10:34:17 c88b22011a54b4f6fbd149e9f8e4de77658ce58143a1af0e3785e4e6475127e9`。较新版使用 CPython 3.12.3 及 CI 校验和对应的上游 SQLite 3.54.1，源码标识为 `2026-10-16 14:45:20 555e07ef33f69a0957d24d8e555b702464a131d6f1607f4c3c1e4551e8e6ca76`。两次安装的 86 个产品文件均与同一 wheel 的内容逐字节相符。

本地以安装包执行 CI 的五模块专项，两版各 **356/356** 通过。Pyright 为 0 错误、0 警告。同一 wheel 在 SQLite 3.53.1 的完整本地发布矩阵 **7/7**，全量 Python **4317 通过**，4 项可选 MySQL 跳过后在隔离 MySQL 8.0.46 实库阶段补验通过。临时实例及 schema 已清理。完整报告归档于 `candidate-933fa60b7b35/release-20261130T232612+0800/summary.md`。

| 每版 198 项 | 逐类结果 |
| --- | --- |
| **② 恢复 14 项** | 持久附加库的同名主库普通表和视图分别恢复 3 项。内存附加库中主库为普通表、附加库为同名 FTS5 的组合恢复 8 项。磁盘文件关闭重开后，只授权 `aux.report` 时，直接适配器、公共 `query` 和注册 Query Skill 均得到总数 3、非 NULL 数 2、文本 `bb`、`cc`。只为夹具关闭了默认 schema 限定的 Skill 就绪预检，执行仍走授权器。 |
| **① 恢复 25 项** | 两侧 FTS5 的双视图、主库直接授权和附加库直接授权各恢复 5 项。主库 FTS5 视图搭配附加库普通表视图或普通表直接授权各恢复 5 项。已验证行数 `(2, 3)`、具名列计数 `(1, 2)` 和交叉连接 6 行。新增一侧为空的存在性对照返回 `(1, 0)`。 |
| **③ 保留 28 项限制** | 同名外层视图、同名中间视图、跨 schema 同名局部 CTE 和同库同名局部 CTE 各 7 项合并报表继续报 `view_scope_unresolved`。每个视图单独读取及区分来源名的配对仍通过。 |
| **原有 131 项正确结果保持一致** | 两版之间无逐例结果差异，和基线相比新增差异 0。适配器及公共查询的成功值均逐一与同版本原生 SQLite 核对。 |

磁盘专项还检查了 TEMP 中同名对象、带引号的根名、`columnsize=0`、外部内容、`contentless_delete` 和 locale。修改内部表定义导致布局无法确认时保留 `virtual_relation_unsupported`，未授权的主库对象、FTS5 根和影子表保留拒绝。事务跟踪确认，兜底目录读取与投影语句在同一事务内执行，结束后回滚该读事务。

每版另复跑 84 项报表，其中 54 项与基线重叠，30 项扩展到合并或拆分 CTE、CTE 投影、CTE 内交叉计数及常量 `MIN`／`MAX`。新增形态中 25 项旧误拒恢复，5 项不同名根对照维持原生值。84 项的原生、适配器和公共查询结果一致。本次验收记录的是直接工具结果，真实初始误拒后的 Agent 自主恢复仍是独立试验。

另以未引用的主库 RTree 虚表取代同名普通表，核对附加库 FTS5 单视图的三种读法。两版原生均返回 3、2、`bb`／`cc`，附加库的五个内部表均被列为 `table`。`fe6770c3…` 和 `933fa60b…` 的适配器、公共 `query` 均返回 `virtual_relation_unsupported`。只改主库 RTree 名称后，两版的内部表恢复为 `shadow`，三种读法均通过。[后续补修](#sqlite-fts5-rtree-prefix-followup)

逐例记录位于 `local_archive/v383_review/sqlite_fts_compatibility_20261130/`。其中 `candidate-933fa60b7b35/` 保存两版的 `delta-*.tsv`、JSON 和摘要；并列的 `adjacent-extra/` 保存扩展报表清单及 `alternate-module-*.jsonl` 对照。

<a id="sqlite-fts5-option-spelling-review"></a>
#### 选项拼写与提交前复核（2026-12-02）

同一磁盘夹具只授权 `aux.report`，主库放置与附加库 FTS5 根同名的普通表。SQLite 3.53.1 和 3.54.1 均接受建表时的 `col=0` 和 `loc=1`。文件关闭重开后，两版原生结果都是总数 3、非 NULL 数 2，非 NULL 文本为 `bb`、`cc`。旧 wheel `fe6770c3…` 和补修 wheel `933fa60b…` 的适配器和公共 `query` 对这两种拼写仍返回 `virtual_relation_unsupported`。配对使用完整选项名 `columnsize=0`、`locale=1` 时，补修 wheel 三种读取均已恢复。只改变主库普通表名称时，旧、新包使用四种拼写均返回原生结果。

`933fa60b…` 使用完整选项名推导 FTS5 内部表结构。对受测缩写，它采用该选项的默认布局，与磁盘定义不符。该批建议使用 SQLite 文档列出的完整选项名。两个 wheel 的逐例证据见同一归档的 `review-20261202/option-spelling.json`。[SQLite FTS5 选项](https://www.sqlite.org/fts5.html#fts5_table_creation_and_initialization) · [后续补修](#sqlite-fts5-rtree-prefix-followup)

本次在中英文 README 加入了拒绝回执和等价报表的用户说明。英文 README 同时进入 wheel 的包说明，重建后的 SHA-256 为 `edf99d4ff94100880f3832785739625781a868feb2ea63f59aba7a05167a0ce1`。与 `933fa60b…` 逐项对比，86 个产品文件内容一致，变化仅在 `.dist-info/METADATA` 及其清单 `RECORD`。重建包在 SQLite 3.53.1 和 3.54.1 上各通过 356 项安装版专项。完整发布矩阵 7/7 和隔离 MySQL 验收的实测对象仍为 `933fa60b…`。归档的 `review-20261202/` 保存了文件比较和两份专项日志。

<a id="sqlite-fts5-rtree-prefix-followup"></a>

#### 同名 RTree 和 FTS5 选项缩写补修（2026-12-02）

本组对照使用上一节的 `edf99d4f…` 安装包作修前基线。每次创建两个数据库文件后关闭连接，再重新打开主库并附加 `aux`。受管入口只授权读取 `aux.report`，主库同名对象不在报表中。每个布局分别计算总数、非 NULL 数及排序后的非 NULL 文本，由同一版本原生 SQLite 给出业务真值 `3`、`2`、`bb` 和 `cc`。直接适配器、公共 `query` 和注册 Query Skill 各自核对全部三个结果。沿用磁盘夹具的 Skill 就绪预检设置，注册后的执行仍使用同一授权。

- **同名 RTree。** 受管读取遇到目录误标时，查验在 SQLite 查找顺序中先命中的同名对象。只有目录中的已知对象类型获准进入核验，RTree 须是由其实际存储声明确认的 `rtree` 或 `rtree_i32` 虚表。两种 RTree 的影子表后缀相同，与 FTS5 的影子表后缀不重叠。授权器在原生读事务内确认指定 schema 的 FTS5 根和预期内部表的精确存储定义，随后在该事务执行报表。目录扫描和重建沿用该次操作的累计预算与截止时间。[目录核验代码](../../../src/sql_safety_executor/database/authorizer.py) · [SQLite RTree 影子表](https://www.sqlite.org/rtree.html#shadow_tables)
- **FTS5 选项缩写。** 两个受测版本均按选项顺序匹配前缀，`col` 匹配 `columnsize`，`loc` 匹配 `locale`，更短的 `c` 和 `co` 优先匹配 `content`。布局推导据此识别这两个布局选项的有效前缀。前者的 `0` 省去 `_docsize`，后者的 `1` 为内部内容表增加 locale 列。推导结果仍须和磁盘定义逐项相符。[布局推导代码](../../../src/sql_safety_executor/database/sqlite_virtual.py) · [SQLite 3.53.1 选项解析](https://github.com/sqlite/sqlite/blob/version-3.53.1/ext/fts5/fts5_config.c#L315-L373) · [SQLite 3.54.1 选项解析](https://github.com/sqlite/sqlite/blob/version-3.54.1/ext/fts5/fts5_config.c#L315-L373)

合批验收使用 v3.8.3 wheel，SHA-256 为 `9c7a70d73dae544df4fd7445da50e6994a8e7b1b6fb6d285d0932126d7a3411e`。修前和修后各使用两个独立安装环境，两版分别核对 wheel 内的产品文件和包说明。运行库与上一批相同。

| 实际运行库 | SQLite 源码标识 |
| --- | --- |
| CPython 3.12.14 · SQLite 3.53.1 | `2026-05-05 10:34:17 c88b22011a54b4f6fbd149e9f8e4de77658ce58143a1af0e3785e4e6475127e9` |
| CPython 3.12.3 · SQLite 3.54.1 | `2026-10-16 14:45:20 555e07ef33f69a0957d24d8e555b702464a131d6f1607f4c3c1e4551e8e6ca76` |

下表两版、三个入口的结果一致。每种布局均核对三项报表。修前误拒的错误码均为 `virtual_relation_unsupported`。

| 磁盘夹具 | 修前 `edf99d4f…` | 修后 `9c7a70d7…` |
| --- | --- | --- |
| 主库同名 RTree ／ 改名 | 误拒 ／ 原生值 | 两者均为原生值 |
| 主库同名 RTree_i32 ／ 改名 | 误拒 ／ 原生值 | 两者均为原生值 |
| 主库同名普通表，`col=0` ／ `columnsize=0` | 误拒 ／ 原生值 | 两者均为原生值 |
| 主库普通表改名，`col=0` ／ `columnsize=0` | 两者均为原生值 | 两者均为原生值 |
| 主库同名普通表，`loc=1` ／ `locale=1` | 误拒 ／ 原生值 | 两者均为原生值 |
| 主库普通表改名，`loc=1` ／ `locale=1` | 两者均为原生值 | 两者均为原生值 |
| 主库同名 RTree ／ 改名，FTS5 同时使用 `col=0,loc=1` | 误拒 ／ 原生值 | 两者均为原生值 |

每版共有 14 种布局、42 项报表、126 次受管入口对照，其中 45 次恢复、81 次原有正确结果保持一致。关闭重开后的目录分类在修前修后相同。逐项基线、合批结果和差异归档于 `local_archive/v383_review/sqlite_fts_followup_20261202/`，分别为 `baseline-*.jsonl`、`candidate-*.jsonl` 和 `three-entry-delta-*.tsv`。

原有 198 项报表在两个 wheel、两版 SQLite 上各实跑一次。同版本前后逐例比较，170 项与原生值一致，28 项同名视图或局部 CTE 来源歧义仍返回 `view_scope_unresolved`。两个运行库之间和两份 wheel 之间均无新增差异。逐项比较见同一归档的 `candidate-9c7a70d73dae/delta-*.tsv`。

本地执行安装版双版本 CI 五模块专项，SQLite 3.53.1、3.54.1 各 **372/372**。新增 16 项覆盖 14 种磁盘布局、一组损坏存储及未授权对象对照，以及一组读事务跟踪。修改预期内部表定义仍报 `virtual_relation_unsupported`，直接读取未授予的主库对象、附加库 FTS5 根及内部表仍报 `table_access_denied`。事务跟踪确认存储定义查验与投影同在一个原生读事务，结果取出后回滚读事务。专项日志为 `candidate-9c7a70d73dae/ci-3.53.1.log` 和 `ci-3.54.1.log`。[磁盘夹具与拒绝对照](../../../tests/test_fts_schema_identity_v383.py)

同一安装 wheel 在 SQLite 3.53.1 的完整本地发布矩阵为 **7/7**，`release_ready: true`。全量 Python 为 **4333 通过，4 项可选 MySQL 跳过**。SQLite stdio 语义、读取与写入，以及隔离 MySQL 8.0.46 的写入、未知提交结果和读取阶段均通过。4 项 MySQL 回归在隔离实库阶段另验通过，临时 schema、实例及数据已清理。首个临时 MySQL 实例初始化超时，清理后重建。并行执行期间的首次 gate 在全量测试的 900 秒上限停止，后续阶段未运行。最终结果来自同一 wheel 的串行重跑，记录见 `candidate-9c7a70d73dae/release-20261202T200439+0800/`，所用 wheel 与报告的核对见同目录层级的 `release-wheel-receipt.json`。

本批范围限于已知的 RTree 模块和上述两个 FTS5 布局选项。其它虚表模块的同名冲突、任意 FTS5 选项组合及真实 Host 的报表或 Apps 重查需要各自的验收证据。

<a id="sqlite-fts5-rtree-prefix-review"></a>

#### 提交前独立补验（2026-12-02）

维护者另以最终 `9c7a70d7…` wheel 验证同名与改名的 `rtree_i32` 各自搭配 `col=0,loc=1`。复核使用原磁盘夹具及同一 wheel，两个版本各 2 种布局 × 3 项报表 × 3 个入口，共 **18/18** 与原生结果一致，单独计数。归档为 `rtree-i32-combined-3.53.1.jsonl` 和 `rtree-i32-combined-3.54.1.jsonl`。现有 CI 里的 `locale` 与 `loc-full` 参数布局相同，可在后续用这组独立对照替换重复覆盖。上文 126 次入口对照、372 项专项及发布验证保留原有统计范围。

主库有同名普通表时，另确认两种仍受限的 SQLite 合法 FTS5 声明。磁盘文件关闭重开后，只授权 `aux.report`，原生 SQLite 的总数为 3、非 NULL 数为 0、非 NULL 投影为空。以下两种缩写在 `edf99d4f…` 与 `9c7a70d7…`、SQLite 3.53.1 与 3.54.1 上均返回 `virtual_relation_unsupported`。只改用完整拼写，或仅将主库普通表改名，各自恢复原生结果。

| 缩写 | 对照声明 | 当前布局核验的差异 |
| --- | --- | --- |
| `c=''` | `content=''` | SQLite 省去 `_content`，布局推导仍预期该表存在。 |
| `content='',contentless_d=1` | `content='',contentless_delete=1` | SQLite 生成的 `_docsize` 含 `origin`，布局推导按默认值核验。 |

每个 wheel 在每版运行库上各核查 8 种布局 × 3 项报表 × 3 个入口。每组 18 次误拒来自上述两种缩写，54 次对照与原生一致，直接适配器、公共 `query` 和注册 Query Skill 结果相同。逐项结果保存在同一私有归档的 `contentless-prefixes-*.jsonl`。后续将两个观察和外部内容、未索引列的相关形态一起处理。[SQLite FTS5 存储选项](https://www.sqlite.org/fts5.html#fts5_table_creation_and_initialization) · [后续补修](#sqlite-fts5-storage-option-semantics)

<a id="sqlite-fts5-storage-option-semantics"></a>

#### 统一 FTS5 存储选项及外部内容依赖（2026-12-02）

以 `9c7a70d7…` 为修前安装包。核对 SQLite 3.53.1 和 3.54.1 的实现及原生结果后，按 SQLite 的 ASCII 大小写折叠和声明选项匹配顺序统一解析。给定前缀在首个匹配项处确定含义，例如 `co` 是 `content`，`col` 是 `columnsize`，`content_` 是 `content_rowid`，`contentless_` 优先匹配 `contentless_delete`。空参数的 `c=` 与 `content=` 和显式空字符串采用同一语义。影子表布局和外部内容表名、行键均取自同一份解析结果。授权器继续在既有对象核验和授权范围内绑定外部表。项目原有的同拼写重复选项拒绝保持不变。[SQLite 选项解析源码](https://github.com/sqlite/sqlite/blob/version-3.54.1/ext/fts5/fts5_config.c#L219-L423) · [布局与依赖模型](../../../src/sql_safety_executor/database/sqlite_virtual.py)

磁盘夹具建好后关闭并重开，只授权 `aux.report`。各形态在两版原生 SQLite 上先断言以下业务预期，再用直接适配器、公共 `query`、注册 Query Skill 对比总数、正文非 NULL 数及完整投影。

| 形态 | 独立预期 |
| --- | --- |
| 无内容表（含显式和省略的空值） | 顺序行键 17、25、91，正文和标签都为 NULL，总数 3、正文非 NULL 数 0。 |
| 可删除的无内容表 | 插入并删除夹具行 43 后仍只返回上述三行，正文和标签都为 NULL。 |
| 保留未索引列的无内容表 | 三行正文都为 NULL。标签按行键依次为 `first`、NULL、`last`。 |
| 外部内容表 | 独立业务键依次为 17、25、91，物理 `rowid` 为 1、2、3。正文依次为 `bb`、NULL、`cc`，标签依次为 `first`、NULL、`last`，总数 3、正文非 NULL 数 2。直接读取外部表继续返回 `table_access_denied`。 |

每版新增 24 种布局，覆盖四组选项的全名／前缀、主库普通表同名／改名和空参数。修前安装包在各版有 13 项未通过、11 项通过，未通过项的原生业务预期均成立。未索引标签和独立业务键都能检出误用默认值。前批重复的 `locale` 参数已替换为带两种缩写的 RTree_i32 同名对照，并纳入对应改名对照。[磁盘测试及原生预期](../../../tests/test_fts_schema_identity_v383.py)

最终 v3.8.3 wheel 的 SHA-256 为 `6573dee5c70b374524560f86f387fff4782e92f5a4a700ef79622be190afb068`。两版沿用上一节记录的 Python 与 SQLite 源码标识，安装后逐项比对 86 个产品文件和包说明。各通过磁盘专项 **51/51**。每版新增样本恢复 13 项、11 项保持正确，共通过 216 次三入口业务断言和 16 次外部内容表直接读取拒绝断言。修前两版失败的 13 个样本相同，其中两项同名外部内容样本的首个入口拒绝码随 SQLite 版本不同。逐项比较及 JUnit 保存在 `local_archive/v383_review/sqlite_fts_option_semantics_20261202/semantic-tests/`。

同一 wheel 在两版复跑原 198 项，各 170 项与原生一致，28 项仍返回 `view_scope_unresolved`。与 `9c7a70d7…` 逐项一致，两版之间也无差异。双版本地 CI 专项各通过 **397/397**。逐项记录及 JUnit 保存在同一归档的 `candidate-6573dee5c70b/`。

SQLite 3.53.1 的完整本地发布矩阵通过 **7/7**。全量 Python 为 **4358 通过、4 项可选 MySQL 跳过**，其中与前一候选共有的 4336 个用例结果一致。SQLite stdio 语义、读取和写入，以及隔离 MySQL 8.0.46 的三个阶段均通过，4 项可选 MySQL 回归也在实库阶段另验通过。临时实例关闭，临时 schema 及数据已清理。报告见 `candidate-6573dee5c70b/release-20261202T222442+0800/`。

<a id="sqlite-fts5-report-coverage-review"></a>

#### 排名与声明补修前的 FTS5 报表复核（2026-12-03）

旧包 `9c7a70d7…` 与候选包 `6573dee5…` 分别使用 SQLite 3.53.1 和 3.54.1。在合成磁盘库上，按同版本原生预期核对直接适配器、公共 `query` 和注册 Query Skill。以下样本在四组中的结果逐项一致。这次定向复核单独计数；397 项专项和 7/7 发布验证均属 12 月 2 日批次。该批修前的 13 项失败按布局计，每项只记录首个失败的托管调用。

| 仍受限的业务形态 | 已核对的影响及对照 |
| --- | --- |
| 只授权报表视图，视图内部按 `rank` 取首条 | 默认配置的单库 FTS5 即可复现。两条记录同时命中，原生首条为 ID 91，报表行数为 1；三个入口读首条或计报表行数均返回 `table_access_denied`。显示得分能成功，按行键取首条会得到 ID 17。另一份夹具将视图定义改为按默认 `bm25()` 排序时返回 91。当时尚未定位内部判断，后续已查明排序内部读取的回调缺少外层来源标记，并完成[补修](#sqlite-fts5-ranked-report-and-declaration-fixes)。[SQLite 排名配置](https://www.sqlite.org/fts5.html#sorting_by_auxiliary_function_results) |
| FTS5 声明使用未加引号的数字样式名称 | `0xCAFE`、`1_000` 用作外部内容表名或业务键名时，原生能保留原名，受测报表被拒。它们也可作为 FTS5 用户列名：裸列名 `1_000` 在内部、外部内容表的受测读取均被拒；裸列名 `0xCAFE` 的内部内容表通过，外部内容表四种读取中三种被拒。对应的引号声明均通过。列名和选项值都经过通用 SQL 分词。 |
| 一个表声明两次 `prefix` 以建立两种长度的前缀索引 | SQLite 支持 `prefix=2,prefix=3`，项目保留的重复选项规则会使普通三行报表及两行前缀搜索均报 `virtual_relation_unsupported`。另一份使用 `prefix='2 3'` 的表定义在相同数据上通过。主库同名对象改名后结果一致。[SQLite 前缀索引](https://www.sqlite.org/fts5.html#prefix_indexes) |

这些成功对照使用维护者另建的表或视图。原夹具中只有报表视图获准，固定 Skill 的参数也无法改动该定义。三类均无调用方在原部署自主恢复的实测记录。若部署另有独立获准的等价报表，应在原连接核验结果、排序及完整性，再据此评估用户影响。[报表兜底验收准则](../../guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#report-recovery-evidence)

10 月的真实 Agent 任务验证了直接获准的 FTS5 根表搜索和排序。12 月的布局夹具只授权报表视图，检查总数、非空数及按 ID 排列的明细。原生对照中，即使省去外部内容表的索引填充，这三项结果仍然相同。选项拼写对照也始终沿用同一组带引号的外部表名和业务键名。两次验收各有独立价值，只有把用户的授权入口、存储定义和要交付的结果放在同一用例中，才能检出上述差异。[历史搜索任务](V3_8_2_COMPLETE_AGENT_EVAL_2026_10_21_ZH.md) · [当时的根授权](V3_8_2_READ_CAPABILITIES_2026_10_19_ZH.md) · [测试设计方法](../../guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#32-从用户任务设计测试假设)

<a id="sqlite-fts5-ranked-report-and-declaration-fixes"></a>

#### FTS5 排名报表与声明补修（2026-12-03）

用 `6573dee5…` 安装包保留修前证据。按优先级先修复只授权视图时的排名读取，再处理数字样式声明和重复 `prefix`。所有夹具使用独立的 SQLite 文件及明示授权，比较同版原生结果、直接适配器、公共 `query` 和已注册 Query Skill。

单库和附加库都观察到 SQLite 在按 `rank` 排序时另行准备读取 FTS5 根的内部查询。该查询的 `rowid`、`rank` 和根同名隐藏列回调带有实际 schema，来源字段为空。只在已核验并可由当前报表到达的 FTS5 根上接受这些内部读取。直接读未授权根、影子表或外部内容表，以及在同一查询中另行显式引用这些表，继续按原授权拒绝。三个入口分别作为新连接的首次业务查询，避免已初始化的连接掩盖失败。[排名授权](../../../src/sql_safety_executor/database/authorizer.py) · [SQLite 排名配置](https://www.sqlite.org/fts5.html#sorting_by_auxiliary_function_results)

排名夹具要求两条记录同时命中，原生相关性排序选出 ID 91，行键排序选出 ID 17。没有填充全文索引时，外部业务行仍存在，全文命中数为 0。声明夹具分别改变列名、外部内容表名和业务键的引号。前缀索引夹具同时检查三行普通读取和只命中两行的前缀搜索。旧布局参数直接指定预期结果，避免根据选项字符串反推业务真值。[SQLite FTS5 声明及前缀](https://www.sqlite.org/fts5.html#fts5_table_creation_and_initialization)

声明解析以原始参数片段读取 FTS5 裸词，用 SQL 分词定位声明边界。这样同时恢复 `0xCAFE`、`1_000` 和被 SQL 分词视为空白的裸名称字符。独立扩查还复现了带多个下划线的数字样式裸名、含不换行空格的 FTS 列名及外部名称，以及 `pre=2,PRE=3` 等重复前缀选项。前缀长度由 SQLite 累加，授权器所需的影子表布局和外部内容身份与前缀长度无关。同一拼写的存储选项重复仍按既有规则拒绝。[声明解析](../../../src/sql_safety_executor/database/sqlite_virtual.py) · [SQLite 前缀索引](https://www.sqlite.org/fts5.html#prefix_indexes)

新增的 11 项排名用例在修前两版各有 7 项失败、4 项通过。声明专项增加 31 项，两版同样各有 15 项失败、16 项通过。15 项分别是 11 个裸名布局和 4 个重复前缀布局。用例还核对两种前缀的业务结果。`ca*` 命中 17、91，`car*` 只命中 91，普通报表同时保留第 25 行的 NULL。[排名回归](../../../tests/test_fts_rank_reports_v383.py) · [声明回归](../../../tests/test_fts_schema_identity_v383.py)

合批 v3.8.3 wheel 的 SHA-256 为 `cf547403ed89fee5d2b06d9a77e7e5e0d619d36536f10a7240268a4ee6f67209`。在 SQLite 3.53.1 和 3.54.1 的独立安装环境逐文件校对包内容，并核对与上一批相同的运行库源码标识。将上节维护者的逐例回执按同版原生结果复跑，每版共 501 次三入口对照，结果如下。

| 每版的对照范围 | 恢复 | 原有正确结果保持 |
| --- | ---: | ---: |
| 单库排名、附加库按相关性取首条及排序投影 | 60 | 126 |
| 外部内容表名、独立行键及 FTS5 列的数字样式名称 | 69 | 99 |
| 重复前缀声明及合并拼写对照 | 24 | 24 |
| 高亮、摘要、各类外部内容以及显式默认 `bm25()` 排序 | 0 | 99 |
| 合计 | 153 | 348 |

逐项结果及汇总归档于 `local_archive/v383_review/sqlite_fts_report_compatibility_20261203/candidate-cf547403ed89/replayed-reports/`。

本地构建使用项目允许的离线 Hatchling 1.27.0。与使用 1.32.4 的前一 wheel 比较，运行文件仅 `authorizer.py` 与 `sqlite_virtual.py` 变化，包说明正文和依赖声明一致。打包元数据另有生成器、元数据版本及对应清单差异。

相邻问题单独复验。每版 12 种排名配置用三个入口核对，共 36 次均与原生一致，其中加权排名、降序、嵌套视图、零命中等 9 种配置由拒绝恢复。每版另有 54 个合法声明通过布局与对象身份核对，其中 33 个在旧包上不一致。真实报表使用含 `U+00A0` 的 FTS 列、外部内容表和行键时，每版裸名的 18 次旧误拒均恢复，18 次引号对照保持正确。这些补查分别归档于 `rank-neighbors/` 与 `declaration-neighbors/`。

本地安装版双版本 CI 专项各 **439/439**，较前批新增 42 项，原 397 个用例逐项通过。两版各复跑原 198 项报表，170 项仍与原生一致，28 项仍因来源歧义返回 `view_scope_unresolved`，无新增差异。原始 JUnit 和逐项差异位于 `candidate-cf547403ed89/`。

同一 wheel 在 SQLite 3.53.1 的完整本地发布矩阵为 **7/7**。Python 全量 **4400 通过、4 项可选 MySQL 集成测试跳过**，与前一候选共有的 4362 个用例结果一致。4 项 MySQL 集成测试在隔离 MySQL 8.0.46 阶段另验通过，临时实例及 schema 已清理。核对报告的运行文件、验收输入、依赖及 14 个附件散列。报告位于 `candidate-cf547403ed89/release-20261203T041348+0800/`。

<a id="sqlite-fts5-vocabulary-collision"></a>

#### 同名 fts5vocab 与附加库报表（2026-12-03）

只授权 `aux.report`，报表只读取附加库的 FTS5 全文表，主库的同名 `fts5vocab` 词汇表使用独立索引。在复现的连接初始化顺序下，SQLite 查找未限定的 FTS5 根名时会先命中主库词汇表。内置 `fts5vocab` 没有影子表回调，附加库目标根的五张内部表因此被标为 `table`。只改词汇表名称时，五张表均标为 `shadow`。修复在原目录核验中识别内置 `fts5vocab`，仍在同一读事务核验实际获准 FTS5 根和内部表的存储定义。未获准词汇表或目标 FTS5 根的直接读取仍按授权拒绝。[SQLite 词汇表模块](https://www.sqlite.org/fts5.html#the_fts5vocab_virtual_table_module) · [目录核验实现](../../../src/sql_safety_executor/database/authorizer.py)

最终候选 wheel SHA-256 为 `1cfe94b11ee1ab73128104c282459759a54760e03bb7636bc7f48db9ea07c71f`。以 `cf547403…` 为直接前批，在 SQLite 3.53.1、3.54.1 分别对照直接适配器、公共 `query` 和注册 Query Skill。每版恢复同名布局的 12 次读取，改名布局的 12 次仍与原生一致。普通报表返回 ID 17、25、91 和总数 3，排名报表返回 ID 91 和总数 1。四个新增回归用例在旧包每版 2 失败、2 通过，最终包两版各 4/4。记录位于 `local_archive/v383_review/sqlite_fts_vocab_20261203/`。[回归用例](../../../tests/test_fts_schema_identity_v383.py)

双版本地安装专项各 **443/443**，原 439 个用例逐项通过。两版各复跑原 198 项报表，170 项与原生一致，28 项维持 `view_scope_unresolved`，与前批相比无新增差异。两个 wheel 的运行文件仅 `authorizer.py` 有变化。

同一 wheel 在 SQLite 3.53.1 的完整本地发布矩阵为 **7/7**。Python 全量 **4404 通过、4 项可选 MySQL 集成测试跳过**。与前一候选共有的 4404 个用例结果一致，新增 4 项通过。4 项 MySQL 测试在隔离 MySQL 8.0.46 阶段另验通过，临时 schema 及实例已清理。报告和 14 个附件散列已核对，目录为 `candidate-1cfe94b11ee1/release-20261203T045612+0800/`。

工作区 `server.toml` 所用的 `connections.toml` 中，10 个 SQLite 别名均配置单文件路径，未见附加库参数或显式 `aux.*` 读取授权。这个配置核对只覆盖工作区配置，无法确认外部宿主或自定义运行代码是否另行附加数据库。

<a id="sqlite-fts5-other-module-collisions"></a>

#### 六种同名虚表的修前复核（2026-12-03）

保持 `1cfe94b…`、数据和 `aux.report` 授权相同，改变主库中报表从未引用的虚表名称。下表是文件重开后、此次连接初始化顺序下的结果。普通报表应返回 ID 17、25、91 和总数 3；按相关度取首条的报表应返回 ID 91 和总数 1。

| 主库同名内置模块 | SQLite 如何识别后缀 | 附加库默认 FTS5 布局的目录分类 |
| --- | --- | --- |
| `dbstat`、`fts3tokenize`、`fts4aux` | 模块没有 `xShadowName` 回调 | 五张内部表均为 `table` |
| `geopoly` | 复用 RTree 的回调，只识别 `node`、`parent`、`rowid` | 五张均为 `table` |
| `fts3`、`fts4` | 回调认可的后缀与 FTS5 部分重叠 | `_content` 和 `_docsize` 为 `shadow`，其余三张为 `table` |

SQLite 在这条初始化路径上以未限定 schema 的根名找到主库对象，再用该对象所属模块的回调判断后缀。MCP 看到任一预期内部表被列为普通表，就要求核验遮挡该根的对象及目标 FTS5 存储布局。旧包尚未识别这六个同名模块，三个读取入口因此返回 `virtual_relation_unsupported`。已验证的权限和存储边界见同名词汇表一节。[SQLite 对影子表回调的说明](https://www.sqlite.org/vtab.html#the_xshadowname_method) · [项目目录核验实现](../../../src/sql_safety_executor/database/authorizer.py)

SQLite 3.53.1 正式受测构建中，六种模块 × 四个报表结果 × 三个入口，共 72 次同名误拒；仅改主库对象名的 72 次对照均符合原生。上一包 `cf547403…` 在这六种布局的逐例结果相同。已修复的 `fts5vocab` 在两版正式受测构建均通过。

正式受测的 3.54.1 构建没有注册这六个模块。另用同一份 3.54.1 归档源码生成临时运行库，启用相应内置模块，核对 `sqlite_source_id()`、`PRAGMA module_list` 和编译选项后复跑同一 wheel。六种布局再次得到 72 次同名误拒、72 次改名通过，目录分类与 3.53.1 逐项一致。这项独立复核单独计数，前节的 443 项专项及 7/7 发布结果仍归原构建。[SQLite 模块清单](https://www.sqlite.org/pragma.html#pragma_module_list)

目前只有合成夹具确认任务受阻，尚未确认在用业务报表受影响。给无关的主库对象改名需要维护者更改数据库，原有权限下的调用方尚无已验证的等价入口。后续按一项兼容问题跟踪，验收同时覆盖全部为 `table` 和部分为 `shadow` 的布局，并记录每个测试构建实际注册的模块。[调用方影响评估](../../guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#report-recovery-evidence)

**新增 CI 用例的修前基线。** 安装包 `1cfe94b…` 在 3.53.1 和启用六种模块的 3.54.1 上各通过 459 项、失败 16 项。原有 443 项及新增的 16 个改名对照均通过。16 个同名用例均在读取获准报表时失败。其中 12 个覆盖六种模块的普通报表与排名报表，另 4 个覆盖 FTS3/4 分别搭配 `columnsize=0`、`content='',contentless_delete=1` 的 FTS5 搜索，后者应返回 ID 17、91 和计数 2。精简 3.54.1 构建通过 443 项，因缺模块明确跳过 32 项。最低版 CI 作业要求六种模块全部注册；缺少任何一种会在运行回归前报错。修后应使用新 wheel 重新取得结果。[安装包回归](../../../tests/test_fts_module_collisions_v383.py) · [复跑方式](../../../scripts/validation/README.md#sqlite-authorizer-compatibility)

**相邻对照。** 两个另附的数据库各有一个同名 `fts5vocab`，实际读取连接还建有同名 TEMP 普通表。改变附加顺序后，两版各 12 组报表结果在适配器、公共 query 和注册 Query Skill 均与原生相同。另在 3.53.1 上用新连接分别以公共 query、Query Skill 首次读取，FTS3/4 同名时 8 次均拒绝，仅改主库名称后 8 次均返回预期结果。

<a id="sqlite-fts5-mixed-shadow-collisions"></a>

#### 同名内置虚表与混合影子表分类（2026-12-03）

同名核验按 SQLite 首个命中的对象及该模块实际识别的后缀判断。普通表、视图以及内置 `dbstat`、`fts3tokenize`、`fts4aux`、`fts5vocab` 无影子后缀。RTree、RTree_i32 和 `geopoly` 认可 `_node`、`_parent`、`_rowid`，与 FTS5 的后缀无交集。FTS3/4 认可 `_content`、`_docsize`、`_segdir`、`_segments`、`_stat`，其中前两项也用于 FTS5。[SQLite 影子表回调](https://sqlite.org/vtab.html#the_xshadowname_method) · [目录核验实现](../../../src/sql_safety_executor/database/authorizer.py)

预期内部表仍有 `table` 标记时，核验其后缀是否可由较早的同名对象解释。随后在同一读事务内核验实际获准的限定 FTS5 根、声明所需要的完整内部表集合及每张表的磁盘定义，包括被标为 `shadow` 的成员。目录查找预算及操作超时沿用原路径。遇到无法识别的同名模块，或目录和磁盘定义无法支持证明时，仍返回 `virtual_relation_unsupported`。

只授权 `aux.report`。普通报表的明细为 ID 17、25、91，计数 3，按相关度取首条为 ID 91，计数 1。FTS3/4 同名且附加库使用 `columnsize=0` 时，内部表省去 `_docsize`。使用 `content='',contentless_delete=1` 时省去 `_content`，并且 `_docsize` 含 `origin INTEGER`。这两类搜索都返回 ID 17、91，计数 2。直接适配器、公共 `query` 和注册 Query Skill 核对相同结果。未授权的主库同名对象、附加库 FTS5 根和内部表直接读取仍须拒绝。[32 个磁盘回归](../../../tests/test_fts_module_collisions_v383.py)

验收使用 v3.8.3 wheel，SHA-256 为 `6fa4ae48038db7c0e4c0c37878b6673a93223ec390d9ded41935cd809fa41b74`。各安装环境逐字节核对了 90 项 wheel 内容。全模块 3.53.1 和 3.54.1 的实载模块均为 `dbstat`、`fts3`、`fts3tokenize`、`fts4`、`fts4aux`、`fts5`、`fts5vocab`、`geopoly`、`rtree`、`rtree_i32`。精简 3.54.1 实载 `fts5`、`fts5vocab`、`rtree`、`rtree_i32`。全模块与精简 3.54.1 使用相同的源码标识。全模块共享库的 SHA-256 为 `deb0991adf61592842dcf2c31cebe8895c7ae0aff2d90ced7588eb97c67ef57a`。构建参数、源码标识、模块清单及缺模块诊断归档于 `local_archive/v383_review/sqlite_fts_module_collisions_20261203/runtime/`。

全模块两版安装专项各通过 **475/475**。以 `1cfe94b…` 为基线，其中 16 个同名误拒恢复，16 个改名对照继续通过。两版各复跑原 198 项报表，170 项继续与原生一致，28 项仍返回 `view_scope_unresolved`，与前批逐项一致。另对正常的 FTS4 同名混合目录跟踪事务，两版都在同一个 `BEGIN` 与 `ROLLBACK` 间核对五张实际内部表并执行获准报表。改变其中的 `_docsize` 磁盘定义后，两版均在执行报表前拒绝。JUnit、逐项差异和事务对照分别见同一归档的 `candidate-6fa4ae48038d/`、`baseline/` 和 `snapshot-review/`。

精简 3.54.1 使用同一 wheel 跑专项，**443 项通过、32 项因缺少模块跳过**。缺少 `dbstat`、`fts3tokenize`、`fts4aux`、`geopoly` 各跳过 4 项，缺少 `fts3`、`fts4` 各跳过 8 项。开启 `--require-fts-collision-modules` 时，运行库检查报告这六个缺失模块并退出。精简构建记录与全模块验收分别保留。

同一 wheel 在全模块 SQLite 3.53.1 的完整本地发布矩阵通过 **7/7**。全量 Python **4436 项通过、4 项可选 MySQL 集成回归跳过**。与前批共有的 4408 个用例结果一致，新增 32 项通过。4 项 MySQL 集成回归在隔离 MySQL 8.0.46 阶段另验通过，临时 schema 及实例已清理。已核对报告的运行文件、验收输入和 14 个附件散列。完整报告存于 `candidate-6fa4ae48038d/release-20261203T060939+0800/`。

<a id="sqlite-fts5-peer-without-parentheses"></a>

#### 同名虚表的无括号声明补修（2026-12-03）

上述 32 项回归都用带括号的声明创建主库对象。全模块 SQLite 3.53.1、3.54.1 均接受 `dbstat`、`fts3tokenize`、`geopoly`、`fts3`、`fts4` 省略整个参数列表。两版的 `fts4aux` 均要求参数。数据库关闭重开后，只授权 `aux.report`，固定数据、报表 SQL 和授权，核对普通明细 ID 17、25、91 及计数 3。每格计五种模块、两个结果、三个入口，共 30 次读取。[SQLite 虚表声明语法](https://www.sqlite.org/vtab.html#usage)

| 主库声明 | 较早候选 `1cfe94b…`，每版 | 上一候选 `6fa4ae48…`，每版 | 本次候选 `def8ddfd…`，每版 |
| --- | --- | --- | --- |
| 同名，省略括号 | 30 次拒绝 | 30 次拒绝 | 30 次与原生一致 |
| 同名，只补空括号 `()` | 30 次拒绝 | 30 次与原生一致 | 30 次与原生一致 |
| 保留无括号声明，只改主库对象名 | 30 次与原生一致 | 30 次与原生一致 | 30 次与原生一致 |

修前拒绝码均为 `virtual_relation_unsupported`。现在从 `USING` 后读取模块名，实际 FTS5 根的声明仍须通过参数列表及列定义校验。授权器继续在同一读事务核验获准视图指向的 FTS5 根与所需内部表的磁盘定义。15 个新增专项用例覆盖上表的五种模块和三种布局，核对直接适配器、公共 `query`、注册 Query Skill 的结果，以及直接读取未授权主库对象、FTS5 根和内部表的拒绝。[模块名读取](../../../src/sql_safety_executor/database/sqlite_virtual.py) · [磁盘夹具](../../../tests/test_fts_module_collisions_v383.py)

v3.8.3 安装 wheel SHA-256 为 `def8ddfda74fcc49a9199d82adb39be65a6bad1a75010ece5c918596d3b71190`。两版 SQLite 的来源和已加载模块与上一批全模块构建一致。逐项回放核对了 90 个安装文件，与上一候选相比仅模块声明解析文件和 wheel 的 `RECORD` 内容变化。原始记录位于本地归档 `sqlite_fts_optional_vtab_declaration_20261203/candidate-def8ddfda74f/`。

| 同一 wheel 的本地专项 | 结果 |
| --- | --- |
| 全模块 SQLite 3.53.1 | 490/490 通过，与上一候选共有的 475 项结果一致 |
| 全模块 SQLite 3.54.1 | 490/490 通过，与上一候选共有的 475 项结果一致 |
| 精简 SQLite 3.54.1 | 443 项通过，47 项因缺模块跳过，含新增的 15 项。要求全模块时准确报告六个缺失模块 |
| 两版原有 198 项逐例对照 | 每版 170 项符合原生，28 项继续按来源歧义规则拒绝。与上一候选逐项一致 |

同一 wheel 的完整本地发布矩阵通过 **7/7**。全模块 SQLite 3.53.1 的 Python 回归 **4451 项通过、4 项可选 MySQL 回归跳过**。共有的 4440 项与上一候选逐项一致，新增 15 项均通过。4 项可选测试随后在隔离 MySQL 8.0.46 阶段全部通过，临时库和实例已清理。已核对 86 个运行文件、175 项验收输入及 14 个报告附件的散列。最终报告位于本批归档的 `candidate-def8ddfda74f/release-20261203T202202+0800/`。此次为本地工作区验收。

本地 Pyright 使用同一组依赖比较上一候选的安装代码和当前源码。两边均在 `skills/catalog.py` 报出相同的两项 `yaml.constructor` 属性诊断，SQLite 声明解析无新增诊断。

#### 相邻声明复查

在相同磁盘报表中以 `dbstat` 为主库同名对象，在每个 SQLite 版本上用两份安装 wheel 各核对 96 次报表入口。无 BOM 的七组声明覆盖模块名大小写、四种引号、行注释、块注释及带括号对照。本次候选的 42 次读取均符合原生结果，上一候选有 6 次通过。保留 BOM、仅改主库对象名的两组对照前后各通过 12 次。

模块名前出现 U+FEFF 时仍有独立误拒。同名的七种写法在修前和本次 wheel 上各有 42 次返回 `virtual_relation_unsupported`，有括号和无括号均可复现。SQLite 在词首把 BOM 当作空白，该候选的分词可把它保留在模块名中或返回为独立 token。修复时需区分词首空白与名称内部的实际字符。原生结果始终为 ID 17、25、91 及计数 3。原始回执位于同批归档的 `declaration-adjacent/`。[SQLite 分词实现](https://www2.sqlite.org/matrix/ev/src/tokenize.html#L574)

**2026-12-13 更新。** 上述 BOM 误拒已在 v3.8.4 修复。本节中各 v3.8.3 候选的版本、失败数和散列仍对应当时的安装包。最终合批另见 [v3.8.4 安装包验收](V3_8_4_SQLITE_FTS5_2026_12_13_ZH.md) 和[历次 SQLite 修复回顾](../../architecture/V3_8_4_SQLITE_REVIEW_ZH.md)。
