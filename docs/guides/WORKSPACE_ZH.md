# 用一个文件配置数据库，按需审核报表变更

[English](WORKSPACE.md) · [首次安装](FIRST_USE_ZH.md) · [完整配置参考](CONFIGURATION_ZH.md)

**只想查一张表，读完第一节就可以停下。** 3.9.0b1 提供单文件和分文件两种布局。已有 `server.toml`、`connections.toml`、`skills.toml` 可以继续使用。只有希望 Agent 起草改动、由人批准后再发布时，才需要独立的维护工作区。

## 1. 选一个编辑入口

已有 SQLite 文件和 `orders` 表时，可以直接把下面七行保存为 `server.toml`。相对路径从配置文件所在目录解析。只有一个别名时，程序会自动将它设为默认连接。

```toml
schema_version = 1
layout = "single"
[connections.west]
type = "sqlite"
sqlite.path = "reports.db"
read.mode = "allowlist"
read.tables = ["orders"]
```

也可以让程序生成文件。先完成[演示](FIRST_USE_ZH.md)，以下命令在有 `my-demo/demo.db` 的目录运行，`local` 需为新目录。

```sh
sql-safety-executor init sqlite --dir local --single-file --alias west --database my-demo/demo.db --table orders &&
sql-safety-executor config check --config local/server.toml &&
sql-safety-executor config host --config local/server.toml --format codex --name local-west
```

- 习惯表单时，用 `sql-safety-executor config wizard --output setup.html` 生成离线页面，在浏览器打开。页面不读取当前配置、不连接数据库。将生成的 TOML 存为新文件，核对路径后运行 `config check`。编辑器可用 `sql-safety-executor config schema single` 获取 JSON Schema。
- MySQL 可用 `sql-safety-executor init mysql --single-file --dir accounts --alias west --host db.example.org --database billing --user reports --password-env REPORTS_DB_PASSWORD --table invoices`。按部署填写，先为命令行和实际客户端分别提供同名环境变量。远程部署按需指定 `--tls-ca /path/to/ca.pem`。请勿把密码填入命令、表单或提示词。
- 编辑副本后用 `config plan --baseline local/server.toml --config candidate.toml` 比较。`config explain --config candidate.toml` 含本地路径，分享前先检查。表单生成、手写和维护提案最终都由服务端同一套加载器校验。静态检查未连接数据库，需用实际客户端查询获准表验证。
- 分文件入口使用 `[files]`。单文件使用 `layout = "single"`，两者不能混用。单文件启用 Skill 时需显式配置 `[skills.publication]`。保留旧分文件部署的省略语义，新增只读配置无需开放发布工具。

## 2. 让 Agent 起草报表，可选

本节沿用上面的 `local/server.toml`。`maintenance init` 只接受 `layout = "single"` 的单文件。若已有分文件配置，请在新目录用 `--single-file` 另建试用配置，保留原件。初始配置需要一个只读允许名单连接，不含 `[skills]` 或 `[observability]`，使用现有 SQLite 文件或环境变量引用的 MySQL 密码。导入会固定 SQLite 文件路径。以后修改原文件不会同步到工作区。为 `team` 选择新目录。初始化失败时先检查原因，不要继续操作已有工作区。

```sh
sql-safety-executor maintenance init --dir team --config local/server.toml &&
sql-safety-executor maintenance status --dir team &&
sql-safety-executor maintenance host --dir team --role reader --format codex &&
sql-safety-executor maintenance host --dir team --role maintainer --format codex
```

普通客户端只接入 `reader`。维护客户端能查看别名、表名和指定报表的完整定义，限可信人员使用。将两个角色放进同一客户端会让该客户端同时拥有这两组能力。可选格式还有 `vscode`、`json`。命令只打印片段，不编辑 Host。

维护端有三个 MCP 工具。`inspect_workspace` 返回当前 `revision`，`propose_change` 用它作为 `expected` 并提交 `change`，`publish_approved_change` 只能选择已由本地操作者批准的提案。审批、撤销、试跑、回退都留在本地 CLI。能直接操作同一账户的 shell 或文件系统的 Agent 也能使用 CLI。需要独立审核人时，须另外隔离 OS 身份和工作区写权限。

**先查看，再提案。** 查看现状或新增报表时，调用 `inspect_workspace` 不传参数。编辑时传入已有的 `report_name`。客户端能看到查看为只读、提案会新增草稿、发布会切换选定版本。客户端是否提示确认取决于其自身策略。每次提交都会生成新的提案编号。若调用中断，先查状态和本地记录，避免重复提交。即使客户端允许调用发布工具，仍须先在本地批准对应提案。

### 试一份只读报表

在演示中，先把这段 JSON 另存为 `change.json`。`edit` 需用原名提供完整新定义，参数名与 SQL 绑定一致。每次只提交一个变更。

