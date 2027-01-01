# 配置示例说明

[English](README.md) | 中文

本目录提供公开 TOML 模板，与服务使用同一个严格配置加载器，不包含真实部署密钥。请在仓库根目录使用已安装服务及运行依赖的 Python 运行示例。

新建只读部署请看[首次使用](../../docs/guides/FIRST_USE_ZH.md)。从 v3.9.0a1 起，安装服务包后即可在仓库外生成配置。请在已有父目录下选一个新目录。`init` 不复用已有目录，即使目录为空。

- `init demo` 创建独立的 SQLite 库，只允许读取 `orders`，启用一个月报 Skill，关闭写入及两类发布。请保留原样示例供 `doctor demo` 使用。
- `init sqlite` 和 `init mysql` 只生成 `server.toml` 和 `connections.toml`。为每个允许读取的表或视图分别传入 `--table`。Skills 和写入均关闭。SQLite 要求已有数据库文件，但不打开该文件。MySQL 要求已设置密码变量，不连接远端。

使用仓库示例库、配置多连接、演练受控写入或查阅完整字段时，可选下方模板。Bash 示例使用 `.venv-mcp/bin/python`，请按实际安装位置替换。在 PowerShell 运行单条命令时可以改用 `.\.venv-mcp\Scripts\python.exe`。配置 Host 时通过 `--config` 传入 `server.toml` 的绝对路径。

