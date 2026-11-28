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

#### 同类复查中确认的独立待办

| 场景 | 基线复现与授权边界 | 状态 |
| --- | --- | --- |
| 同一个存储视图内，CTE `x` 从 CTE `q` 读取并计算 `COUNT(1)`，`q` 从内层视图读取 | 仅授权外层时，两版均报 `table_access_denied`。带 UNION 和去掉 UNION 的简化案例原生分别返回 4 和 2。SQLite 将补充空列读取归到 `x`，需要核验实际的词法引用。 | 双版本专项通过。[跨 CTE 补修](#sqlite-stored-cte-count-fix) |
| 只授权一个从 `main.sqlite_schema` 读取 `name` 的无过滤视图 | 两版都能读出 `approved` 和 `orders`。原生 `COUNT(*)`、`COUNT(1)`、`SUM(1)` 均为 2。受管查询在 3.45.1 返回 2，在 3.53.1 误报 `table_access_denied`。已有带 `WHERE type='table'` 的用例会读取过滤列。[目录视图用例](../../../tests/test_external_read_review_v382.py) | 待补修。 |
| SQLite 3.45.1 的非执行触发器 `EXPLAIN`，触发器从已授权 JSON 视图读取 `COUNT(*)` | `json_each` 和无列过滤的 `json_tree` 均报 `view_scope_unresolved`。该回调无 schema，来源为触发器。3.53.1 的带 schema 回调通过。普通表、FTS5 和直接在触发器中调用 JSON 模块的对照通过。 | 待补修。 |

<a id="sqlite-persistent-denial-audit"></a>

#### 持续拒绝样本审计（2026-11-29）

对上文的 900 个用例固定夹具和外层视图授权，使用同一份安装 wheel 在两个 SQLite 版本上逐项核对。下表按首个拒绝原因计数，每个用例在每版只计一次。[本批 wheel 清单](evidence/sqlite_nested_union_view_20261129/manifest.json)

| 受管结果及授权预期 | SQLite 3.45.1 | SQLite 3.53.1 |
| --- | ---: | ---: |
| 按授权应允许，返回行与原生 SQLite 一致 | 642 | 610 |
| 查询层与存储视图内的 CTE 同名，按来源歧义限制拒绝 | 120 | 120 |
| 底表含真实空名列，按列身份歧义限制拒绝 | 138 | 170 |

两版共同拒绝 258 项，仅 3.53.1 拒绝的 32 项均为有真实空名列时的 `COUNT(*)`。将同名的查询层 CTE 改名后，两版各恢复 90 项，其余 30 项仍触发空名列限制。对表中最后一组使用相同数据、没有空名列的配对夹具，两版分别恢复 138 项和 170 项。未授权物理依赖、无关视图分支和真实空名列另有边界对照，两版各 6 项通过。

这 900 项中的拒绝均符合已记录的两项歧义限制。上表未涵盖的三个独立误拒另按[逐项清单](#sqlite-count-source-open)验收。[歧义处理约定](../../security/DESIGN_RISK_REGISTER_ZH.md) · [复查方法](../../../scripts/validation/README.md#sqlite-authorizer-compatibility)

### 三项来源与目录误拒的分步补修（2026-11-29）

`9330a43` 封存上述两批视图计数补修及其验收记录。以该提交对应的正常安装 wheel 为比较基线。版本仍为 v3.8.3，SQLite 最低版本保持现行要求。

<a id="sqlite-stored-cte-count-fix"></a>

#### 1. 存储视图内跨 CTE 聚合

在 3.45.1 和 3.53.1 的基线 wheel 中，仅授权外层视图时，简单和 `UNION ALL` 夹具通过 MCP `query` 均误报 `table_access_denied`。修订从已有 SQL 分析保留存储视图内实际发生的词法引用，将补充回调的 CTE 来源绑定到唯一的所属视图和声明，并沿 `x → q → 内层视图` 核验依赖。每种来源仍使用同一读快照的列目录证明。

修后两版的 `query` 和 Query Skill 读取外层视图结果列，分别返回 **2／4**，与原生一致。实际空名列、同名来源、同视图内无关兄弟 CTE 和未获授权的底表仍受原授权边界约束。已有 900 项矩阵逐例结果与基线一致。目录视图和旧版触发器计划继续按公开待办顺序跟踪。[专项回归](../../../tests/test_sqlite_cte_count_v382.py)