```json
{
  "operation": "create",
  "report": {
    "name": "orders-above",
    "description": "Count orders with a known total strictly above floor. No matches returns one row with zero.",
    "params": {"floor": {"type": "int", "required": true}},
    "sql": "SELECT COUNT(*) AS orders FROM orders WHERE total_amount > :floor"
  }
}
```

也可以单独提出 `{"operation":"configure","settings":{"result_rows":25,"query_seconds":10}}`。四个可改项为 `result_rows`（1–10,000）、`result_chars`（2–4,000,000）、`query_seconds`（1–120）和 `apps_enabled`（布尔值）。连接、授权、口令和写入 Skill 不在此范围内。

把 `REV` 换成刚才的完整 `revision`，`ID` 换成 `propose` 返回的完整 `id`。对报表提案，把 `{"floor":100}` 另存为 `params.json`。试跑会实际访问该数据库，结果留在本地。设置提案只需审查差异，无报表可试跑。

```sh
sql-safety-executor maintenance propose --dir team --expected REV --input change.json
sql-safety-executor maintenance review --dir team --id ID
sql-safety-executor maintenance test --dir team --id ID --params params.json
```

**核对一行里的值。** 在上面的演示库里，`result.data` 应为 `[{"orders":2}]`。这是 1 行汇总、2 笔符合条件的订单。确认 `result.success=true`、`result.truncated=false`，再看结果是否符合预期。试跑查询失败或只返回部分结果时，命令退出码为 2，已有回执仍会输出。此时先停下核对原因。退出 0 也需检查数值，不能据此自动批准。

### 选择版本，再重连验收

读完差异、核对参数、口径及试跑结果后，再决定是否批准。默认有效期 60 分钟，可用 `--minutes` 指定 1 至 1,440 分钟。未发布前可用 `maintenance revoke --dir team --id ID` 撤销。过期后重新核对并撤销旧批准，或重新提交。`stale_revision` 表示基线已变，先取当前状态，重新提案。

```sh
sql-safety-executor maintenance approve --dir team --id ID --minutes 15
sql-safety-executor maintenance publish --dir team --id ID
sql-safety-executor maintenance status --dir team
```

发布可由本地命令或维护工具完成一次。已有读进程继续使用启动时选择的快照。确认没有在途任务后，让实际客户端重新启动读进程，再核对报表列表与结果。`running_host = "unverified"` 表示仍缺现场验证。

需要撤回时，用 `maintenance rollback --dir team --expected CURRENT_REV` 选择前一份快照。它生成新的修订号。再次重连核对。数据库内容、已经返回的结果和外部客户端设置不会随快照回退。工作区包含报表、审核历史、版本与日志，应限制读写权限，停止变更后整体备份。出现 `workspace_busy` 时先确认其他操作是否已结束。请勿直接修改 `HEAD`、历史或快照。

例如，发布 `orders-above` 后，重连 `reader`，指定 `west` 并传 `{"floor":100}`，应再次得到 `[{"orders":2}]`。若改的是行数上限，用超过上限的已知数据核对返回行数、总行数和截断标志。[客户端与回退实测](../validation/v3.9/V3_9_0B1_ZH.md#maintenance-preview)

## 3. 升级与退回旧版本

保留旧解释器、原配置、报表和客户端启动片段，再用独立环境试装。3.9.0b1 能复验原始 a1 演示。回退到 a1 时，继续使用 a1 原目录和分文件配置。旧版校验新演示会报告 `demo_changed`，也不识别单文件和工作区。切回旧环境后，用旧目录运行 `doctor demo`，再从真实客户端重查。详见[实测记录](../validation/v3.9/V3_9_0B1_ZH.md)。

<a id="from-v22"></a>

### 从 v2.2 升级

1. 一起保留原启动命令、解释器、工作目录和 `.env`。记下已授权的表、读取上限和一份结果已知的报表，保持旧环境可用。
2. 在独立环境安装 b1，按[接入数据库](FIRST_USE_ZH.md#mysql)为相同的表另建 TOML。用 `config check`、`config explain` 检查范围、默认连接和上限。与旧设置核对后再改客户端。请勿把 `.env` 内容粘贴给模型。
3. 在单独的客户端会话中复核已知总额、空月份、截断和一个超过 JavaScript 安全整数范围的编号。新回执中有 `connection_id`。对于 `{"$type":"integer","value":"9007199254740993"}`，按精确十进制文本或任意精度整数读取。先转成浮点数可能改变编号。
4. 需要回退时，先等在途调用结束，恢复原入口及配套环境，再开会话复查同一份报表。重连无法撤销数据库写入。参见[双库演练](../validation/v3.9/V3_9_0B1_ZH.md#from-v22)。
