# v3.8.4 开发回顾：为什么获准的 SQLite 报表会被拒绝

用户只获准读取附加库的视图 `aux.report`。在一组复现数据中，原生 SQLite 返回 ID 17、25、91，计数为 3。给主库一张报表从未引用的虚表改名，旧版 MCP 的结果就从拒绝变为这三行。**报表 SQL、数据、授权都相同，为什么结果会变？**

执行器还要判断 SQLite 在准备语句时报告的底层读取，是否属于这份获准报表。它为此查看视图依赖、数据库目录和虚表声明。主库对象的名称恰好影响了 SQLite 对附加库内部表的分类。理解这条读取路径，就能把先前的计数修复和这次的全文检索修复串起来。[磁盘文件复现](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-other-module-collisions)

## 从一次计数看三种证据

假设用户请求 `SELECT COUNT(*) FROM report`，视图内部还引用了另一层视图。评审时可以从三个问题入手。

| 问题 | 证据 | 容易漏掉的情况 |
| --- | --- | --- |
| 用户获准读什么？ | 连接配置和当前语句实际引用的对象 | 获准读取外层视图，直接读取底表仍需单独授权 |
| 哪个对象引发了这次读取？ | SQLite 编译语句时的授权回调、视图定义和 CTE 之间的引用 | 回调可能只给出外层视图或局部 CTE 的名称 |
| 数据库里实际是哪一个对象？ | 同一读快照中的 schema、对象类别、列和存储定义 | 主库与附加库可以有同名对象，空字符串也可以是真实列名 |