使用 SQLite 模板的 SQLite 别名时，启动服务的 Python 必须实际加载 SQLite 3.53.1 或以上。MySQL 模板独立于宿主的 SQLite 版本。[运行库检查与迁移](../../docs/guides/CONFIGURATION_ZH.md#sqlite-runtime-minimum)

## 选择模板

| 目录 | 连接与默认目标 | Skills | 写入授权 |
|---|---|---|---|
| [reference](reference/server.toml) | SQLite `demo`，附可选 MySQL 配置段 | 默认关闭 | 无 |
| [sqlite](sqlite/server.toml) | SQLite `demo`，默认 `demo` | 关闭 | 无 |
| [mysql](mysql/server.toml) | MySQL `reporting`，默认 `reporting` | 未引用 Skills 文件，关闭 | 无 |
| [multi](multi/server.toml) | SQLite `demo`、MySQL `reporting`，默认 `demo` | 启用 Query Skills | 全局写入关闭 |
| [mutation](mutation/server.toml) | 独立 SQLite `demo_write`，默认 `demo_write` | 启用 | 仅允许 `demo_write` 上的 `sample-update-order-status`，MRTR 关闭 |

仓库模板中 `demo` 的读取白名单为 `orders`、`users`、`products`，启用的 MySQL 示例和写入模板仅允许读 `orders`。各组模板均未启用 UNION。白名单表示授权范围，表是否可用取决于目标数据库。Query Skill 是否可执行还取决于数据库类型、声明的连接范围/profile 和 schema 就绪检查。

## 查阅和复制完整参考模板

整组复制时保留文件名。主文件已按名称引用同目录的两个子文件。[server.toml](reference/server.toml) · [connections.toml](reference/connections.toml) · [skills.toml](reference/skills.toml)

读取名单中的三个表名有两个存在于内置 SQLite 库中。`list_tables` 返回 `orders` 和 `products`。授予 `users` 读取权限不会创建这张表。主文件引用了 Skills 模板，Skills 依旧按默认值关闭。Apps、写入、遥测和空闲回收也默认关闭。MySQL 配置段保持注释，校验和运行 demo 无需凭据。

注释覆盖可选字段、默认值、继承和互斥选项。按需取消字段及相应节标题的注释。文件内已有相同的节时，把需要的键合并进去。需要继承或保持未设置状态时，依照注释省略对应的键。

```bash
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/reference/server.toml
.venv-mcp/bin/python -m sql_safety_executor config explain --config config/examples/reference/server.toml
```

用于部署时，把文件复制到目标目录，再按下方路径表调整相对路径。已有配置时，将所需字段合并到现有文件。对新主文件运行 `config check` 和 `config explain`，确认默认连接、生效值和读取范围，再把路径交给 Host。

配置 MySQL 别名时，按 MySQL 段的注释启用该段，填写连接信息，选一种密码来源，并设置读取范围。若要默认使用这条连接，再修改 `server.default_connection`。

## 三份文件分别配置什么

每份被引用的 TOML 都声明 `schema_version = 1`。

- `server.toml`：连接文件、可选 Skills 文件及必填的默认连接；还可配置工具、输出限制、公共超时、日志和遥测。
- `connections.toml`：每个连接独立声明后端、数据库身份、凭据、读取范围和连接级写入权限。
- `skills.toml` 管理可信定义目录、发现、就绪检查、发布、全局写入准入、预览令牌、可选 MRTR 和审计。省略主文件对它的引用即可关闭 Skills。明确引用但文件缺失会报错。

启动必须传 `--config`，不会搜索 `.env`，也没有隐式 `DB_*` / `SKILLS_*` 配置覆盖。未知字段和非法类型会校验失败。配置内路径相对于声明它的 TOML 文件解析。修改配置、密钥或共享依赖后需重启。

`skills.policy.exclude_profiles` 接受字符串数组，去首尾空白、转小写并去重。例如 `["DEMO", " demo "]` 会排除 `demo`。空或纯空白项报错，`[]` 不排除任何 profile。发现和执行均遵守此策略。禁止读取或读取白名单为空时，无表 Query Skill 也不可用。

## 哪些实例允许发布 Skill

仓库模板省略或注释了 `[skills.publication]`，沿用旧行为。已启用 Skills 的 `multi` 允许更新 Query，`mutation` 允许更新两类定义。其他模板默认关闭 Skills。

在私有 `skills.toml` 中添加该节时，**两个开关均默认关闭**。以下设置保留启动加载和执行权限，该实例不再注册 `reload_skills`。

```toml
[skills.publication]
query = false
mutation = false
```

按需开启发布。允许[发布 Query](../../docs/guides/QUERY_SKILL_RELOAD_ZH.md) 时，`reload_skills()` 默认更新 Query。[发布 Mutation](../../docs/guides/MUTATION_SKILL_RELOAD_ZH.md) 还要求 `skills.mutation.enabled=true`，且必须显式指定 `skill_type="mutation"`。仅允许发布 Mutation 时，省略参数会被拒绝。发布 Mutation 可能导入可信 Python 并使受影响的预览失效，启用前请核对谁能修改定义目录。

## SQLite：检查与启动

SQLite 模板使用仓库自带的 `sample_data/demo.db`，无需凭据：

```bash
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/sqlite/server.toml
.venv-mcp/bin/python -m sql_safety_executor config explain --config config/examples/sqlite/server.toml
.venv-mcp/bin/python -m sql_safety_executor serve --config config/examples/sqlite/server.toml
```

`check` 和 `explain` 使用同一加载器解析配置与密钥来源，不连接数据库、不导入业务 Skill。`explain` 会脱敏密码，并显示生效设置、来源和本地路径。两者通过不代表数据库可连或 Skill 已就绪。`serve` 启动 stdio MCP 进程，正常使用时通常由 Host 携带这些参数启动。

## MySQL 与多连接

[生成 MySQL 配置](../../docs/guides/FIRST_USE_ZH.md#mysql)时，可按需使用 `--port` 和 `--tls-ca`。若复制了 `mysql` 或 `multi` 模板，请在私有副本的 `[connections.reporting]` 中设置主机、用户、数据库和读取表名单。以下两项可独立添加。

```toml
mysql.port = 13306
mysql.tls_ca = "certs/reporting-ca.pem"
```

- 端口使用 1 到 65535 的 TOML 整数，与 `mysql.host` 分开填写。省略时沿用驱动默认端口。
- 可信 PEM 文件的相对路径从 `connections.toml` 所在目录解析。此设置要求 PyMySQL ≥ 1.2，强制使用 TLS 并验证证书链及主机名或 IP。省略 `mysql.tls_ca` 时沿用驱动默认行为，不保证加密或身份校验。
- `config check` 离线检查驱动和 CA 文件。更换 CA 后重启服务，再对指定别名调用 `check_connection` 验证握手，并通过同一别名复验获准查询。

`mysql` 和 `multi` 模板都从启动进程解析 `REPORTING_DB_PASSWORD`。可在 Bash 中用以下命令检查公开模板。

```bash
read -r -s -p "Reporting database password: " REPORTING_DB_PASSWORD
export REPORTING_DB_PASSWORD
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/mysql/server.toml
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/multi/server.toml
```

IDE Host 也必须从自身启动环境获得该变量；仅在 `.env` 中写值不会生效。加载时会解析所有已配置连接的凭据，因此多连接模板即使默认 SQLite，也需要该变量。

也可在私有连接文件中改用密钥文件，三种来源只能选一种：

```toml
mysql.password = { file = "secrets/reporting.password" }
# 其它来源：{ env = "REPORTING_DB_PASSWORD" } 或 { value = "..." }
```

将此键放在目标 `[connections.<id>]` 表中，替换现有 `mysql.password`，不要重复定义。路径相对于该连接文件解析。密钥文件必须是非空 UTF-8，最大 64 KiB；空白和末尾换行都属于密码内容。读取失败不会尝试其它来源。不要把真实凭据写进受 Git 跟踪的模板。

多连接调用省略 `connection_id` 时使用显式默认目标；未知别名直接拒绝，不回退。读取工具不会自动查询所有连接；仅 `check_connection(scope="all")` 显式诊断所有配置目标，调用仍需符合用户允许的范围。

## 受控写入示例

此模板特意使用独立的可丢弃数据库，先创建一次：

```bash
.venv-mcp/bin/python scripts/setup_sqlite_demo.py --output local_data/mutation-demo.db
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/mutation/server.toml
```

初始化脚本拒绝覆盖已有文件。初始订单为 `id=1`、`status="pending"`。将下方参数保存到私有 JSON 文件，再传入其路径：

```json
{"order_id": 1, "new_status": "confirmed"}
```

```bash
.venv-mcp/bin/python -m examples.manual_mutation_approval \
  --config config/examples/mutation/server.toml --flow preview \
  --skill sample-update-order-status --connection-id demo_write \
  --params-file /absolute/path/to/params.json
```

参考 Host 展示审阅内容，仅接受期限内输入的字面值 `APPROVE`。批准后会真实修改该测试数据库。写入必须同时通过五项配置条件：Skills 开启、全局写入开启、连接在 `allowed_connections` 内、连接允许写入、Skill 在连接白名单中。读取白名单不是 Mutation SQL 的通用写入范围。若要使用 reset Skill，还须显式将它加入连接白名单，公开模板没有授予它权限。

使用 MRTR 时，在私有 Skills 文件中将 `skills.mutation.mrtr.enabled` 设为 `true`，参考 Host 传入对应部署的 `--config` 和 `--flow mrtr`。它要求 MCP `2026-07-28`、客户端表单能力及托管单语句 Skill。旧客户端仍可使用 preview/execute；不支持 MRTR 的调用会明确拒绝。服务端信任 Host 收集的决定，不独立认证真实人类。结果未知或响应丢失时不得自动重试，须先核对业务状态。重启会使未使用提案失效。

部署继续默认使用 preview/execute，仅对已验证的 Host 显式启用 MRTR。[10 月 1 日验收复核](../../docs/validation/v3.8/V3_8_MRTR_NATIVE_2026_10_01_ZH.md)记录了 Codex IDE 原生交互通过、Copilot 协议拒绝和剩余 UI 项目，不能概括为所有客户端均不支持 MRTR。启用 MRTR 仍保留旧执行入口，也不独立证明人工批准。审批失败或结果未知后，不得自动改走另一写入流程。

## 复制到本地配置时的注意事项

本地部署可使用已忽略的 `config/server.toml`、`config/connections.toml` 和 `config/skills.toml`。复制前检查是否已有配置，保留当前设置与密钥。应复制主文件实际引用的全部文件，并调整因声明文件目录变化而改变的相对路径：

| 字段 | 位于 `config/examples/<name>/` 的模板 | 复制到 `config/` 后 |
|---|---|---|
| SQLite demo `sqlite.path` | `../../../sample_data/demo.db` | `../sample_data/demo.db` |
| 写入 demo `sqlite.path` | `../../../local_data/mutation-demo.db` | `../local_data/mutation-demo.db` |
| 显式指定内置 Skills 的 `skills.directory` | `../../../skills` | `../skills` |
| 写入 demo `skills.audit.path` | `../../../logs/demo-mutations.jsonl` | `../logs/demo-mutations.jsonl` |
| reference 的遥测及 Skill 审计路径 | `../../../logs/tool_calls.jsonl`、`../../../logs/skill_audit.jsonl` | `../logs/tool_calls.jsonl`、`../logs/skill_audit.jsonl` |
| reference 的可选日志文件 | `../../../logs/server.log` | `../logs/server.log` |
| `files.connections` / `files.skills` | 同级文件名 | 文件仍同级时无需修改 |

按原样将参考模板复制到仓库 `config/` 时，只需改生效的 SQLite 路径。可选路径仅在显式填写后按表调整。省略带相对路径默认值的字段时，默认值按新文件所在目录解析。

`config/*.toml`、`config/secrets/` 和 `mcp_config.local.json` 已被 Git 忽略；`config/examples/` 是公开、受跟踪的模板目录。其它自定义位置需要另行添加忽略规则。Python Skill 是可信代码，目录边界检查不是沙箱；应使用显式且经过审查的路径。

## 审阅与切换配置

使用准备交给 Host 的服务解释器，将路径换成实际文件。首次部署可跳过 `plan`。

```bash
.venv-mcp/bin/python -m sql_safety_executor config schema connections
.venv-mcp/bin/python -m sql_safety_executor config check --config /new/server.toml --json
.venv-mcp/bin/python -m sql_safety_executor config plan --baseline /old/server.toml --config /new/server.toml --json
.venv-mcp/bin/python -m sql_safety_executor config host --config /new/server.toml --format codex
```

1. `schema` 可输出 `server`、`connections` 或 `skills` 的 JSON Schema，供编辑器补全。用 `check` 核对整套配置，包括默认别名、读取范围、写入设置和 `skills.publication`。
2. `plan` 按当前环境加载两套文件。检查变更字段及 `before`、`after` 中的策略。它不应用变更，不比较数据库、证书或 Skill 文件内容。即使没有差异，也不能确认运行中 Host 的状态或同一密码变量过去的值。
3. `host` 打印 `codex`、`vscode` 或 `json` 片段，不编辑客户端文件。请核对路径和变量名，在 Host 环境中提供密码变量。备份原入口，只合并已审阅的服务条目。
4. 切换前先查明在途写入结果。重启目标服务、刷新工具目录，并在实际 Host 中核对别名和获准报表。重启会使未使用的预览失效。回退时恢复配套的解释器、依赖、配置、证书、Skill 和 Host 入口，重启后再次核验。已提交的写入仍然保留。

另见[配置与迁移指南](../../docs/guides/CONFIGURATION_ZH.md)、[客户端指南](../../docs/guides/TEST_MCP_CLIENT_GUIDE.md)和[验收限制](../../docs/validation/v3.8/V3_8_VALIDATION_ZH.md)。


v3.8.2 另支持组件化的 `read.relations` 和完整可选 `mysql.sql_mode` 数组，见[当前配置契约](../../docs/guides/CONFIGURATION_ZH.md#v382结构化声明与会话约定)。这些示例保留简单授权；运行依赖已包含锁定的 SQLGlot。
