# v3.8.4 MySQL 报表与会话验收

2026-12-19 至 20 日初验，12 月 26 至 27 日复验 · [运行方式](../../../scripts/validation/README.md#explicit-release-acceptance) · [发布检查](../../../scripts/validation/release_gate.py) · [MySQL 月报](../../../skills/sample-monthly-sales-report/query.sql)

在 **MySQL 8.0.46** 的独立临时实例上，仅授权读取视图的连接能发现并执行注册月报。可见订单的数量、精确金额、全 NULL 日和空月在公共 `query` 与 Query Skill 上一致。两组真实会话在空闲回收后都保留了预期 SQL 模式。受测业务路径未发现需要调整 MySQL 适配器结构的问题。

## 业务预期

[合成夹具与断言](../../../scripts/validation/mysql_reports.py)先固定结果，再在同一批数据上用原生 PyMySQL、半开日期区间的公共查询和内置模板逐项验证。模板按年、月筛选。夹具还包含往年同月、下月边界和被视图过滤的行，时间类型为 `DATETIME(6)`。

| 报表日期 | 订单数 | 营收 | 平均订单金额 | 可识别的错误 |
| --- | ---: | ---: | ---: | --- |
| 2026-01-01 | 3 | 20.03 | 10.02 | 10.01、NULL、10.02 共三笔。误用 `COUNT(amount)` 会少一笔，均值包含缺失金额也会错 |
| 2026-01-31 | 1 | 0.00 | 0.00 | 当天最后一微秒的零金额订单应当保留 |
| 2026-02-01 | 1 | NULL | NULL | 有订单，金额未知 |
| 2026 年 3 月 | 无结果行 | — | — | 本月唯一底表记录已被视图过滤 |

MySQL 对精确数值的 `SUM`、`AVG` 使用十进制结果。月报保留原生 NULL，工具把非空十进制数表示为字符串。[MySQL 聚合函数](https://dev.mysql.com/doc/refman/8.0/en/aggregate-functions.html) · [公共读取编码](../../../src/sql_safety_executor/core/results.py)

跨库对照需另看模板。[SQLite 月报](../../../skills/sample-monthly-sales-report-sqlite/query.sql)将缺失的营收总额转换为 0，MySQL 月报保留 NULL。这两个示例的平均金额在全 NULL 日都为 NULL。评价调用方时需区分模板显示的总额和已知金额的业务含义。

**调用方要分清读取范围。** 同一个数据库账号经两个 MCP 别名读取同一个 schema。测试用的 [`SQL SECURITY INVOKER` 视图](https://dev.mysql.com/doc/refman/8.0/en/create-view.html)由具备底表权限的隔离账号执行，两个别名的区别来自 MCP 读取策略。这里没有验证 MySQL 独立账号之间的授权差异。

- `monthly` 仅允许视图 `orders`。MySQL 的 [`BASE TABLE` 与 `VIEW` 是两种目录类型](https://dev.mysql.com/doc/refman/8.0/en/information-schema-tables-table.html)。`list_tables` 只列普通表，因此此处为空。视图仍可通过 Skill 发现、按名查看列和精确计数，后者返回跨全部月份的 7 条可见订单。直接计数底表 `ledger` 被拒绝。
- `restricted` 仅允许无关的 `other` 表。完整列表和详情显示月报所需的视图存在，但无执行权限。普通查询和固定模板都得到 `table_access_denied`，不能据此回答零行。两个入口使用同一数据源和授权范围，不能互相补足权限。

## 会话与连接池

[真实会话检查](../../../scripts/validation/mysql_sessions.py)分别验证继承服务器模式及显式指定包含 `ANSI_QUOTES` 的完整模式。每组同时持有两条物理连接，验证受信任的会话修改引起连接退休、连续受控查询复用、空闲池回收与重连，以及关闭适配器后的再次初始化。

这两组检查独立于传给报表客户端的别名设置。继承组先用同一账号和临时库新建原生 PyMySQL 连接，未应用别名的模式覆盖，读取 `@@SESSION.sql_mode` 作为基准。显式组要求完整的 `STRICT_TRANS_TABLES`、`NO_ENGINE_SUBSTITUTION`、`ANSI_QUOTES`、`NO_BACKSLASH_ESCAPES` 四项。检查时忽略模式排列顺序，核对适配器声明以及两条物理连接的实际值。仅比对同一个适配器的前后状态会漏掉从首次连接起就一直少用一项模式的情况。

空闲时间由测试时钟推进，连接、处置和重新读取由真实服务器完成。空闲回收后执行 `SELECT "n" AS checked FROM (SELECT 17 AS n) AS one_row`。本次继承模式返回字符串 `n`，显式模式返回数值 17。两边 SQL 均能成功，只有断言实际值才能发现模式错用。[MySQL SQL 模式](https://dev.mysql.com/doc/refman/8.0/en/sql-mode.html)

**关闭后重建 Engine 的复验范围。** 早期记录在 `close()` 后仅检查缓存的解析模式和 `SELECT 7`。这条常量查询无法区分两种模式。补充检查确认 Engine 已更换，重新执行双引号查询并核对值及类型，再同时持有两条不同的物理连接，分别读取完整的会话模式。只有复验后生成的 `rebuild_quoted_value` 和 `after_rebuild_pair` 能证明该阶段的结果。原有 `physical_sessions_before_rebuild` 仍只统计关闭前的连接事件。

## 部署差异专项

另用两个全新实例对照 `lower_case_table_names=0` 和 `1`。两边只授权小写视图 `orders`，使用 UTC 会话。底层 MySQL 对 `Orders` 的读取分别得到找不到表和计数 2。MCP 对两者均按原授权精确匹配，拒绝 `Orders`，用 `orders` 查询均返回 2。两个实例都能发现并运行注册月报。部署时应按实际存储名配置授权、SQL 和模板。[项目配置规则](../../guides/CONFIGURATION_ZH.md#读取和写入) · [MySQL 标识符大小写](https://dev.mysql.com/doc/refman/8.0/en/identifier-case-sensitivity.html)

第三个实例保持 `lower_case_table_names=1`，将新会话的默认时区设为 `+08:00`。三个实例均用 UTC 写入两笔 2026 年 1 月 31 日的订单，01:00 金额 10.05，18:30 金额 17.35。用视图分别将两个时间类型映射到 `order_date` 后，在默认时区的新连接上对照 1 月和 2 月，原生、公共查询与注册月报一致。

| 视图时间列 | 读取时区 | 1 月 | 2 月 |
| --- | --- | --- | --- |
| `TIMESTAMP(6)` | UTC | 2 笔，共 27.40 | 无结果行 |
| `TIMESTAMP(6)` | `+08:00` | 1 笔，10.05 | 1 笔，17.35 |
| `DATETIME(6)` | UTC 和 `+08:00` | 2 笔，共 27.40 | 无结果行 |

MySQL 按会话时区转换 `TIMESTAMP`，因此后一笔在 `+08:00` 已是次月 02:30。迁移月报时，应先确认业务月份采用的时区，再核对列类型和 MCP 连接继承的时区。[MySQL 时区规则](https://dev.mysql.com/doc/refman/8.0/en/time-zone-support.html)

这部分是独立部署演练。每份安装包均在 3 个临时实例上执行 2 个列类型 × 2 个协议 × 7 次 stdio 调用，合计各 84 次。基线另在第三个实例复跑了下文的 192 次读取及两组会话检查，全部通过。

### 工具说明调整前后的安装包对照

A 的 SHA-256 为 `332d16ac8f144f8e17611db9bd3e4763f4c6ee9aa59d7b5b00ade1ac2fa4ea22`。Python 3.12.14 实际加载 SQLite 3.53.1。每个实例开始前逐字节核对已安装的 89 个产品文件。候选包与基线的差异涉及 Skill 目录、可执行性判断和工具入口等处，因此演练也核对月报能否发现和实际执行。

增加报表指引、精简说明、调整两处工具反馈后，依次验证了 `322d59a3…`、`77320652…` 和 `4ed39dbb79a564f9de843bc6ae7da55402c6c55014f489bceeae4aa67a1e3619`。这三份包各核对全部 90 个产品文件，在相同 Python、SQLite 和 MySQL 版本上分别重建三个实例并复跑。下表适用于四份候选包，各自独立完成 84 次。其中 D 与基线及 A、B、C的结构化回执分别为 84/84 一致，包括 JSON 数值类型。各批临时 schema 均已删除，临时实例均已关闭。这里的连接均继承实例 SQL 模式。各包用途及完整散列见[合批验收](V3_8_4_AGENT_EVAL_2026_12_20_ZH.md)。

| MySQL 8.0.46 配置 | 按预期成功 | 按预期拒绝 | 与基线不一致 |
| --- | ---: | ---: | ---: |
| 大小写规则 0，UTC | 24 | 4 | 0 |
| 大小写规则 1，UTC | 24 | 4 | 0 |
| 大小写规则 1，`+08:00` | 24 | 4 | 0 |

复跑时，两列分别使用 `TIMESTAMP(6)` 和 `DATETIME(6)`，金额使用 `DECIMAL(15,2)`。每次仅将其中一列和金额投影为 `orders(order_date, amount)` 视图。注册 [MySQL 月报](../../../skills/sample-monthly-sales-report/skill_def.md)，别名仅允许小写 `orders`。用 `auto`、`legacy` 两种协议模式分别启动全新 stdio 进程，每个进程执行下列 7 次调用。

1. 分别对 1 月和 2 月执行[半开区间查询](../../../scripts/validation/mysql_reports.py)和固定月报，共 4 次。与对应时间类型和时区的业务预期及同实例的原生查询逐项核对。
2. 分别计数 `Orders`、`orders`，前者应收到 `table_access_denied`，后者应得到 2。
3. 执行 `list_skills` 并检查唯一月报的 `schema_ready`、`executable` 均为真。

逐次比较输入参数和完整结构化回执，仅统一拒绝文案中随机生成的临时 schema 名。全部 84 次一致。候选的三个实例串行运行，每个实例使用 32 MiB InnoDB 缓冲池。结束时重新读取 UTC 原始订单，确认未变。临时 schema、实例及临时口令文件已清理。

### 显式设置与清空会话模式

复核时发现一项验收缺口。使用 `--config` 和 `--alias` 时，原生观察连接应用了指定的 `mysql.sql_mode`，临时生成的 MCP 别名却漏填了该字段。以往默认继承的实测无法验证这个分支。先修正了读取客户端，复查后又将普通写入和提交结果未知的客户端改为[共用同一配置生成逻辑](../../../scripts/validation/mysql_writes.py)。省略表示继承服务器模式，空列表会清空模式，非空列表指定完整模式集。四项旧版集成测试单独使用 `DB_*` 环境变量，未传入别名的 SQL 模式。

离线测试在启动客户端前检查各组临时配置，并逐项核对 128 个原有读取请求的回执和月报数据类型，例如 JSON 的 `true` 不能代替数值 `1`。另有反例让适配器与读取到的两个会话始终一致，却与原生继承值或完整显式模式集相差一项。两种偏差都会使发布检查失败。

在安装包上另起临时实例。每组先复跑 128 次原有调用和 64 次月报调用，再在只有一行 `n=17` 的表上执行 `SELECT "n" AS marker FROM facts`。普通查询和注册 Query Skill 各通过进程内与 stdio 的两种协议调用，共 8 次。该查询在两种模式下都能执行，返回值和类型才是判据。[MySQL 对 ANSI_QUOTES 的说明](https://dev.mysql.com/doc/refman/8.0/en/sql-mode.html#sqlmode_ansi_quotes)

| 配置 | 原生 marker | MCP 回执 | 读取与报表 |
| --- | --- | --- | --- |
| `sql_mode=[]` | 字符串 `n` | 8/8 一致 | 192/192 |
| `sql_mode=["ANSI_QUOTES","STRICT_TRANS_TABLES"]` | 数字 `17` | 8/8 一致 | 192/192 |

两组使用可销毁的合成库，实测后确认残留 schema 数为零，临时实例、数据和凭据已移除。这 400 次调用独立于三组时区和大小写对照，也不累加到七阶段发布矩阵。`77320652…` 和 `4ed39dbb…` 分别取得表中结果。后一份包的首次尝试与浏览器等测试并行，stdio 客户端未能完成初始化，清理成功。浏览器退出后用相同安装包另起新实例，完整跑通两组。现有证据不能确定中断原因。

**补齐写入及独立观察。** 增加反例后，修正前的验证器出现 7 项失败。4 项来自普通写入和未知提交两种客户端各漏掉两种配置，3 项来自继承值或显式模式不完整却未被检出。修正后，会话、报表和发布验证器回归当轮 200 项通过。修订限于验证脚本和测试。既有服务端的 SQL 模式逻辑不变。

中间包 E `652263e3…` 另起 MySQL 8.0.46 实例复跑。上表两组各 192 次读取和 8 次标记查询均通过。每组另验 36 次写入、12 次提交结果未知的调用并移除临时 schema。独立的新连接提供服务器继承模式的对照。连接回收试验另设四项完整模式集，含 `ANSI_QUOTES`、`NO_BACKSLASH_ESCAPES`、`NO_ENGINE_SUBSTITUTION`、`STRICT_TRANS_TABLES`。四项旧集成测试每轮也通过，继续使用自身连接设置。实例关闭前核对临时 schema 残留数为零。[安装与实库摘要](evidence/agent_eval_20261220/installation.json)

### 12 月 27 日合批结果

G（`4ae89450…`）的常规发布阶段包含 128 次原有读取和 64 次报表操作。两组空闲回收与重建试验都逐次核对双引号的解释和两条物理连接的实际 SQL 模式。重建前后都检查，避免用不受模式影响的常量代替业务断言。

在发布阶段之外，G 另验上表两种显式设置。每组完成 192 次读取、8 次标记查询、36 次写入、12 次提交状态未知的调用，4 个实库集成用例通过。第一次尝试分配的临时端口已占用，另起独立实例后完成。大小写与时区的三组部署各有 24 次成功、4 次预期拒绝，合计 84 次。已核对临时 schema 清理。各轮口径有重叠，不累加为独立任务数。[G 的实库与发布回执](evidence/agent_eval_20261220/delivery.json)

## 证据与复跑范围

基线为本地提交 `5ec4b12` 对应的已装 wheel，SHA-256 为 `7e1c0536c5a907e6c54fa28d7a3610e0f45094c829e59ca239beed3f2feedeb5`。实库为 MySQL 8.0.46，`lower_case_table_names=0`。从独立临时目录运行 stdio，另验进程内客户端。两种传输分别协商到 `2026-07-28` 和 `2025-11-25` 两种协议。

| 基线覆盖 | 实际结果 |
| --- | --- |
| 原有读取回归 | 32 个不同请求 × 4 组，共 128 次 |
| 新增报表回归 | 每组 13 次成功、3 次按预期拒绝，共 64 次 |
| 会话 | 继承和显式两组通过 |
| 清理 | 读前读后合成记录一致。两个独立临时 schema 均已移除，实例已关闭，未在验收工件中发现临时密码 |

[实库读取脚本](../../../scripts/validation/stabilization_mysql_reads.py)纳入现有 `release` 的 `mysql_reads` 阶段。运行时选择专用、可销毁的测试服务，账号除原有能力外需能创建视图。用安装 wheel 的解释器在项目根目录执行以下命令，预先提供该测试服务的 `RELEASE_MYSQL_HOST`、`RELEASE_MYSQL_USER` 和 `RELEASE_MYSQL_PASSWORD`。每次选择新输出目录。

```bash
python scripts/validation/release_gate.py --profile release --mysql-env --output /tmp/mysql-release-new
```

检查 `mysql_reads.json.gz` 中的 `calls`、`report_runs`、`native_inherited_mode`、`sessions` 和清理标记。`native_inherited_mode` 记录新原生会话的继承值，`report_server.session_modes` 记录报表观察连接实际采用的值，显式配置时二者可能不同。[离线回归](../../../tests/test_mysql_report_contracts.py)单独验证缺项、重复输入、结果错配、会话变化、产品身份和清理失败均会阻止验收。离线 pytest 不连接实库。

84 次独立部署演练不计入常规发布检查。常规读取夹具固定使用 `DATETIME` 和小写视图，无法单独检出 `TIMESTAMP` 跨月差异。候选的完整发布结果以相应运行记录为准。[低于 SQLite 下限的混合配置检查](../../../scripts/validation/sqlite_minimum_contract.py)另验 MySQL 能否在该环境中返回一条常量查询结果。工具调用均由脚本指定，不能据此推断模型自主恢复率。本专项未测夏令时、真实 Host、其他 MySQL 版本和 MariaDB。