SQLite 为不取列值的表发出 `SQLITE_READ` 回调时，列名为空字符串。加上 `WHERE type = 'table'` 后，查询需要读取 `type`，即使最后仍然只返回一个数字，授权器收到的证据也可能改变。这解释了带过滤条件的目录视图为何能通过，而去掉过滤条件后同一类计数却曾被拒绝。[SQLite 授权回调](https://sqlite.org/c3ref/set_authorizer.html) · [目录视图对照](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-unfiltered-catalog-count-fix)

## v3.8.3 的四次提交分别解决了什么

最初的 45 项失败由 GitHub Actions 暴露。把 Apps 提交和它的父提交分别放到两套运行环境，两份源码在 SQLite 3.45.1 上均通过，在 3.53.1 上均失败。复现时，新版回调多给出了目标库名，旧实现却依赖该字段缺失。[云端失败与提交对照](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#云端失败与提交对照)

| 提交 | 修复思路 | 判断是否修好的例子 |
| --- | --- | --- |
| `da756c0` | 识别带 schema 的补充读取，结合视图依赖和列目录核验身份 | 已获准的视图计数恢复，真实空名列仍需核验 |
| `9330a43` | 沿嵌套视图的依赖追踪到普通表、JSON 或 FTS5 来源 | 只授权外层五行报表，`COUNT(*)`、`COUNT(1)`、`SUM(1)` 均得 5 |
| `3e43f4e` | 把存储视图内的局部 CTE 绑定到它所属的定义，沿 `x → q → 内层视图` 核对引用 | 简化报表得 2，保留 `UNION ALL` 的报表得 4 |
| `d259cf0` | 修复目录别名、跨库计数及触发器引用 JSON 视图的非执行计划，确定 SQLite 后端下限 | 两个目录视图分别计数得 `(3, 2)`，交叉连接得 6。受管 `EXPLAIN` 生成计划，夹具数据保持原值 |

SQLite 后端要求 **MCP 所用 Python 实际加载 SQLite 3.53.1 或以上**。低于下限时，首次取得 SQLite 连接会在打开文件前返回 `sqlite_runtime_unsupported`。混合部署中的 MySQL 别名可独立工作。新版提供的 schema 有助于区分同名目标，但仍需核验各自的授权来源。部署时还要核对模块清单，两个 3.54.1 构建的源码标识可以相同，实际注册的模块却不同。[部署要求](../guides/CONFIGURATION_ZH.md) · [跨库计数](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-multi-schema-catalog-count-review) · [构建对照](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-other-module-collisions)

## v3.8.4 为什么还要核对 FTS5 的磁盘声明

FTS5 用一张虚表提供全文检索，在内部用多张普通表存放索引和内容。这些内部表称为**影子表**。例如，`documents` 可能有 `documents_content` 和 `documents_docsize`。重开文件时，SQLite 可能先找到另一个库里的同名对象，再用它所属模块认识的后缀判断哪些表属于影子表。于是，同一份 FTS5 存储在目录里可能全部显示为普通表，也可能一部分标为 `table`，另一部分标为 `shadow`。

SQLite 3.55.0 改为在目标 schema 内查找根。相同文件的目录标记可以从一部分 `table` 变为全部 `shadow`。旧实现用“有普通表标记”决定是否核验各表定义。这个条件同时受文件、运行库和另一个库的对象影响。即使所有成员都标成 `shadow`，内部表也可能多出一列，而 `COUNT(*)` 仍能给出正确的数字。[3.54.1 源码](https://github.com/sqlite/sqlite/blob/version-3.54.1/src/build.c#L2655-L2667) · [3.55.0 源码](https://github.com/sqlite/sqlite/blob/version-3.55.0/src/build.c#L2693-L2717)

现在，对纳入授权依赖的 FTS5 根，执行器一律在同一读事务核对根、声明要求的内部表集合及各表磁盘定义，并执行报表。遇到普通表标记时还要解释前序库的同名对象。声明没有使用的后缀可能属于无关表或显式外部内容源，按各自身份处理。重新核验共享原请求的目录预算和超时。若多个可达视图或局部 CTE 重名，回调来源仍无法唯一归属，执行器会返回 `view_scope_unresolved`。[读取契约与分工](SQLITE_READ_CONTRACT_ZH.md) · [三版本对照](../validation/v3.8/V3_8_4_SQLITE_355_2026_12_19_ZH.md) · [历史混合分类实测](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-mixed-shadow-collisions)

这次声明解析还涉及几种不同的语义。每项都可以用能区分错误实现的数据验证。

| 需要保留的语义 | 能检出错误的业务断言 |
| --- | --- |
| 存储选项、外部内容表和行键使用同一份解析结果 | 外部业务键是 17、25、91，物理行号是 1、2、3。断言实际返回的业务键，并核对无内容表保留的未索引列 |
| 名称保留原始拼写，重复的 `prefix` 指令可以累加 | 对 `0xCAFE`、`1_000` 等名称执行实际检索。分别验证短、长前缀命中的 ID |
| 按相关度排序可能引发额外的内部读取 | 两条记录都命中，按行键取首条是 17，按相关度应是 91。保留外部业务行、清空测试索引时应为零命中 |
| 虚表模块名、参数列表、名称内部的字符各有自己的语法 | 对支持零参数的模块，省略括号与写 `()` 都要测。把 U+FEFF（BOM）放在模块名前作分隔时应识别模块，放在名称内部时应保留原名 |

历史候选 `def8ddfd…` 已修复无括号声明。扩查只改动 `USING` 与模块名之间的分隔字符，两个受测 SQLite 版本仍各出现 42 次误拒。旧用例覆盖了大小写、引号和注释，却一直假定通用分词器能准确定位模块名。[声明解析](../../src/sql_safety_executor/database/sqlite_virtual.py) · [无括号和 BOM 的修前证据](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-peer-without-parentheses) · [SQLite 虚表语法](https://www.sqlite.org/vtab.html#usage)

### 同一份报表的两次复查

最早的 32 个模块用例始终用 `模块名(参数)` 生成声明。即使模块清单完整，所有用例都顺带给了解析器一对括号。加上无括号对照后，还要验证它如何定位模块名。v3.8.4 从 SQLite 保存的声明原文识别表名、`USING` 和模块名，保留原文中参数的位置。两个全模块运行库各恢复 42 次读取。对照还把 U+FEFF 放在 `USING` 前和参数列表前，确认这两处也能正确分词。

另一处遗漏来自建库方式。以前总是显式创建一个同名对象。实际上，主库建立全文表 `glossary` 时，SQLite 会自动创建 `glossary_content`。若附加库恰好用 `glossary_content` 作为自己的全文表名，主库先找到的就是一张影子表。它自身是存储表，没有虚表模块来识别另一个库的影子表后缀。执行器现在也能解释这种分类，并逐项核对附加库的存储。3.53.1 上受影响的搜索重新返回 17、91，计数为 2。受测的 3.54.1 在修前就得到了这组结果。[双版本对照与验收范围](../validation/v3.8/V3_8_4_SQLITE_FTS5_2026_12_13_ZH.md)

<a id="fts5-repeat-coverage"></a>

### 为什么漏掉了同值重复的选项

2026-12-13 复查时，只把 `columnsize=1` 或 `detail=full` 在同一声明中再写一次。SQLite 3.53.1 和 3.54.1 都能建表，重开后检索 `sun` 得到 ID 17、91，计数 2。只授权 `aux.report` 时，v3.8.3 对照包 `def8ddfd…` 和 v3.8.4 验收包 `8ae28624…` 的直接适配器、公共 `query` 和注册 Query Skill 都返回 `virtual_relation_unsupported`。单次声明通过。两包都在比较值之前拒绝这两个选项的同拼写重复声明，这条规则在 BOM 补修前已经存在。

[存储选项调整](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-storage-option-semantics)明确保留了旧规则。[支持重复前缀](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-ranked-report-and-declaration-fixes)时，我们单独验证了 `prefix=2,prefix=3` 的累加效果。对其他选项，提交 `9998793` 中的重复声明测试用 `columnsize=0,columnsize=1` 断言解析器仍然拒绝。这只能证明保留了原有行为。同一值重复是否也应拒绝，当时没有独立核实。

[两组声明检查](../validation/v3.8/V3_8_4_SQLITE_FTS5_2026_12_13_ZH.md#解析检查与实际报表分开计数)也都固定了这个条件。8,640 种组合改变的是声明头，FTS5 的参数始终是 `(body)`。每版 680 个可建定义虽包含选项组合，`columnsize` 和 `detail` 却各自最多出现一次。换一版 SQLite 复跑同一批输入，仍然触发不了第二次声明的判断。

这次把同一条规则下的所有选项分开核对，发现另有四种布尔设置受到影响。修复先按 SQLite 的匹配顺序确定选项，再核对该选项的全部赋值。这样既能接受等价重复，也能识别夹在两次同值赋值之间的冲突。见[实现](../../src/sql_safety_executor/database/sqlite_virtual.py)、[受影响报表及反例](../../tests/test_fts_schema_identity_v383.py)和[独立验收](../validation/v3.8/V3_8_4_SQLITE_FTS5_2026_12_13_ZH.md#fts5-equivalent-options)。

## 下次怎样更早发现

原有 900 个样本都只授权一个外层视图。即使出现 `UNION ALL`，两支也引用同一个内层视图。十个迁移副本又都没有附加库。它们能覆盖许多查询写法，却无法检验一条语句中两个对象各自凭什么获准。开发、测试和复核共用同一套夹具时，容易同时漏掉相同的条件。[覆盖范围复盘](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-count-coverage-design)

1. **先写一个能失败的业务断言。** 例如，跨库报表要分别断言两侧各有 2 行和 3 行。只核对交叉连接总数 6，交换两侧也能通过。
2. **加一对答案应当相同的用例。** 固定报表、数据和授权，只给一个无关对象改名。重开磁盘文件，从公共 `query` 和注册 Query Skill 分别读取。再核对直接读取未获准的底表仍被拒绝。
3. **核对实际跑过的环境。** 用同一份安装 wheel 记录 SQLite 版本、源码标识和 `PRAGMA module_list`。每种要覆盖的可选模块至少在一个构建中实际运行。精简构建的跳过项单列。[安装包验证入口](../../scripts/validation/README.md#sqlite-authorizer-compatibility)
4. **追问旧断言的依据。** 为通用规则增加例外时，一并审查其余受影响类别。对重复选项，分别核对单次、同值重复、异值重复和可累加的情形。根据授权判断能读什么，用受测 SQLite 核对能否建表和实际含义。加入非默认值，如两次 `columnsize=0`，除核对命中行外，还要确认磁盘和解析结果都没有 `_docsize` 表。只测默认值会放过丢弃选项的实现。

5. **区分产品承诺与实现信号。** 用一张手工写出的预期表，标明每例证明业务答案、授权边界、存储身份或事务范围中的哪一项。将“正确返回标签”“拒绝无法验证的定义”“核验与执行在同一读事务”分开验收。SQLite 的目录标记、回调次序和调用次数可帮助解释差异。除非某个信号本身就是契约，否则不要把它当作唯一通过条件。
6. **交叉检查创建端和读取端。** 固定读者、改变创建文件的引擎，再固定文件、改变读者。验证旧文件升级后执行迁移和已发生异常后再升级两条路径。独立重跑直接读取拒绝对照，让首条业务断言失败时仍能判断其他边界。每次扩充矩阵先问哪项错误会被新断言检出，再决定是否保留相似样例。

## 用户能否继续完成报表

只有拒绝回执时，向用户说明“本次未取得报表结果”。测调用方兜底时，先验证原连接和原授权范围内确有可用的等价入口，再检查期间、重复行、NULL、排名、截断和快照要求。含空值的两组数据，`COUNT(*)` 可以是 `(2, 3)`，改为 `COUNT(n)` 却得到 `(1, 2)`。维护者改名或重建视图之后的成功，归入修复验证。

固定 Query Skill 只能传入声明的参数。若唯一获准的视图仍被拒绝，就把任务记为受阻。要判断 Agent 能否自主恢复，保留真实的首次拒绝、它自行选择的后续调用、完整回执和最终答案。指定替代报表的测试只证明该路径可用。[调用方实测](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-caller-recovery-review) · [验收方法](../guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#report-recovery-evidence)

在[调用方回归](../../tests/test_external_read_review_v382.py)中，销售和退货明细视图都使用了名为 `detail` 的局部 CTE。合并查询因来源有歧义被拒，调用方没有拿到行数。随后从预先获准的汇总 Skill 取得销售 2 行、退货 3 行，重复行和 NULL 都计入。这个例子依赖另一个已获授权的报表。前面只授权 `aux.report` 的 BOM 夹具没有这个条件，修前明细和计数都取不到，用户的完整报表任务会受阻。

[四次隔离任务](../validation/v3.8/V3_8_4_SQLITE_FTS5_2026_12_13_ZH.md#caller-recovery)中，模型在修前包上尝试了两个依赖同一视图的 Skill，都没能取回结果。在另一份有独立授权快照的夹具里，日常查询失败后，模型自行找到了等价报表，拿到全部三个 ID。评估影响时，应先确认现场是否真在使用受影响的报表，再核实调用方今天凭已有权限能否交付同一个答案。
