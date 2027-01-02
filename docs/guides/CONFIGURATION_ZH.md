# v3.9.0b1 TOML 配置及迁移契约

初次安装或接入已有数据库，请先看[首次使用](FIRST_USE_ZH.md)。已有 TOML 部署可继续使用 `schema_version = 1`。本版新增的 [Skill 发布开关](#skill-publication)和 [MySQL 端口与证书校验](#mysql-endpoint)均可省略。

## 选择布局和读取方式

- 新用户可先看[单文件示例](WORKSPACE_ZH.md)。配置顶层声明 `layout = "single"`，直接填写 `[connections.别名]`，不要同时提供 `[files]`。单一别名自动作为默认连接，多个别名显式设置 `server.default_connection`。单文件内启用 Skill 时，需声明 `[skills.publication]`，即使只留空表。省略 `layout` 的连接子文件不能作为独立入口。保留原有分文件配置。
- 离线表单只生成一份新的只读配置。保存后执行 `config check` 和 `config plan`。独立维护工作区可由受信任的客户端提案，限定设置或 Query Skill。必须在本地明确批准，读进程下次启动才采用。它与运行时的 `reload_skills` 有不同的目标和生效时机。
- `[limits]` 的 `read_batch_rows` 默认为 0，保留原读取方式。设为 1 至 4096 的整数时，普通查询和 Query Skill 从 SQLite 游标或 MySQL 流式游标分批读取。仍扫描并检查所有行，精确统计 `total_rows`，返回内容受 `result_rows` 和 `result_chars` 约束。单个大字段、数据库端排序及服务器发送量不受批大小保证。窄行可能更慢。建议在副本上从 128 开始对照峰值内存、耗时和回执，再决定是否启用。[实测与限制](../validation/v3.9/V3_9_0B1_ZH.md#数据库与资源)

## 离线审阅配置

使用准备交给 Host 的服务环境。下例假定已激活该环境，也可将 `sql-safety-executor` 换成它的 Python 绝对路径并追加 `-m sql_safety_executor`。请将路径换成实际文件。首次部署可跳过需要旧配置的 `plan`。

```text
sql-safety-executor config schema connections
sql-safety-executor config check --config /new/server.toml --json
sql-safety-executor config explain --config /new/server.toml
sql-safety-executor config plan --baseline /old/server.toml --config /new/server.toml --json
sql-safety-executor config host --config /new/server.toml --format codex
```

| 命令 | 审阅要点 |
| --- | --- |
| `schema` | 单文件指定 `single`，分文件指定 `server`、`connections` 或 `skills`，输出单个文件的 JSON Schema，供编辑器补全。无需读取部署配置。跨文件引用和语义约束请用 `check` 核实。 |
| `check` | 核对默认别名、各连接的读写范围、UNION、`skills.publication` 和是否要求验证 MySQL 服务端证书。写入配置条件齐全仍需匹配具体 Skill 及执行检查。 |
| `explain` | 查看生效值、配置来源、路径、超时继承及权限条件。密码脱敏，输出包含主机、用户名和本地路径，请留在可信环境中。 |
| `plan` | 将 `--baseline` 和 `--config` 指向的两套磁盘配置按当前环境加载，比较新增、删除、变更的别名与字段。`--json` 还提供 `before` 和 `after` 的策略摘要。解析后的路径或密码来源、值有变化时可标出字段，不输出密码。 |
| `host` | 只打印可供审阅的启动片段，保留当前 Python 入口，使用绝对配置路径。可选 `codex`、`vscode` 或 `json`，用 `--name` 指定服务名。输出可能含环境变量名，不含密码值。 |

除 `schema` 外，上述命令均要求 `--config`，使用与启动相同的 `load_config(path) -> AppConfig`，解析所有显式密钥引用和配置的 CA 文件。它们不连接数据库、不导入业务 Skill、不启动服务，也不修改 Host。对 `check` 和 `plan`，省略 `--json` 可查看简报。JSON 结果含 `format_version=1` 和 `ok`，配置错误时查看 `errors` 中的 `field`、`code`、`hint`。策略摘要含别名、表名和 Skill 名，分享前请审阅。

`plan` 对 `files.connections` 和已声明的 `files.skills` 比较加载时解析出的目标。两套同级目录中的 `connections.toml` 即使内容相同，切换到另一份文件也会标出 `files.connections`。连接设置未变时，`modified` 仍为空。不同相对写法解析为同一路径时不会仅因拼写标出变更。`config explain` 在本机显示具体路径，`plan` 只返回变更字段名及策略摘要。

`plan` 不比较数据库、证书、Skill 文件内容或运行中 Host 的环境。两套配置若引用同一个环境变量，比较时读到的都是当前值。`restart_for_config_changes=false` 不能证明旧进程已加载新密钥、证书或代码。切换前请保留旧环境、配置及外置文件，按[实际 Host 的启动配置](#host-stdio)核验和回退。

语义错误保留程序定义的安全错误码，例如 `exactly_one_secret_source_required`（密钥必须恰选一种来源）、`tables_require_allowlist_mode`（填写 tables 时必须使用 allowlist）、`union_requires_explicit_table_scope`（UNION 缺少有效读取范围）、`mrtr_requires_skills_and_mutations`（MRTR 依赖开关未开启）。不会直接输出 Pydantic 原始消息、输入或异常上下文；密钥读取失败仍使用统一错误类别，不泄露内容。

## 文件与路径

启动命令为 `sql-safety-executor serve --config /path/server.toml`。没有隐式搜索、dotenv 加载、旧环境覆盖或缺省连接身份继承。FastMCP 的 `.env` 搜索在正式入口导入框架前通过 `FASTMCP_ENV_FILE=os.devnull` 关闭。应用显式设置 `strict_input_validation=True`、`mask_error_details=True`。嵌入方若已先行导入 FastMCP，须负责自己的导入配置。安装第三方 `python-dotenv` 并不代表本项目恢复了旧通道。

使用 `init` 时，请在已有父目录下指定一个新目录，空目录也不能复用。

- `init demo` 创建独立的 SQLite 月报示例，只允许读取 `orders`，启用一个 Query Skill，关闭两类发布和写入。`doctor demo` 会为原样示例启动临时 MCP 进程。自定义配置请另存，用 `config check` 审阅。
- `init sqlite` 和 `init mysql` 默认生成主文件和连接文件。加 `--single-file` 只生成一份 `server.toml`，不启用 Skills 或写入。为每个允许读取的表或视图分别传入 `--table`。前者要求已有文件但不打开它，后者要求密码变量已设置，不连接远端。

在源码目录之外创建试用和部署配置。初始化返回实际解析到的配置路径，Host 片段保留虚拟环境中的 Python 路径。管道中的管理命令输出使用 UTF-8。`doctor sqlite --json` 在缺少 sqlite3 扩展时返回 `sqlite_import_failed`。只接 MySQL 时仍可独立核对配置。

连接诊断默认保持原回执。需要耗时时，可在客户端刷新工具定义后明确请求 `check_connection(connection_id="reporting", include_timing=true)`，将示例别名替换为实际目标。只有执行完成的结果含 `elapsed_ms`。它包括准备、检查和释放，不含排队。超时或未检查时省略，不能把缺失当作零。

可用[三文件参考模板](../../config/examples/README_ZH.md#查阅和复制完整参考模板)查对字段和默认值。生效项可在原目录运行 SQLite demo，其余字段按注释选填。整组复制时保留文件名，按部署位置调整相对路径，再用 `config check` 和 `config explain` 查看生效配置。注释里的示例值可能包含部署占位符，继承或未设置的字段按说明省略。

三文件各有顶层 `schema_version = 1`，由 `tomllib` 解析、严格 Pydantic 模型校验。禁止未知字段、字符串布尔值、字符串数字、负数限额和越界令牌配置；不再静默回落。TOML 重复键/重复连接声明直接报错。别名必须符合 `[a-z][a-z0-9_]{0,63}`，不接受声明重复大小写别名。

分文件模式的 `server.toml` 必须引用 `files.connections`。可省略 `files.skills`，此时 Skills 关闭；显式引用文件缺失或无效始终报错。`server.default_connection` 必填且必须存在。请求中的未知目标不回退；省略 `connection_id` 才使用默认连接。

每个配置内路径相对于它的声明文件解析，包括子文件、SQLite、Skill、日志、审计、密钥和 CA 文件。CLI 主文件路径先解析为绝对路径。SQLite `:memory:` 保持特殊语义。模板复制到其他位置后，应同步调整路径。配置和密钥在 `load_config()` 时形成快照。启用的 Skill 定义、SQL 模板及允许加载的 Python 类在 `create_server()` 初始化时加载。可信 Python 代码自身仍可修改进程状态，目录边界不提供沙箱。

<a id="skill-publication"></a>

## Skill 发布开关

在主文件引用的 `skills.toml` 或单文件的 `[skills.publication]` 中设置。两个开关对整个实例生效，只控制手动热加载。关闭发布后，启动时照常加载已启用的定义，现有读写授权和审批要求不变。

| 配置 | `reload_skills` 的生效行为 |
| --- | --- |
| 未启用 Skills，或分文件模式未引用 Skills 文件 | 不注册工具 |
| 分文件模式启用 Skills，省略整个 `[skills.publication]` 节 | `legacy` 模式，默认发布 Query。工具参数保留两类选项，未开启 `skills.mutation.enabled` 时请求发布 Mutation 返回 `mutation_reload_disabled` |
| 启用 Skills，显式声明该节 | `explicit` 模式，未填写的开关均为 `false`。只暴露允许发布的类型。Mutation 还要求 `skills.mutation.enabled=true`。没有可发布的类型时不注册工具 |

例如，保留现有执行权限，只允许发布 Query 时可写入以下设置。

```toml
[skills.publication]
query = true
mutation = false
```

允许发布 [Query](QUERY_SKILL_RELOAD_ZH.md) 时，`reload_skills()` 默认更新 Query 定义和 SQL。允许发布 [Mutation](MUTATION_SKILL_RELOAD_ZH.md) 时，必须显式指定 `skill_type="mutation"`，这可能执行入口 Python 并使受影响的待确认预览失效。仅允许发布 Mutation 时，省略参数会被拒绝。每个实例独立发布，普通业务调用不重新读取定义文件。

配置、密钥及共享依赖变更需重启目标进程。可在 `config explain` 的 `effective.skills` 下核对 `publication`，重启后刷新 Host 工具目录并确认实际可用参数。

## 默认值与限制

可选 telemetry 按调用成对抽样，写入 `tool_call_started`／`tool_call_finished`；只有结束事件携带业务结果。消费者按 `(server_instance_id, call_id)` 配对并筛选结束事件统计，request/session 摘要只是辅助关联，框架 session 不保证跨请求稳定。诊断窗口用 `sample_rate=1.0`，修改配置由维护者重启生效；不因本次补强自动启用。日志失败、强杀或中间件之前拒绝仍可缺记录。详见[字段、成本和计时边界](../validation/v3.8/V3_8_2_HOST_REQUEST_CORRELATION_2026_10_28_ZH.md)。

| 节/字段 | 默认值 / 约束 |
| --- | --- |
| `server.tool_timeout_seconds` | 120，非负有限数；0 禁用工具超时 |
| `apps.enabled` | false；可选 MCP Apps 表格／图表／Query Skill 参数表单。修改需新进程，文本／JSON 路径仍可用；见 [Apps 指南](MCP_APPS_ZH.md) |
| `tools.schema` | true，历史上只控制可选 `sample`；基础 metadata 工具仍注册 |
| `tools.table_summary` / `tools.large_table_threshold` | false / 1000（非负整数） |
| `limits.result_rows` / `result_chars` | 100 / 16000；0 不限额；result_chars 非零时至少 2 |
| `limits.sql_chars` | 20000；0 不限额，继续保留原输入作用域 |
| `limits.schema_tables` / `overview_tables` | 50 / 100；0 不限额 |
| `defaults.timeouts.query_seconds` / `connect_seconds` | 30 / 10；正整数 |
| `observability.logging.level` / `path` | INFO / 不写日志文件，服务日志到 stderr |
| `observability.telemetry.enabled` / `path` / `sample_rate` | false / `../logs/tool_calls.jsonl` / 1.0，范围 [0,1] |
| `connections.<id>.sqlite.progress_handler_interval` | 100，正整数 |
| `connections.<id>.mysql.port` / `tls_ca` | 均省略，沿用驱动默认行为。可独立配置整数端口和可信 CA 文件 |
| `connections.<id>.read.mode` / `tables` / `relations` / `allow_union` | deny / [] / [] / false |
| `connections.<id>.mutation.enabled` / `skills` | false / [] |
| `connections.<id>.lifecycle.idle_reclaim_enabled` | false；独立于 Apps 的 MySQL 空闲池回收开关。SQLite 启用时明确拒绝 |
| `connections.<id>.lifecycle.idle_timeout_seconds` | 1200（20分钟），严格正整数秒；0 不表示禁用，请使用上面的开关 |
| `skills.enabled` / `directory` | false / `../skills` |
| `skills.publication.query` / `mutation` | 省略整节沿用旧行为。显式声明该节时默认 false / false，见[发布开关](#skill-publication) |
| `skills.discovery.default_detail` / `available_only` | summary / true；detail 为 compact、summary、full |
| `skills.readiness.check_schema` | true；同时影响发现与执行前就绪检查 |
| `skills.policy.exclude_profiles` | []；严格字符串数组，去首尾空白、转小写并去重；空白项报错。执行限制，不只是隐藏列表 |
| `skills.mutation.enabled` / `allowed_connections` | false / [] |
| `skills.mutation.preview.ttl_seconds` | 300，范围 1…86400 |
| `skills.mutation.preview.max_entries` | 10000，范围 1…100000 |
| `skills.mutation.mrtr.enabled` | false；开启必须同时开启 Skills 与全局写入。仅控制额外 MRTR 工具注册，不禁用旧 preview/execute，不是全局强制人工审批开关 |
| `skills.audit.queries` / `path` / `agent_id` | false / `../logs/skill_audit.jsonl` / unknown |

仅查询超时和连接超时按“内置值 → server 公共默认 → connections 目标值”覆盖。数据库类型、文件、host、user、database、password 不继承其他连接。MySQL 必须声明且仅声明 `mysql`，SQLite 必须声明且仅声明 `sqlite`。`agent_id` 是可伪造审计标签，不是认证主体。

结果截断只限制已取回的响应，不能限制数据库扫描、查询工作量或所有瞬时内存；仍应使用 WHERE/LIMIT/ORDER BY。工具超时也不证明数据库写入已回滚。

<a id="mysql-endpoint"></a>

## MySQL 端口与服务端证书校验

新建只读配置可用 [`init mysql`](FIRST_USE_ZH.md#mysql) 的 `--port` 和 `--tls-ca`。已有配置可在 `connections.toml` 的 `[connections.reporting]` 中合并以下字段，替换示例主机、端口和路径。使用 `[connections.reporting.mysql]` 子表时去掉键名的 `mysql.` 前缀。

```toml
mysql.host = "reports.example.org"
mysql.port = 13306
mysql.tls_ca = "certs/reporting-ca.pem"
```

- `mysql.port` 接受 1 到 65535 的 TOML 整数。主机和端口分开填写，省略端口时交给驱动选择。
- `mysql.tls_ca` 要求 PyMySQL ≥ 1.2，使用指定 PEM 文件验证证书链，并按 `mysql.host` 核对服务端身份。填写 IP 时，证书也需覆盖该 IP。服务端不支持 TLS 或校验失败时，连接失败。省略此字段沿用驱动默认行为，不保证加密或身份校验。
- 手写的相对 CA 路径从连接文件所在目录解析。`init mysql --tls-ca` 将传入的文件路径解析后写成绝对路径。只需提供可信 CA 证书，无需私钥。

`config check` 离线检查驱动和 CA 文件。`mysql_tls_requires_pymysql_1_2` 提示核对服务环境中的驱动，`tls_ca_unavailable_or_invalid` 提示检查路径、权限和 PEM 内容。`verified_mysql_tls_requested=true` 只表示已配置校验。更新 CA 后重启服务，在实际 Host 中对指定别名调用 `check_connection` 检查握手，再用同一别名复验获准查询。[隔离验证与限制](../validation/v3.9/MYSQL_ENDPOINT_ZH.md)

<a id="mysql-idle-reclaim"></a>
## MySQL 空闲连接回收（v3.8.3）

在 `files.connections` 指向的连接文件（通常为 `connections.toml`）中，给既有 MySQL 别名添加：

```toml
[connections.reporting.lifecycle]
idle_reclaim_enabled = true
idle_timeout_seconds = 1200
```

内置默认是 `idle_reclaim_enabled=false`、`idle_timeout_seconds=1200`。超时按该别名最后一次完整数据库操作结束后的空闲时长计算，使用单调时钟；可以调整为所需的正整数秒。它不是 SQL 执行超时，也不会到点中断长查询。修改后运行 `config check/explain` 并重启目标服务；Skill reload 不读取该配置。

本轮只支持 MySQL。对 SQLite（包括文件库和内存库）设置 `idle_reclaim_enabled=true` 返回 `idle_reclaim_requires_mysql`，防止把尚未实现的后端回收当作已经生效；内存 SQLite 最后连接关闭还可能导致数据丢失。

开启后，每个runtime只在存在启用的MySQL别名时启动单个受管回收线程，按最长30秒的名义等待间隔检查已创建的适配器（实际回收还受线程调度、在途操作及关闭耗时影响）；它不会为扫描新建连接、发送 SQL、ping 或保持视图活跃。查询、元数据、Query Skill 和写入的完整同步操作均受活动计数保护，事务 commit／rollback 与连接清理结束后才释放活动记录。前端断开或异步等待取消不表示实际工作线程已经结束；仍有活动操作时跳过回收。新操作进入与回收检查使用同一生命周期屏障，不把正常的并发查询全部串行化。

空闲达到阈值后只对现有 MySQL Engine 调用 `dispose()`，释放已归还池内的连接。Engine 对象、连接初始化监听器、已固定的 `sql_mode` 和 CTE 语义身份继续保留；不调用整个适配器的最终 `close()`，不清除审批令牌或改变 grant。下次操作由原池机制惰性建立物理连接，重新执行既有会话初始化，存在建连／鉴权等冷启动成本。写入不会因回收或重连自动重放，结果不确定仍按原契约报告。服务关闭时先停止回收线程，再执行最终适配器清理。

该配置独立于 `server.toml` 的 `[apps]`。同一别名上的普通文本／CLI 查询、元数据、Skills 和 Apps 重查均使用它；`apps.enabled=false` 不关闭已显式启用的数据库回收。关闭回收开关则保留原连接池生命周期。详见 [Apps 生命周期说明](MCP_APPS_ZH.md#连接关闭与资源释放)。

建议先保持默认关闭。如果 Copilot 或 Codex 启动的服务经常常驻数小时，而某个 MySQL 别名一天只查几次，或多个服务进程长期占用该别名对应的 MySQL 连接槽位，可以只为该别名开启并从 `1200` 秒开始观察。经常连续查询且连接槽位充足时，保留暖连接更合适。开启后重点观察空闲连接数及空闲后首次查询的延迟。

<a id="sqlite-runtime-minimum"></a>

## SQLite 后端首发兼容约定

从 v3.8.3 起，SQLite 后端要求 Host 实际启动 MCP 的 Python 加载 **SQLite 3.53.1 或以上**。Python 最低版本为 3.12。系统 `sqlite3` 命令和服务进程可能使用不同的库。安装服务包前可用候选解释器运行 `python -c "import sys, sqlite3; print(sys.executable, sqlite3.sqlite_version)"`。[Python 运行库版本说明](https://docs.python.org/3/library/sqlite3.html#sqlite3.sqlite_version)

检查发生在 SQLite 别名取得连接时，早于访问数据库文件。低于下限时，受影响的工具结果返回 `sqlite_runtime_unsupported` 并给出实际版本和最低要求，连接诊断按别名报告失败。离线 `config check` 校验配置，混合部署仍可启动、列举连接并查询 MySQL 别名。仅使用 MySQL 时无需满足 SQLite 版本下限，从 v3.9.0b1 起，SQLite 适配器按需加载。模拟缺少 `_sqlite3` 扩展时，纯 MySQL 配置可加载，服务运行环境可启停。仍需在实际部署中验证客户端接入和业务查询。[CI 验收约定](../../scripts/validation/README.md#sqlite-authorizer-compatibility)

### 选用独立解释器

已安装本版时，在 Host 所在环境中用启动命令里的 Python 检查。把下方 `python` 换成该解释器的绝对路径。

```bash
python -m sql_safety_executor doctor sqlite
python -m sql_safety_executor doctor sqlite --require-module fts5 --json
```

基础检查只需第一条。第二条用于依赖 FTS5 的部署，可重复指定 `--require-module`。命令不读取 TOML、密钥或业务文件，版本达标后才会打开内存库查询模块。通过时退出码为 0，运行库检查失败时为 1。请留意 JSON 中的 `executable` 含本地路径。

| 观察 | 建议 |
| --- | --- |
| `sqlite_runtime_unsupported` 或 `sqlite_import_failed` | 选用带合适 SQLite 的 Python。仅升级系统 `sqlite3` 命令或在同一个旧解释器上重建虚拟环境，可能仍会加载旧库。 |
| `sqlite_module_missing` | 选择注册了 `missing_modules` 所列模块的构建。不同平台的相同 Python 版本也要分别检查。 |
| `sqlite_probe_failed` | 检查该解释器能否创建 SQLite 内存连接及执行 `PRAGMA module_list`。 |
| `doctor` 不是可用命令 | 先运行 `python -m sql_safety_executor --help`。早期的 v3.8.4 开发包也可能没有这个命令。用上面的标准库命令单独检查 SQLite，再核对实际安装的包。 |
| 启动时找不到 `pydantic`、`fastmcp` 等依赖 | 自检命令也需要完整安装。先用同一环境的 `python -m pip check` 或 `uv pip check --python <解释器路径>` 检查依赖。先装齐冻结清单中的依赖，再用 `--no-deps` 单独安装服务 wheel。对 `runtime.txt` 使用该选项时只处理清单列出的包，不会补齐漏项。 |
| `No module named sql_safety_executor` | 确认已经安装服务包，并在 Host 中原样使用 `doctor` 显示的虚拟环境路径。将 `.venv-mcp/bin/python` 的符号链接解析为基础 Python 路径会失去虚拟环境里的包。 |
| 终端检查通过，Host 仍提示版本过低 | 对照 Host 保存的 `command`、环境变量和实际运行位置（如 Windows、WSL 或容器）。重新连接后在**示例库** `demo` 调用 `query` 执行 `SELECT sqlite_version() AS runtime, COUNT(*) AS n FROM orders`，核对版本和 5 行订单。 |

有网络时可按[首次使用](FIRST_USE_ZH.md)中的源码安装步骤创建独立环境，保留旧 `.venv` 和系统 Python。下文以 `.venv-mcp` 为例，请替换成实际目录。使用 [uv 受管 Python](https://docs.astral.sh/uv/concepts/python-versions/#requiring-or-disabling-managed-python-versions) 时可配合[独立项目环境](https://docs.astral.sh/uv/concepts/projects/config/#project-environment-path)。`uv sync` 默认移除目标环境里的多余包，请为服务使用单独的环境。同步后直接用该环境的 Python 启动。另开终端运行 `uv run` 时，若未指定 `UV_PROJECT_ENVIRONMENT`，它可能又选用 `.venv`。

若下载大包时显示读取超时，可在这一次同步时增大 [`UV_HTTP_TIMEOUT`](https://docs.astral.sh/uv/reference/environment/#uv_http_timeout)（默认 30 秒），并用 [`UV_CONCURRENT_DOWNLOADS`](https://docs.astral.sh/uv/reference/environment/#uv_concurrent_downloads) 降低同时下载的数量。一次慢速网络实测使用 600 秒和 2 路下载后完成。先确认下载源与代理可用，离线机器可直接采用下一节的做法。

### 同版本换包时保留回退路径

在已有环境里执行 `pip install` 时，安装器可能跳过同版本的新 wheel。[v3.8.4 切换演练](../validation/v3.8/V3_8_4_AGENT_EVAL_2026_12_20_ZH.md#same-version)中，旧包和新包都能查到示例库的 5 行订单。仅凭这个数字、版本号或 `doctor` 的运行库结果无法确认部署的是哪份包。

1. 保留旧解释器、依赖、启动命令、配置、外置 Skill 和它们的相对目录关系。若要精确部署某份 wheel，核对其 SHA-256 与可信发布记录，在新环境直接安装该文件。已有 `.venv-mcp` 时可将下文的目标改为 `.venv-mcp-next`。从源码执行 `uv sync` 时应固定提交和锁文件，设置 `UV_PROJECT_ENVIRONMENT` 指向新目录。源码安装有自己的构建记录。
2. 用新解释器依次检查启动命令、运行库、配置和实际报表。保留目标解释器路径、包散列和验证结果。在切换窗口更新 Host 的启动路径，重新连接后核对工具说明和关键业务结果。
3. 需要回退时恢复旧启动配置和配套文件，重启该 Host 并复验。仍有在途写入时先核对实际结果。切换服务进程不会撤销已提交的写入，也不能恢复迁移前的数据库文件。

### 已有 Python 或离线机器

- **已有满足要求的 Python 和 pip**。用该解释器执行 `python -m venv .venv-mcp`。有可信的项目 wheel 时，执行 `.venv-mcp/bin/python -m pip install /path/to/package.whl`，将路径替换为实际文件名。也可以在项目根目录执行 `.venv-mcp/bin/python -m pip install .`。Windows 改用 `.\.venv-mcp\Scripts\python.exe`。两种方式都需要 pip 能获取依赖。若需复现 `uv.lock`，请使用[首次使用](FIRST_USE_ZH.md)中的源码安装步骤或下方离线流程。
- **同机缓存齐全**。确认 uv 已有受管解释器、项目构建依赖及所有对应平台的运行依赖，给源码安装步骤里的 `uv sync` 增加 `--offline`。先在新目录演练，缺包时保留旧环境。
- **新机器无法联网**。请在与目标环境匹配的联网机器上备齐解释器和 wheel。除操作系统、CPU 架构及 Python 版本外，还要核对 Python ABI 和系统运行库。比如本次 Linux x86_64 实测下载的 `caio` 和 `cryptography` 包都带有 `manylinux_2_34_x86_64` 标签，旧于 2.34 的 glibc 或使用 musl 的系统需要另选兼容的包。

在联网构建机的项目根目录执行以下命令。这里的 `python` 指向匹配目标环境且带 pip 的解释器。使用新的 `dist/offline/` 目录，避免混入旧包。项目的 Git 忽略该目录。

```bash
uv build --wheel --python python --out-dir dist/offline/wheelhouse
uv export --frozen --no-dev --no-emit-project --format requirements-txt --output-file dist/offline/runtime.txt
python -m pip download --only-binary=:all: --no-deps --require-hashes -r dist/offline/runtime.txt --dest dist/offline/wheelhouse
```

有可信的项目 wheel 时，可将它放入 `dist/offline/wheelhouse/`，跳过第一条构建命令。先在构建机建一个空虚拟环境，进入 `dist/offline/`，用该环境的 Python 执行下方命令。请按实际版本替换文件名。`--require-hashes` 校验清单中的依赖，另行安装的项目 wheel 需对照可信来源的散列。

```bash
python -m pip install --no-index --find-links=wheelhouse --require-hashes -r runtime.txt
python -m pip install --no-index --no-deps wheelhouse/llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
python -m pip check
python -m sql_safety_executor doctor sqlite
```

通过后将整个 `offline/` 目录复制到目标机。配置、数据库及所需 Skill 另行迁移。虚拟环境里可能保存绝对路径，请用目标机上匹配的解释器重建环境，进入复制的 `offline/` 目录，核对服务包散列并执行上面四条命令。仅用 MySQL 时可跳过最后一条。然后用同一解释器检查配置并复验目标报表。[pip 本地安装](https://pip.pypa.io/en/stable/cli/pip_install/#examples) · [Python 虚拟环境](https://docs.python.org/3/library/venv.html#how-venvs-work)

<a id="windows-offline"></a>

#### Windows PowerShell 离线安装

如果机器上已备好 uv 和匹配的受管解释器，虚拟环境内无需另装 pip。请在长期使用的安装目录打开终端，将整套材料复制到其 `offline` 子目录。先对照独立可信清单核对项目 wheel 的 SHA-256，确认 `.venv-mcp` 尚不存在，再按本机版本调整文件名和解释器。Windows PowerShell 5.1 在外部程序失败后仍可能继续执行，故每步都检查退出码。

```powershell
$bundle = (Resolve-Path -LiteralPath '.\offline' -ErrorAction Stop).Path
$house = Join-Path $bundle 'wheelhouse'
$runtime = Join-Path $bundle 'runtime.txt'
$wheel = Join-Path $house 'llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl'
uv venv --offline --managed-python --python 3.12.14 .venv-mcp
if ($LASTEXITCODE -ne 0) { throw '创建环境失败' }
$python = (Resolve-Path -LiteralPath '.\.venv-mcp\Scripts\python.exe' -ErrorAction Stop).Path
uv pip install --offline --python $python --no-index --find-links $house --require-hashes --no-deps -r $runtime
if ($LASTEXITCODE -ne 0) { throw '安装依赖失败' }
uv pip install --offline --python $python --no-index --no-deps $wheel
if ($LASTEXITCODE -ne 0) { throw '安装项目失败' }
uv pip check --offline --python $python
if ($LASTEXITCODE -ne 0) { throw '依赖检查失败' }
& $python -m sql_safety_executor doctor sqlite --require-module fts5 --json
if ($LASTEXITCODE -ne 0) { throw 'SQLite 检查失败' }
```

`--no-deps` 依赖完整的冻结清单。只提供顶层依赖时须先在构建机补齐。保留受管基础 Python 和 `.venv-mcp`，Host 指向 `$python` 表示的完整路径。若仅使用 MySQL，可跳过最后两行。只用普通 SQLite 表时可移除 `--require-module fts5`。[本次 Windows 和 Linux 的部署对照](../validation/v3.8/V3_8_4_AGENT_EVAL_2026_12_20_ZH.md#windows-offline)

### 部署空间与复用范围

下表是 v3.8.4 在 Linux x86_64、CPython 3.12.14、SQLite 3.53.1 上的实测样本。三种安装均包含相同版本的 71 个运行依赖，均从新 stdio 进程查到示例库的 5 行订单。环境大小按完成查询后的磁盘占用计算，另计受管 Python 约 109 MiB，同机可共用。已有兼容解释器时可省去这份下载与安装。

| 部署方式 | 本次占用 | 可复用的部分 |
| --- | --- | --- |
| uv 从源码安装 | 环境约 107 MiB，其中约 84 MiB 与同一文件系统上的 uv 缓存共享硬链接 | 同机再次安装可复用已缓存的包。跨文件系统、其他平台或复制安装时，共享情况可能不同。 |
| pip 安装项目 wheel | 环境约 154 MiB，含 pip 和约 57 MiB 字节码 | 项目 wheel 约 395 KiB，仍需取得运行依赖。可从受信任的内部包索引或本地目录获取。 |
| pip 按离线清单安装 | 环境约 154 MiB，另有约 22.2 MiB 的 wheel 集合 | 可集中保存、重复分发。72 个 wheel 中有 9 个依赖包带平台标签，换平台或 Python 版本后重新准备并复验。 |

uv 在本次查询后生成约 19 MiB 字节码，后续加载更多模块时占用还会变化。保留旧环境以便回退时，请预留两套环境的空间。项目 wheel 的版本号相同也可能对应不同构建，更新时核对文件散列并优先在新环境安装。

<a id="sqlite-fts5-support"></a>

### FTS5 报表的支持范围与迁移

| 需要决定的事 | 核对方法 |
| --- | --- |
| 运行库是否满足前提 | 用目标 Python 执行 `-m sql_safety_executor doctor sqlite --require-module fts5`，确认版本和模块。连接目标文件及实际报表另验。 |
| 能否交付报表 | 本批专项覆盖 3.53.1、3.54.1 和 3.55.0 的指定构建。用实际别名、原有授权和注册 Skill 核对命中 ID、行数、排名及标签值，包括 NULL。精简构建缺少的模块没有得到验证。 |
| 是否适合迁移 | 对 `content='', contentless_unindexed=1` 且保留未索引列的表，改名前优先选用已验证的 3.55.0 构建或确认包含对应修复的构建。若还启用了 `locale=1`，须另验写入。用拟执行迁移的进程核对运行库，读取报表的 MCP 可能使用另一份库。 |

**迁移前**用一致备份生成副本，记录原有命中、计数及标签。在副本执行计划中的写入或改名，关闭所有测试连接后重新打开，分别用原生 SQLite 和目标 MCP 核对原报表。旧版改名可能留下原名的内容表，出现计数正常、读取标签失败的情况。**已有异常时**保留现场和改名前备份，优先从备份或可信业务源在副本恢复并验收。更换读取进程的运行库不会自动修复旧文件。不要自行改动内部表。

v3.8.4 对单库和已附加库中的获准 FTS5 报表都核验声明需要的存储。定义缺失或不匹配时，即使只要求行数，也可能返回 `virtual_relation_unsupported`。只有拒绝回执时，报告“本次未取得结果”。备用报表须已获授权，且满足相同数据范围、统计口径与时效要求。[验证与限制](../validation/v3.8/V3_8_4_SQLITE_355_2026_12_19_ZH.md) · [SQLite 改名修复](https://github.com/sqlite/sqlite/commit/4259cf526426208b1e5514e5f04c056e68958ebc) · [SQLite 写入修复](https://github.com/sqlite/sqlite/commit/f879fb18cd81586e8caad7cc532575525ac1bd8e)

在[本批恢复实验](../validation/v3.8/V3_8_4_SQLITE_355_2026_12_19_ZH.md#file-exchange)中，Python 3.12 的 `iterdump()` 输出直接交给新库的 `executescript()` 未能还原这些 FTS5 文件。优先使用 [SQLite 在线备份](https://sqlite.org/backup.html)，并在恢复后重开副本，核对报表实际值。

#### 已验证的报表形态

SQLite 3.53.1 和 3.54.1 均已验证经授权视图读取跨库同名 FTS5 根的计数与存在性查询。[跨库同名 FTS5 验收](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-attached-report-fixes)

仅授权附加库的 FTS5 视图时，若未被查询的主库同名普通对象、RTree 或 RTree_i32 导致 SQLite 把 FTS5 影子表标为普通表，执行器在同一读事务中核验目标 FTS5 根和实际存储定义。已验证 `col=0` 和 `loc=1` 分别与 `columnsize=0` 和 `locale=1` 等效，包括同名 RTree 与缩写并存的情况。存储定义无法核实时返回 `virtual_relation_unsupported`，可达视图或局部 CTE 的来源名无法唯一归属时返回 `view_scope_unresolved`。[RTree、选项缩写与授权对照](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-rtree-prefix-followup)

未被报表引用的主库同名 `fts5vocab` 也可能影响附加库 FTS5 的影子表分类。执行器识别这个无影子表的内置模块，并按同一套规则核验获准视图的 FTS5 依赖。目录分类还取决于连接的 schema 初始化顺序。[同名词汇表验收](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-vocabulary-collision)

运维连接可以用 `PRAGMA module_list` 核对实际运行库加载的模块。全模块 SQLite 3.53.1 和 3.54.1 已验证主库同名的 `dbstat`、`fts3tokenize`、`fts4aux`、`geopoly`、`fts3`、`fts4` 使用带参数的声明时，附加库的获准 FTS5 报表可读取普通明细、计数和排名。其中支持零参数的五种模块也可省略参数括号。执行器仍在同一读事务中逐项核验目标 FTS5 根及其存储定义。[模块清单与报表验收](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-mixed-shadow-collisions) · [无括号声明的逐项对照](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-peer-without-parentheses)

v3.8.4 还覆盖两种情况。虚表声明在 `USING` 或模块名等词首出现 U+FEFF 时，执行器按 SQLite 的分词边界识别分隔符，保留名称内部的字符。主库已有的影子表若恰好与附加库的 FTS5 根同名，也按实际存储定义核验。升级时无需修改表名、重建索引或扩大读取范围。更新安装包并重启目标 MCP 后，用原别名和原授权复验业务报表。[版本验收](../validation/v3.8/V3_8_4_SQLITE_FTS5_2026_12_13_ZH.md)

FTS5 的完整选项名和 SQLite 接受的前缀按相同规则解析。布局推导与外部内容表核验共用解析结果，覆盖无内容表、保留未索引列的无内容表，以及由独立业务键标识行的外部内容表。新建定义时可以使用 SQLite 文档列出的完整名，使选项含义一目了然。[存储选项及外部内容验收](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-storage-option-semantics)

只授权 FTS5 报表视图时，可在视图内按 `rank` 取首条命中。声明解析保留 `0xCAFE`、`1_000` 等数字样式裸名称的原文，适用于 FTS5 列名、外部内容表名和行键。多个 `prefix` 选项可按 SQLite 的累加语义使用。验收搜索报表时，同时核对命中行和排序后的业务结果。[排名和声明验收](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-ranked-report-and-declaration-fixes)

已有 FTS5 表若把 `columnsize`、`detail`、`locale`、`tokendata`、`contentless_delete` 或 `contentless_unindexed` 的同一设置写了多次，更新执行器后可按原授权读取。比如 `columnsize=0,columnsize=0` 保持不创建 `_docsize` 表的布局，`detail=columns,detail=c` 在受测版本上含义一致。同一拼写重复且该选项有冲突值时仍返回 `virtual_relation_unsupported`。建议新建表时每项只写一次。无需修改已有表来应用此次补修。[重复声明的兼容范围](../validation/v3.8/V3_8_4_SQLITE_FTS5_2026_12_13_ZH.md#fts5-equivalent-options)

迁移已有实例时，先保留当前 Host 启动配置、旧解释器和旧安装包。为候选 wheel 建独立环境，用实际解释器核对 SQLite 版本与 `SELECT sqlite_source_id()`，再在在线备份副本上验证业务报表、已注册 Skill 及使用中的 Apps 重查。副本验收通过后，在维护窗口逐一更新启动命令并重启实例。每次用该 Host 核对工具调用、关键业务结果及实际加载的库，再迁移下一个。回退时恢复该 Host 的旧启动命令并重启。数据库文件继续使用原有日志模式。[SQLite 在线备份](https://sqlite.org/backup.html)

<a id="sqlite-wal-reset"></a>

## SQLite 文件库的 WAL-reset 升级方案

WAL-reset 是 SQLite 引擎的一项罕见竞态，可能损坏数据。下表用于评估该风险。MCP 自身的运行库另须满足上面的首发兼容约定。WAL 风险的处置优先级取决于同一数据库文件上实际执行写入或 checkpoint（将已提交的 WAL 页写回主库）的连接。普通只读连接的数量本身不触发该问题。[SQLite 官方风险说明](https://www.sqlite.org/wal.html#walresetbug)

先用运维连接对目标文件执行只读查询 `PRAGMA main.journal_mode;`。若返回 `wal`，列出指向同一文件的 MCP 实例、连接别名、其他应用和定时任务，确认谁会写入或执行 checkpoint。SQLite 默认可以自动 checkpoint，单个适配器的操作锁只覆盖该实例。[日志模式查询](https://www.sqlite.org/pragma.html#pragma_journal_mode) · [自动 checkpoint](https://www.sqlite.org/wal.html#automatic_checkpoint)

| 已确认的部署情况 | 维护安排 |
| --- | --- |
| 文件使用非 WAL 模式 | 按常规维护节奏更新。以后启用 WAL 时重新评估。 |
| 使用 WAL，所有写入和 checkpoint 均由同一连接串行承担 | 按常规节奏更新。新增独立写入连接或 checkpoint 任务时重新评估。 |
| 使用 WAL，多个连接可能同时写入或执行 checkpoint | 核对每个参与进程实际加载的 SQLite 构建。全部已有修复的，继续常规维护。对仍缺补丁的进程优先安排定向升级。 |
| 日志模式、写入来源或补丁状态未知 | 标记为待核实，先补齐缺失信息，再选择上述分支。 |

**需要定向升级时**，选用明确包含修复且仍受维护的构建。上游从 3.51.3 起包含修复，发行版可回移补丁。以 Ubuntu 24.04 为例，`3.45.1-1ubuntu2.10` 在 `noble-proposed` 中包含此修复，进入 `noble-updates` 的 `.11` 明确排除了它。评估时核对软件包变更记录和应用实际加载的库。若升级暂时无法安排，可将该文件的全部写入与 checkpoint 暂时集中到同一串行连接。[SQLite 发布记录](https://www.sqlite.org/releaselog/3_51_3.html) · [Ubuntu .10 变更记录](https://lists.ubuntu.com/archives/noble-changes/2026-November/060747.html) · [Ubuntu .11 变更记录](https://lists.ubuntu.com/archives/noble-changes/2026-November/061241.html)

用 SQLite 在线备份生成一致副本，在副本上使用拟部署的 MCP 构建和 SQLite 运行库验证正常写入、关闭后重开的关键数据和业务查询。若依赖 JSON 或 FTS5 视图，使用业务实际授予的权限核对列读取和行数。副本演练验证应用兼容性，构建记录用于确认补丁。演练通过后，在维护窗口切换并重启相关进程，重新核对各进程实际加载的库和补丁来源。[在线备份](https://www.sqlite.org/backup.html) · [项目视图计数复现及补修验证](../validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md)

## 密钥

```toml
mysql.password = { value = "literal" }        # 三选一
# mysql.password = { env = "DB_SECRET" }
# mysql.password = { file = "secrets/password" }
```

不提供失败回退，不做 `strip()`；空密钥拒绝。文件 UTF-8，最多 65536 字节；末尾换行属于密码内容。不存在的环境变量、文件错误、无效 UTF-8、双来源对象都报错。环境变量只有经 `{env=...}` 显式引用才使用，不允许借此覆盖其他配置。

实际凭据不要提交。私有 `config/*.toml`、`config/secrets/` 已忽略；公开样例仅保留占位或明确的环境引用。配置错误脱敏不替代操作系统文件权限和 Host 的凭据隔离。

本地部署可使用 `config/server.toml`、`config/connections.toml` 和 `config/skills.toml`。密码文件放在 `config/secrets/`，并通过 `{file=...}` 引用。机器专用的 MCP 启动配置使用根目录 `mcp_config.local.json`，本地操作说明使用 `config/LOCAL_SETUP.md`，这两项同样加入 Git 忽略规则。公开的 `mcp_config.json` 保留通用路径占位符。私有 TOML、密钥与本地客户端配置应限制为仅当前用户可读写。复制客户端配置时采用实际安装了服务包的 Python 绝对路径。

## 读取和写入

`read.mode = "deny"` 阻止读取。`allowlist` 只授权列出的关系，空集合不授权；`all` 必须显式设置，覆盖配置默认 schema，不能同时填写 `tables`／`relations`。跨 schema 使用 allowlist＋明确组件。表名不允许 `*`。裸声明绑定默认对象，也接受默认 schema 限定引用；temp／aux／其它库同名对象不继承。查询继续检查只读语法、系统 schema、文件操作、锁读、UNION 和表范围；旧的部分检查 `execute_sql()` 已移除。

Query Skill 的发现、详情和执行共享读取准入判断；即使 SQL 为 `SELECT 1`、没有声明表，deny 或空 allowlist 下也不可执行，并从 `available_only=true` 的发现中隐藏。明确未授权的依赖先拒绝；MySQL CTE 大小写歧义可以在最低必需依赖已授权后触发一次无物理表的常量能力探测，成功结果按适配器缓存，失败保持精确比较并在 30 秒后允许重试。启动目录扫描仍无数据库 I/O；schema readiness 是另一项元数据检查。

通过读取准入和声明表范围检查后，发现/详情使用执行侧 SQL 策略预检缓存模板，包括 UNION 开关和按目标连接解析的表范围。禁止 UNION 的连接会隐藏相应 Skill，完整列表/详情给出原因；另一明确允许 UNION 的连接仍可使用同一模板。预检不执行业务 SQL、不重读文件、不跨连接缓存授权结论。Query Skill full 的 tables 是声明／推断并集，declared_tables 和 inferred_tables 区分来源；静态 SKILLS.md 只列声明。物理表声明保留名字中的真实字符和空格，不能把 CTE 别名当作实体依赖；SQLite 表身份只折叠 ASCII 大小写，MySQL 物理表授权继续精确匹配。执行期仍重新验证，executable=true 不保证参数、数据库状态或 SQL 方言一定满足执行要求。详见[最新验收](../validation/v3.8/V3_8_1_FOLLOWUP_2026_10_13_ZH.md#cte-依赖与实际名称规则修复2026-10-14)。

`exclude_profiles = ["DEMO", " demo "]` 的快照等同于 `["demo"]`；`[]` 不排除任何 profile，`[""]` 或纯空白项以 `nonempty_profile_name_required` 报错，数字/布尔值不会转为字符串。该规范化只用于 profile 标签，不适用于密钥内容。此项修复会让之前误写大小写或空白的排除配置真正生效，重启前应运行 `config check/explain` 核对。

`allow_union = true` 还要求有效表范围。特别注意：旧空白名单读取本来较宽松，但 `ALLOW_UNION=1` 与旧空名单组合仍禁止 UNION。迁移成 `mode="all"` 时必须保留 `allow_union=false`，除非另行明确扩大权限。不能将旧配置字段机械逐项转换。

自 v3.8.1 起，服务启动时会把每个连接的读取状态、表范围类型（all 或含表数量的 allowlist）和 UNION 状态写入 MCP instructions，供 Agent 在编写 SQL 前参考；不列表名、主机或路径，超过 12 个连接时只给数量。修改这些字段后需重启服务并刷新 Host 工具定义。该文本只是指导，执行时仍由完整读取策略独立检查。

`read.tables` 的大小写规则（v3.8.1 起）：SQLite 连接仅折叠 ASCII 大小写；MySQL 连接保留配置中的大小写并精确匹配，因为 `lower_case_table_names=0`（Linux 默认）时 `Orders` 与 `orders` 是不同的表。MySQL 条目应写成数据库中的存储名；在不区分大小写的服务器上，大小写不同的查询引用也会被拒绝。`mode = "all"` 不列默认 schema 内的表名白名单；schema 范围仍须检查，不能据此跨库。Skill schema readiness 也使用对应连接的表身份；它只观察可用性，不授权执行。见 DRR-2026-076 及本页 v3.8.2 范围更新。

10 月 12 日复核后的读取子集保守拒绝关系括号组、单引号对象、ODBC 包装和 TABLE 表达式；可用标准标识符引用及受支持的 JOIN／CTE。v3.8.2 起，CTE 按实际方言处理：SQLite 支持前向引用和隐式递归；MySQL 保持定义顺序与显式递归自引用，不豁免实际同名物理表。内置 PRAGMA 对象名保留，普通 `pragma_` 列、别名及非保留业务表名允许。`read.mode="all"` 仍执行结构、系统对象等检查，不能绕过这些限制。

`describe_table()` 自动采集已授权表的索引，没有新增 TOML 开关，`get_full_schema()` 不含索引。采集固定限 128 个索引、2048 键项和 64 KiB UTF-8 索引数组，独立于 `limits.result_chars`；时间沿用配置 query timeout，仅索引阶段协作式生效。超限／失败返回 `indexes_status="unavailable"`、`indexes=null`，保留列信息；不能解释为无索引。SQLite 元数据明确读取 main，普通 SQL 会话的临时对象仍由可信扩展负责。索引名等新增披露和采集成本属于已接受取舍，见[最终复核](../validation/v3.8/V3_8_1_REVIEW_2026_10_12_ZH.md)。

Mutation Skills 的写入权限是五层配置与既有执行检查的交集：

1. `skills.enabled = true`。
2. `skills.mutation.enabled = true`。
3. 连接在 `skills.mutation.allowed_connections` 中。
4. `connections.<id>.mutation.enabled = true`。
5. Skill 在 `connections.<id>.mutation.skills` 中（或显式 `"*"`）。

Skill 的 `databases`、`connection_ids`、profile、参数、就绪和托管计划仍继续收紧作用域。读表白名单不会普遍限制 Mutation Skills。关闭读取不自动撤销已显式授权的写入，托管 preview 和内部就绪仍可能读取其业务表。删除了旧 default-only 兼容授权；空连接准入名单不允许默认连接写入。

## 默认审批流程（2026-10-01 决策）

继续以 preview/execute 为默认，保持 `skills.mutation.mrtr.enabled = false`；这沿用现有模型及公开模板默认值，不是配置迁移或禁写开关。10 月 1 日所测 Codex IDE 已完成主要原生审批交互，所测 Copilot 会话被协议门槛拒绝；不足以概括全部客户端的支持情况。只有核实实际 Host 的协议、能力、审阅展示和决定续接后，才在对应部署显式开启 MRTR。见[验收复核](../validation/v3.8/V3_8_MRTR_NATIVE_2026_10_01_ZH.md)。

preview/execute 的人工交互由可信 Host 负责，可用专用 Host 代码强制执行；只在提示词中要求 Agent 询问，则仅是行为约定。MRTR 在自身入口强制校验批准响应，仍不能证明来自真人，也不会关闭旧入口。审批失败、取消、超时或结果未知后，不应自动改走另一入口写入；必须按原任务授权重新审阅，结果未知时先核对业务状态。需要防止客户端自行批准时，应采用尚未实现的独立授权设计，见[安全边界](../security/V3_8_SECURITY.md#where-approval-is-enforced)。

## 逐字段迁移

| 旧字段 | TOML 归属 | 说明 |
| --- | --- | --- |
| `DEFAULT_DB_CONNECTION` | server: `server.default_connection` | 必填 |
| `DB_CONNECTIONS` | connections: `connections` 的键 | 移除重复注册列表 |
| `DB_TYPE` / `DB_<ID>_TYPE` | `connections.<id>.type` | 不继承默认目标 |
| `DB_USER/HOST/NAME`（含命名形式） | `connections.<id>.mysql.user/host/database` | 每个 MySQL 连接完整声明 |
| `DB_PASSWORD`（含命名形式） | `connections.<id>.mysql.password` | 三选一显式密钥来源 |
| `SQLITE_DATABASE_PATH` / `DB_<ID>_SQLITE_DATABASE_PATH` | `connections.<id>.sqlite.path` | 相对声明文件，非 cwd |
| `SQLITE_PROGRESS_HANDLER_INTERVAL`（含命名形式） | `connections.<id>.sqlite.progress_handler_interval` | 正整数 |
| `QUERY_TIMEOUT_SECONDS` / `CONNECT_TIMEOUT_SECONDS` | server: `defaults.timeouts.query_seconds/connect_seconds` | 仅这两项可继承 |
| `DB_<ID>_QUERY_TIMEOUT_SECONDS/CONNECT_TIMEOUT_SECONDS` | `connections.<id>.timeouts.query_seconds/connect_seconds` | 覆盖公共值 |
| `ALLOWED_TABLES`（含命名形式） | `connections.<id>.read.mode/tables` | 默认 deny，空 allowlist 拒绝 |
| `ALLOW_UNION`（含命名形式） | `connections.<id>.read.allow_union` | 处理旧空名单例外 |
| `DB_<ID>_ALLOW_MUTATIONS` | `connections.<id>.mutation.enabled` | 连接开关 |
| `DB_<ID>_MUTATION_SKILLS` | `connections.<id>.mutation.skills` | 不与其他名单自动合并 |
| `MCP_TOOL_TIMEOUT_SECONDS` | server: `server.tool_timeout_seconds` | 0 禁用 |
| `ENABLE_SCHEMA_TOOLS` | server: `tools.schema` | 保留历史 sample 开关语义 |
| `ENABLE_TABLE_SUMMARY` / `LARGE_TABLE_THRESHOLD` | server: `tools.table_summary/large_table_threshold` | 默认 false / 1000 |
| `MAX_RESULT_ROWS/MAX_RESULT_CHARS` | server: `limits.result_rows/result_chars` | 0 不限额 |
| `MAX_SQL_LENGTH` | server: `limits.sql_chars` | 0 不限额 |
| `MAX_SCHEMA_TABLES/MAX_OVERVIEW_TABLES` | server: `limits.schema_tables/overview_tables` | 0 不限额 |
| `ENABLE_TOOL_TELEMETRY` | server: `observability.telemetry.enabled` | 默认 false |
| `TOOL_TELEMETRY_LOG_PATH/TOOL_TELEMETRY_SAMPLE_RATE` | server: `observability.telemetry.path/sample_rate` | 采样越界直接报错 |
| `ENABLE_SKILLS` / `SKILLS_DIR` | skills: `skills.enabled/directory` | 缺 Skills 引用即关闭 |
| `SKILLS_LIST_DEFAULT_DETAIL` | `skills.discovery.default_detail` | 默认 summary |
| `SKILLS_LIST_AVAILABLE_ONLY_DEFAULT` | `skills.discovery.available_only` | 默认 true |
| `SKILLS_CHECK_SCHEMA_ON_LIST` | `skills.readiness.check_schema` | 保留执行侧作用 |
| `SKILLS_EXCLUDE_PROFILES` | `skills.policy.exclude_profiles` | 授权限制 |
| `SKILLS_ALLOW_MUTATIONS` | `skills.mutation.enabled` | 默认 false |
| `SKILLS_ALLOW_MUTATION_CONNECTIONS` | `skills.mutation.allowed_connections` | 空名单不授权任何连接 |
| `MUTATION_PREVIEW_TOKEN_TTL_SECONDS` | `skills.mutation.preview.ttl_seconds` | 越界报错，不回落 |
| `MUTATION_PREVIEW_TOKEN_STORE_MAX_ENTRIES` | `skills.mutation.preview.max_entries` | 越界报错，不回落 |
| `MUTATION_PREVIEW_TOKEN_SECRET` | 移除，无替代项 | 旧参数已过时；令牌依旧随机单次句柄 |
| `SKILLS_AUDIT_LOG/SKILLS_AUDIT_QUERIES/AGENT_ID` | `skills.audit.path/queries/agent_id` | best-effort，不改变认证语义 |
| 旧启动器固定 INFO 级别与带时间戳的文件日志（没有 `LOG_LEVEL` / `LOG_FILE` 配置项） | server: `observability.logging.level/path` | 新增显式配置；默认仅 stderr，设置 path 后同时写文件 |

旧公共模板保存在 [历史配置](../history/config/)，供人工比对；不提供兼容加载或自动授权转换。

## 扩展导入与切换

| 旧导入/调用 | v3.8 |
| --- | --- |
| `from mutation_base import MutationBase, ManagedMutationBase, ManagedMutationPlan, ManagedMutationValue` | `from sql_safety_executor.skills import ...` |
| `from fastmcp.exceptions import ToolError`（业务 Skill） | `from sql_safety_executor.skills import OperationError` |
| `from audit import AuditLogger` | `from sql_safety_executor.observability.audit import AuditLogger`；路径显式传入 |
| `import skill_loader` 的全局缓存方法 | 实例化 `sql_safety_executor.skills.catalog.SkillCatalog`；服务运行时持有自己的实例 |
| `from db_adapter import ...` | `sql_safety_executor.database.models/base/mysql/sqlite/outcomes/registry` |
| `SQLiteAdapter(path)` / `MySQLAdapter()` | 使用显式 `DatabaseConfig`，或服务实例 `ConnectionRegistry` |
| `execute_sql(sql)` | 完整策略入口 `core.queries.query(runtime, sql, context, connection_id)` 或 MCP `query` |
| `python start_server.py` | 控制台命令或 `python -m sql_safety_executor serve --config ...` |

无 `sys.path` 注入。配置中可指定外部可信目录；解析后定义和源码必须在所声明目录边界内。Python Skill 可以执行任意进程权限内代码；这里不是沙箱。

<a id="host-stdio"></a>

### 更新实际 Host 的启动配置

仓库中的 [mcp_config.json](../../mcp_config.json) 适用于要求顶层 `mcpServers` 的客户端，示例指向仓库的 SQLite 配置。[VS Code 的 `.vscode/mcp.json`](../../README_ZH.md#vscode-stdio) 使用顶层 `servers`。修改模板或私有副本 `mcp_config.local.json` 不会自动更新 Host 已保存的入口。

按上方[离线审阅流程](#离线审阅配置)生成片段后，检查服务名、解释器、配置路径和密码变量名。若密码来自环境变量，Codex 片段列出 `env_vars`，VS Code 使用 `${env:变量名}` 引用，通用 `json` 片段仅生成命令和参数。所有格式都需要 Host 自己取得所引用的变量值。只合并已审阅的服务条目，保留其他服务与本地设置。

Codex 使用 `~/.codex/config.toml`，也可以在受信任项目中使用 `.codex/config.toml`。以下示例采用项目 `config/` 下的私有部署配置。请将两处路径换成 Host 实际启动位置的绝对路径，保留虚拟环境的 Python 入口。

```toml
[mcp_servers.sql-safety-executor-mcp]
command = "/absolute/path/to/project/.venv-mcp/bin/python"
args = ["-I", "-m", "sql_safety_executor", "serve", "--config", "/absolute/path/to/project/config/server.toml"]
```

备份后同时更新可执行文件和参数。仍引用已删除 `start_server.py` 的条目会在握手前退出。保存后重新连接服务，必要时重启扩展。从当前 Host 会话调用 `list_connections` 确认目标别名，再通过该别名复验获准报表。运行仓库示例时，主配置换成 `config/examples/sqlite/server.toml` 的绝对路径，按上方[运行库检查](#sqlite-runtime-minimum)核对版本和订单数。离线检查或独立客户端通过，都不能证明原会话已刷新。[Codex 官方 MCP 配置说明](https://developers.openai.com/codex/mcp)

**切换与回退。** 切换前先确认在途写入结果。重启会使未使用的令牌失效。回退时恢复配套的旧解释器、依赖、TOML、密钥引用、证书、Skill 和 Host 入口，重启目标进程，按原别名复验工具与报表。旧加载器可能拒绝新版字段。保留原始配置副本可避免临时删掉发布限制或证书校验。若旧版无法满足当前连接或发布要求，请先暂停切换。回退不撤销已提交的写入，结果不明时先查明业务状态，勿自动重试。

## v3.8.1 查询错误与发布前接口决定（2026-10-13）

维护者确认项目未正式发布：旧 `.env`、旧启动入口、旧 SDK 迁移及假想历史调用方兼容，不纳入本轮修复；现有历史迁移说明保留供参考，不增加兼容加载或旧接口包装。更好的设计应主动报告并建议。版本仍为 3.8.1。

SQLite IN/NOT IN 裸关系也受 read.tables 与内置 PRAGMA 检查。当时限定名需匹配限定条目；本次 v3.8.2 已统一默认对象身份，`orders` 与 `main.orders` 授权等价，但不授权 temp／aux 等其它 schema。字符串关键字不触发 UNION／FROM 规则。MySQL CTE 使用连接测得的 ASCII 比较规则，能力未知时保守精确；含 UNION 的递归写法受 allow_union 控制。SQL／策略失败通过 success=false/error_code/error 与可选 hint 返回；Query Skill 不再以 Error: 字符串识别数据库失败。详情与当时未验证环境见[本轮记录](../validation/v3.8/V3_8_1_FOLLOWUP_2026_10_13_ZH.md)。

## v3.8.1 读取函数限制

raw query 与 Query Skill 默认拒绝真实 GET_LOCK／RELEASE_LOCK／RELEASE_ALL_LOCKS／SLEEP／BENCHMARK 调用，两种数据库一致，无新增配置开关或全面函数白名单。含此调用的 Query Skill 模板启动时跳过并记录固定原因；字符串、普通列／别名和 CTE 声明不受该名字限制，同名自定义实际调用仍受限。不要把 Query Skill 当作例外，现有写入批准规则不变。v3.8.2 已将 SQLGlot 30.22.0 作为锁定运行依赖并接入 SQLite authorizer；下方按日期的小节保留 v3.8.1 阶段范围，当前契约见本文 v3.8.2 小节。见[范围与验收](../validation/v3.8/V3_8_1_PHASE123_2026_10_14_ZH.md)。

## 实体名称与最后身份补修（2026-10-14）

read.tables 和 Skill 声明的 tables 是名称声明，保留真实空白及引号字符；首个点号区分 schema 与 name，SQL 引用则从 token 保留组件。标签的 trim／lower 规则不能用于实体授权。SQL 语法中的一层引号／转义由策略从原始 token 解码，连续空白不会被整体压缩。元数据工具的标识符语法仍更窄。当前检查与已完成的最后重启核验见[最后验收](../validation/v3.8/V3_8_1_PHASE123_2026_10_14_ZH.md#提交前完整复核与补修2026-10-14)。


## 结构化关系与 schema readiness（2026-10-15）

read.tables=["main.orders"] 授权 FROM main.orders，不授权单个字面 FROM "main.orders"；read.tables=["main.main.orders"] 可授权 FROM main."main.orders"。声明字符串只在首个点分开 schema/name，不解析 SQL 引号；任意带点 schema 的声明语法未扩展。当时裸 grant 不自动授权限定引用；2026-10-19 收敛为下节的默认对象身份，裸名与默认限定名均可引用同一获准对象。元数据操作绑定默认 schema，不泄露字面点号对象。

默认 readiness 观察 SQLite main／配置的 MySQL database。其他显式 schema 的依赖返回 unverified_tables，不假报 missing_tables，也不由默认同名表替代；关闭 readiness 不增加表授权。full Skill 补充 schema 核验标志和两类数组，字符串展示不成为授权键。版本／运行依赖不变，生产 AST／authorizer 仍暂缓。见[本轮验收与支持边界](../validation/v3.8/V3_8_1_RELATION_IDENTITY_2026_10_15_ZH.md)。

## 2026-10-15：内部读取绑定与视图 readiness

表工具仍接收保守语法的裸 table_name；授权与生成 SQL 使用同一个结构化对象。SQLite 的 sample 和 get_table_summary(exact_count=true) 固定读取 main，避免同名 temp／aux 替代。MySQL 的生成读取与元数据绑定配置库，但同一会话的临时表仍可能遮蔽同名永久表；绑定配置库不提供临时对象隔离。配置数据库名逐组件引用，不能把 schema.name 作为单个标识符。

readiness 观察默认 schema 中 table／view，表发现工具仍只列普通表；关闭 readiness 不扩大授权。视图存在性不保证底层访问、列语义或可写。Mutation validate 的 valid 须为严格 bool、errors 若存在须为字符串 list、附加字段可 JSON 序列化；非法返回固定安全失败，执行阶段仍消费一次性令牌。无需新增 TOML 字段或 Agent 步骤；第三方 adapter 应实现 metadata_schema／get_read_relations。MySQL 临时对象生命周期另行设计。见[本批验收](../validation/v3.8/V3_8_1_SCHEMA_BINDING_2026_10_15_ZH.md)。

v3.8.2 元数据优化另外要求 adapter 实现 get_table_directory：仅返回有序 table_name／row_count，不执行用户数据扫描；昂贵估算放在 enrich_row_estimates，只处理公开工具已授权并截断的表。目录可免费取得估算的 backend 沿用默认补全方法；get_tables 便捷入口组合这两个方法。SQLite 统计仅在一次补全中批读，不新增 TOML 缓存开关，不自动 ANALYZE；limits.overview_tables／schema_tables 仍只改变返回上限，0 仍为不限。见[接口和验收](../validation/v3.8/V3_8_2_METADATA_OPTIMIZATION_2026_10_20_ZH.md)。

SQLite 目录只排除字面 sqlite_ 内部前缀，合法 sqliteX... 表／视图不能被下划线通配误过滤；此过滤不扩大读授权。该补修没有新增配置字段；见[字面前缀验证](../validation/v3.8/V3_8_1_SQLITE_PREFIX_2026_10_15_ZH.md)。


## v3.8.2：结构化声明与会话约定

`tables` 简写继续按首个点分开 schema/name；含点、引号或空格的业务名称优先使用结构化组件，字符串显示值不作为授权键：

```toml
[connections.demo.read]
mode = "allowlist"
relations = [{ schema = "main", name = "orders" }, { schema = "main", name = "main.orders" }]
```

这分别授权 `main.orders` 和 `main."main.orders"`，不自动互通。省略 schema 表示默认 schema 的对象；默认对象的裸名和限定名共享授权，temp/aux 同名对象不能继承。普通读取不因此增加 Agent 工具步骤。表工具输入仍是裸业务名称，但改为方言支持包络加安全组件引用：SQLite 可含点、空格、引用字符和超过 64 字符的名称；空名/NUL 不支持。MySQL 物理名继续遵守其长度、BMP 和尾空格限制，不对合法名称 trim。

Skill frontmatter 可声明相同身份；声明是额外约束／依赖，不能增加 grant：

```yaml
relations:
  - schema: main
    name: main.orders
```

Query Skill full 返回 `analysis_complete`；不完整推断为 `inferred_tables=null`，不可执行，不能当成无依赖。readiness 只观察 main／配置的 MySQL database；其他 schema 仍为 unverified。

MySQL 可配置 `mysql.sql_mode = ["STRICT_TRANS_TABLES", "NO_ENGINE_SUBSTITUTION", "ANSI_QUOTES"]`。该数组是完整集合，不是增量；不要无意移除严格模式。省略则继承首个初始化物理会话的完整集合，后续连接／重连保持该约定；不是每次请求探测。只接受展开的模式名称，ANSI/TRADITIONAL 等组合别名返回配置错误。解析适配 ANSI_QUOTES、NO_BACKSLASH_ESCAPES、PIPES_AS_CONCAT 与 HIGH_NOT_PRECEDENCE；前缀 NOT 按实际模式分组，! 始终高优先级，中缀 NOT IN／BETWEEN／LIKE 仍按原语法处理。可信扩展经任意 execute 或完整写事务后会销毁会话，增加重新连接成本；直接操作私有 engine 的扩展自行维护约定。

注释规则按实际连接方言生效。SQLite hint形块注释是普通注释；MySQL只支持已识别的计划提示子集，SET_VAR／资源／超时／未知提示仍不支持。无新增配置开关，原始SQL／会话／批准契约保持；[范围与验收](../validation/v3.8/V3_8_2_DIALECT_COMMENTS_NOT_2026_10_20_ZH.md)。

SQLite 使用连接独占及 `cached_statements=0`，authorizer 在编译至取完结果期间生效；固定目录／统计信息与受管写入为独立可信上下文；sample、精确计数及会读取数据的 SQLite 估算激活读取 guard，估算被拒时行数为 null，列／索引仍可用。视图可经已授权视图读取，底表不因此获得直接 grant。复杂／歧义来源、不支持的虚拟关系或预算超限返回明确拒绝；完整预算、缓存、同步取消和可信 schema/UDF 限制见[架构决议](../architecture/V3_8_2_SQL_SEMANTICS_ZH.md)。MySQL 无等价 authorizer，限定配置库本身不能防止同会话临时表遮蔽；会话销毁约定解决复用污染，不保证任意存储例程无副作用。


## 2026-10-19：范围、JSON／FTS 与执行保障

`all` 限定默认 schema；跨 schema 仍可用 allowlist 的结构化 `relations` 声明，不新增 all＋例外组合。`list_connections()` 的 policy 补充 `read_scope`／`default_schema` 事实，读取启用不等于存在性证明。SQLite 目录在明确授权下可读；COUNT(*) 与列读取保持一致，原始 PRAGMA／状态限制不变。

SQLite 支持内置 json_each/json_tree，MySQL 支持 JSON_TABLE；函数参数中的真实表、相关子查询和受限操作仍检查，不把内置函数名当作物理表 grant。SQLite FTS5 以已授权根表建立限定内部依赖，使用者无需直接授权影子表或 external-content 表；直接访问它们仍按原有 grant 检查。未知表函数模块不借用这些能力，其它虚表的普通扫描保持既有检查。

普通读取拒绝执行型 FOR UPDATE／FOR SHARE／LOCK IN SHARE MODE 及修饰，确认不执行的 EXPLAIN 仍可分析；执行型 EXPLAIN ANALYZE 继续拒绝。INTO @变量／@变量赋值与文件输出分别诊断；位置参数 ?／?1 不受此接口支持，可使用命名参数 Query Skill。

**authorizer 始终用于 SQLite 受控读取，本轮不增加 TOML 关闭开关。** 关闭会改变视图／实际对象的保障且增加两套行为维护成本，不能作为兼容性补丁。固定元数据／受管写入是内部限定上下文，不是对外的绕过参数。MySQL 没有等价 authorizer。新语义、成本及源码／安装／驻留状态见[补修记录](../validation/v3.8/V3_8_2_READ_CAPABILITIES_2026_10_19_ZH.md)。

## 当前解析契约：SQLGlot 单实现（v3.8.2）

读取与受管 INSERT／UPDATE／DELETE 计划均只用现有 SQLGlot 实现；`skills.mutation.managed_plan_parser` 配置、Python 解析器选择参数及 sqlparse 依赖已删除，无自动回退。若配置显式声明旧字段，须删除整项，包括值为 `"sqlglot"` 的声明；任何值都会触发严格配置错误，不作静默兼容。用 `config check/explain` 检查清理后的配置；`config explain` 不再提供此字段。配置仍是进程快照，修改后重启并重新预览，旧令牌不会跨进程恢复。

读取与写入准入仍独立；原 SQL／绑定、SQLite authorizer、人工批准、一次性令牌及事务结果契约保持。命令式 Mutation 中的任意 Python 回调仍是可信代码，不是解析器沙箱。

启动时没有实际执行连接，仅按 Skill 的 databases 尝试 SQLite／受支持 MySQL 模式候选；至少一种接受才加载。面向具体目标的发现／详情、预览和消费令牌后的执行前再次复验。MySQL 沿用每物理连接初始化／核验完整 sql_mode 的约定，不把另一个会话的一次探测永久套到整个池，也不新增每请求模式探测。

SQLGlot 不是完整数据库验证器，解析成功不证明数据库语义或授权正确；部分数据库非法语法仍能解析。本次不升级 SQLGlot 或改变既有私有适配，不承诺性能／token 收益。[2026-10-20 迁移记录](../validation/v3.8/V3_8_2_MANAGED_PARSER_2026_10_20_ZH.md)保留当时的双实现、观察期及测量结果，仅作历史出处；当前配置以本节为准。

## 2026-10-20 补修后的绑定与元数据约定

DRR-124／125已完成源码／安装补修，维护者重启后另通过34/34限定原生核验：合法单句读取支持终止分号后普通注释；受管计划按实际方言／会话共享执行侧真实绑定身份，不再把字面／注释／引用名称中的冒号当参数。当时双实现的绑定修复和旧路径尾注释限制保留在历史报告中；当前使用上节单实现契约。实际占位符与声明目标仍须精确匹配，过去为绕过误认而声明的假参数应删除；无需新增配置或grant。

get_full_schema列读取先授权和截断，再经get_columns_batch。MySQL每批最多199个表名加1个配置schema绑定，按精确返回名称投影；SQLite基类组合原逐表接口。扩展backend若定制MySQL列行为，应考虑新批量钩子，不提供旧接口探测兼容。没有新TOML开关或Agent步骤。Query Skill启动首个候选允许即可停止；具体连接的发现／预览／执行及消费令牌后仍按实际上下文核验。

纯分类缓存键增加声明绑定名，值／授权／状态不缓存。请求内纯读取分析只做研究，未加通用缓存。实现、成本及已知范围见[补修记录](../validation/v3.8/V3_8_2_READ_PLAN_REPAIR_2026_10_20_ZH.md)。以下保留此前仅审计时的开放记录。

## 2026-10-20 前次审计时的两项功能限制

DRR-124／125的历史审计曾发现尾注释误报multiple_statements及计划字面冒号误作参数，sqlparse回退也不能解决；[原评估](../validation/v3.8/V3_8_2_FINAL_AUDIT_2026_10_20_ZH.md)保留当时未修状态。后续已共享真实绑定身份并正确忽略无执行内容的尾部节点，原SQL及指令注释检查保留，无需修改配置或grant。[当前实现及验收](../validation/v3.8/V3_8_2_READ_PLAN_REPAIR_2026_10_20_ZH.md)。

## 读取结果与条件依赖（2026-10-21）

query／Query Skill／sample 共用实际列标签检查、带类型的 binary/base64 与非有限 float 编码，以及编码后的紧凑 JSON 数据字符限额。首行超限允许零行，返回截断原因及缩小列投影提示；sample 同时受请求 1～20 行上限约束。目录／列／索引描述不受此限额，完整协议帧／通知、SQL 回显、数据库执行／fetch 和模型 token 也不由此限制。result_chars=1 无法容纳空数组，配置明确拒绝；0 仍关闭该限额。无新增开关或依赖。

Skill的JSON名称条件依赖保留builtin／stored／unverified三态。启用readiness时，SQLite观察两个名称，按TEMP→main→附加顺序保留实际身份及覆盖完整性；最多32个schema，共用观察查询超时。完整确认无同名存储对象才判builtin，部分观察保留unverified。非默认schema仍按已有范围无法核验；关闭时无新探测，实际模块／grant／authorizer继续即时核验，只缓存纯语法。[当前契约及验收](../validation/v3.8/V3_8_2_ATTACHED_JSON_REPAIR_2026_10_21_ZH.md)。

内部adapter扩展钩子get_json_shadow_relations已由get_json_name_observation及专用不可变观察类型替换；None表示未观察，不保留假想旧接口兼容。不新增TOML开关或grant。DRR-136现已改用四类固定main绑定PRAGMA读取列／索引，业务名称不再遮蔽内部元数据函数；不新增TOML开关或扩大grant。索引N+2次目录读取及有界取回的代价见[补修记录](../validation/v3.8/V3_8_2_METADATA_PRAGMA_REPAIR_2026_10_21_ZH.md)。DRR-135/136统一重启后20/20限定原生通过；特殊附加／碰撞仍归属源码／安装。磁盘摘要不能单独证明驻留内存身份。
