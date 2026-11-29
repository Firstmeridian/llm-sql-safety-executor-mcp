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
