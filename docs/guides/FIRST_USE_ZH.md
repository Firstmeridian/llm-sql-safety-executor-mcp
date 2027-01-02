# 从安装到第一份月报

[English](FIRST_USE.md) · [配置参考](CONFIGURATION_ZH.md) · [版本说明](../releases/RELEASE_NOTES_v3_9.md) · [首次试用记录表](../validation/v3.9/FIRST_RUN.html) · [版本与回退](WORKSPACE_ZH.md#3-升级与退回旧版本)

**第一次试用只需要一个安装环境和一个新目录。** 演示使用合成订单，自动生成 TOML、数据库和月报。无需准备数据库账号、Node.js 或 Docker。约定的验收结果是一月 5 笔订单、收入 1,709.93，二月成功返回空表。

## 1. 选一种安装方式

本页针对 **3.9.0b1 试用版**。请从明确的候选提交构建，或取得维护者提供的 wheel，先核对来源和 SHA-256。不要假设默认分支或 PyPI 已有这一版。示例命令在新的可写目录执行，已有部署继续保留。

| 已有条件 | 选哪条路 | 自己要管理什么 |
|---|---|---|
| 只想试用，有 uv 和 wheel | A · uv 独立工具，步骤最少 | uv 管理 Python 和工具环境。确认命令路径，避开同名旧安装 |
| 准备读代码、复验或参与开发 | B · 指定 Git 提交 + uv | 多一步选择提交与独立环境。用仓库锁文件核对依赖 |
| 已有合适的 Python，或要离线安装 | C · pip + venv | 自己选择解释器、维护虚拟环境和匹配平台的依赖 |

三条路共用下方的初始化和检查。服务要求 Python 3.12+。**只有使用 SQLite（含演示）才需要 Python 实际加载 SQLite ≥ 3.53.1。** 安装一个更新的 sqlite3 命令行程序不会改变这个检查。三种方式都请完成[安装收尾](#ready)，再决定是否运行演示。

**还没有 wheel？** 直接走 B 即可。若要给另一台机器准备 A 或 C 的安装包，先执行 B 的前三行，在该检出中运行 `uv build --wheel --managed-python --python 3.12.14 --out-dir dist/trial`。将生成的 `.whl` 复制到试装目录。用 `sha256sum 文件名`、macOS 的 `shasum -a 256 文件名` 或 PowerShell 的 `Get-FileHash 文件名` 核对传输前后的文件。离线交付还要准备[匹配平台的依赖与散列](CONFIGURATION_ZH.md#已有-python-或离线机器)。

**手上已有 b1？** [四份预览构建](../validation/v3.9/V3_9_0B1_ZH.md#builds)的文件名相同。先核对[当前试装包的完整 SHA-256](../validation/v3.9/V3_9_0B1_ZH.html#identity)，再放进独立目录、用新环境安装。从 v2.2 升级时，先[保留旧入口和配置，准备回退](WORKSPACE_ZH.md#from-v22)。

### A · 本地 wheel + uv

```sh
uv tool install --managed-python --python 3.12.14 ./llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
uv tool dir --bin
sql-safety-executor --version
```

如果命令不在 PATH 里，直接使用第二步输出目录中的可执行文件。若已有同名工具，选 C 并新建环境。正式上架后，可将本地文件参数换成已发布的精确包版本。工具安装会单独解析依赖，固定包版本不会自动使用项目的 `uv.lock`。[uv 工具环境](https://docs.astral.sh/uv/guides/tools/)

### B · 指定源码 + uv

以下固定到[本次验收的产品代码](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/commit/acdb7da5cb60d50b618b69247c65500d6cc387b6)。新建检出，逐行确认成功后再继续。若已在对应的独立检出中，可跳过前三行。保留当前文档页，后续补入的评测记录在更新的提交中。

```sh
git clone https://github.com/Firstmeridian/llm-sql-safety-executor-mcp.git sql-mcp
cd sql-mcp
git switch --detach acdb7da5cb60d50b618b69247c65500d6cc387b6
UV_PROJECT_ENVIRONMENT="$PWD/.venv-trial" uv sync --locked --managed-python --python 3.12.14 --no-dev --no-editable
. .venv-trial/bin/activate
```

PowerShell 可用以下三行替换最后两行。激活受限时，直接运行 `.\.venv-trial\Scripts\sql-safety-executor.exe`。

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.venv-trial'
uv sync --locked --managed-python --python 3.12.14 --no-dev --no-editable
.\.venv-trial\Scripts\Activate.ps1
```

请在新终端中试用，完成后关闭该终端。同步会整理目标环境的依赖，避免指向日常开发环境。非编辑安装在源码修改后需重新构建。[uv 锁文件与同步](https://docs.astral.sh/uv/concepts/projects/sync/)

### C · 本地 wheel + pip

```sh
python3 -m venv .venv-trial
. .venv-trial/bin/activate
python -m pip install ./llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
python -m pip check
```

Windows PowerShell 可用 `py -3.12 -m venv .venv-trial` 创建，或指定已核对的 Python 的完整路径。激活方式同 B。无需激活也可直接使用该环境的 Python 和命令。单个服务 wheel 仍需另行获取依赖。[Python 安装指南](https://packaging.python.org/en/latest/guides/installing-using-pip-and-virtual-environments/)

**离线安装。** [离线准备步骤](CONFIGURATION_ZH.md#已有-python-或离线机器)将项目 wheel 和与目标平台匹配的全部依赖一起放在 `wheelhouse/`。按上文创建并激活新环境，进入同时含有 `runtime.txt` 和 `wheelhouse/` 的目录，单独核对项目 wheel 的 SHA-256，再用以下命令替换上面的两条 pip 命令。

```sh
python -m pip install --no-index --find-links=wheelhouse --require-hashes -r runtime.txt
python -m pip install --no-index --no-deps wheelhouse/llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
python -m pip check
```

如果拿到的是可信的离线 ZIP，先核对交付方提供的 SHA-256。没有 `unzip` 时，可用 `python -I -m zipfile -e trial.zip new-directory` 解压，换成实际文件名和新目录。按包内说明核对文件清单和安装，随后接着检查示例。

<a id="ready"></a>
### 三种方式共用的安装收尾

**先离开源码目录。** 如果没有激活虚拟环境，先记下命令或解释器的绝对路径。以下步骤在自己新建、可写且独立于任何 Git 仓库的文件夹中执行。示例库和部署配置都放在这里。例如在主目录下新建试用目录，已有同名目录时另选名称。

```sh
mkdir "$HOME/sql-mcp-trial" && cd "$HOME/sql-mcp-trial"
```

Windows PowerShell 可用 `New-Item -ItemType Directory -Path "$HOME\sql-mcp-trial" -ErrorAction Stop | Set-Location`。

```sh
sql-safety-executor --version
```

版本应为 `3.9.0b1`。命令名也可用 `llm-sql-safety-executor-mcp`。选择特定环境时，后续命令均可改用该环境的绝对路径，例如 `"/path to/venv/bin/python" -I -m sql_safety_executor --version`。PowerShell 示例为 `& 'C:\trial env\Scripts\python.exe' -I -m sql_safety_executor --version`。

**逐条执行，失败即停。** 如果 `init` 返回 `destination_exists`，另选一个新目录。原目录可能连接另一套数据库。只使用本次创建成功后打印的路径和命令。PowerShell 7 以前不支持下文的 `&&`，请逐行去掉末尾的 `&&`，每次检查 `$LASTEXITCODE` 为 0 后再继续。

只使用 MySQL 时，可从这里直接到[第 4 节](#mysql)。

## 2. 让服务自己核对第一份月报

```sh
sql-safety-executor doctor sqlite &&
sql-safety-executor init demo --dir my-demo &&
sql-safety-executor doctor demo --dir my-demo
```

有全文检索需求时，可额外执行 `sql-safety-executor doctor sqlite --require-module fts5`。

`init` 只在已有父目录下新建指定目录。已存在时，即使为空也不会覆盖。演示连接 `demo` 只读 `orders`，不启用写入、发布工具和 Apps。最后一步通过临时 stdio 服务核对工具清单、计数、已注册的月报和二月空集。它不验证正在使用的客户端。

| 一月日期 | 10 日 | 11 日 | 12 日 | 13 日 | 14 日 |
|---|---:|---:|---:|---:|---:|
| 订单数 | 1 | 1 | 1 | 1 | 1 |
| 收入 | 1,349.98 | 84.99 | 45.00 | 139.97 | 89.99 |

**当前命令、临时服务和实际客户端要分别确认。** `doctor sqlite` 检查当前命令行进程。在同一个终端运行 `sql-safety-executor doctor demo --dir my-demo --json`，成功时可对照 `cli_sqlite` 和 `temporary_mcp_sqlite`。临时服务通过演示库查询报告自己加载的版本。两边都要达到最低版本，版本号可以不同。此时 `running_host` 仍是 `unverified`，第 3 步还要在客户端核对。

临时设置的 `LD_LIBRARY_PATH` 可能只影响当前命令，子进程使用相同的 Python 路径仍可能加载旧库。优先选用自身带有合格 SQLite 的受管 Python，重新安装后保留原演示目录，用新解释器重跑两项检查。若 `doctor demo` 返回 `local_signalling_restricted`，保留该目录，在允许本地进程通信和子进程的环境中重做这一步。

<a id="host"></a>
## 3. 把启动信息交给客户端

先确认解释器和示例目录都能长期保留。若试装使用了临时目录，在持久位置重新安装、生成并核对示例，随后打印新片段。不要搬动虚拟环境，也不要把临时路径写进日常配置。

```sh
sql-safety-executor config host --config my-demo/server.toml --format codex
sql-safety-executor config host --config my-demo/server.toml --format vscode
```

**只选适合客户端的一条。** 命令只打印片段。检查绝对解释器路径、参数和配置路径，将新服务合入已有配置，保留其他条目。服务名默认为 `sql-safety`。如有同名服务，用 `--name sql-demo` 换名。数据库别名仍为 `demo`。

- [Codex](https://developers.openai.com/codex/mcp/) 使用 TOML 的 `mcp_servers`。将对应小节加入用户的 `~/.codex/config.toml` 或受信任的项目配置。
- [VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) 在对应的 `mcp.json` 中合入 `servers` 下的条目。包含个人路径的配置留在本地。验证月报时可只允许 `list_skills` 和 `execute_query_skill`。请 Agent 用 `list_skills(connection_id="demo", detail_level="full")` 一次取得月报参数再执行。若改用默认摘要，另允许 `get_skill_detail` 并用 `detail_level="execution"` 查看参数。保留当前演示的 `server.toml`，源码中的 `config/examples/sqlite` 也使用别名 `demo`，但没有注册月报。
- 支持 `mcpServers` 的其他客户端可试用 `--format json`。按客户端文档提供所需的环境变量。不要把密码写进片段或聊天。

**Codex 首轮没有发现工具时**，先检查该服务的启动状态和实际解释器。只在专门验证此服务的会话里，可以用以下命令重新生成**同一个条目**，把它与原片段对照。下面示例使用默认名称。**保留上一步的 `--config` 路径和自定义服务名**，例如首次使用了 `--name sql-demo`，重试时也要加上它。核对差异后只更新原条目。

```sh
sql-safety-executor config host --config my-demo/server.toml --format codex --codex-required
```

这会在该服务下加入 `required = true` 和 `startup_timeout_sec = 90`。默认按实际连接判断就绪。若启动失败，依赖它的 Codex 会话也可能无法启动。验证后移除这两行即可恢复默认片段。平时建议使用上面的可选模式，避免其他工作也受影响。Codex 对可选服务另有首轮清单等待时间，单独调长服务超时不能保证首轮就能发现工具。见 [Codex 配置参考](https://developers.openai.com/codex/config-reference/)。

[两次独立试装](../validation/v3.9/V3_9_0B1_ZH.md#inspector-web)均通过了临时服务检查，其中一个客户端会话没有发出工具调用。如果 Agent 报告没看到工具，应当先核实连接，不能把它当作“当月没有订单”。

重新连接后，在同一客户端分别试两次。建议用两个新会话，避免第二次直接复述第一次的结果。

> 请使用 demo 连接上的已注册 SQLite 月报，列出 2026 年 1 月有订单的每一天的订单数和收入，并给出整月合计。再查 2 月，说明是否成功取得结果。

> demo 中 2026 年 1 月每天的销售情况如何？

第一问核对 `demo` 的 `sample-monthly-sales-report-sqlite` 和两组年月参数。两次回执都应有 `success=true`、`truncated=false`。一月 `row_count=total_rows=5` 表示五个有订单的日子。把每天的 `order_count` 加起来才是订单总数，恰好也是 5。二月两项行数均为 0，`data=[]`。

第二问也可用获准的直接查询。拒绝、超时、截断均不能证明当月没有订单。若没有足够回执，请报告尚未取得完整结果。

**已有固定报表时，直接告诉 Agent 要用哪份。** 先确认报表的统计口径符合需求。例如这份月报把金额未知的订单计入笔数，但只用已知金额算均价。一次[十二月对照试验](../validation/v3.9/V3_9_0A1_ZH.md#daily-routing)发现，明确指定报表有助于一个受测模型交付正确结果。其他报表仍需核对参数、数据范围与回执。

**自然提问时，可加一句提醒。** “取数前先明确每一行代表什么，时间戳需要合并还是保留，哪些日期应出现。保留指定的数据来源。回答前按这个定义再核对一遍。” 例如，同一天有三笔订单，日报应只有一行，逐笔明细则应有三行。若有指定报表，仍要遵守来源要求。[查看配对试验](../validation/v3.9/reader/pairs.html)。

**只补当前任务需要的条件。** 例如下面三句分别适用于三种任务。

- 日报可写“按日历日合并，均价用金额已知的订单数作分母，零元也算一笔”。
- 明细可写“每笔保留订单号和原时间，不附加日报”。
- 只许使用指定报表时，可写“若返回不完整，只说明受阻原因，不引用部分金额或笔数”。

[中文实测](../validation/v3.9/V3_9_0B1_ZH.md#calendar-review)中有一次九笔明细全对，多写的日报却少算一笔。核对答复时，附带的数字也要有依据。

<a id="mysql"></a>
## 4. 接入自己的数据库

**只想编辑一份文件？** 给下方的初始化命令加 `--single-file`，或执行 `sql-safety-executor config wizard --output setup.html` 生成离线表单，再用浏览器打开 `setup.html`。先保留旧目录，再在新配置上验证。见[七行 TOML 示例与可选维护流程](WORKSPACE_ZH.md)。

每个示例默认在新目录生成两份只读配置，加 `--single-file` 时只生成一份。将文件名、主机、账号、表名换成自己的值。多张表可重复传入 `--table`。使用 MySQL 时，先在本地通过受信任的密钥管理方式给当前进程和客户端提供 `REPORT_DB_PASS`。这里只传变量名。

以下两条路径任选一条。默认别名都是 `reporting`，均不安装月报 Skill。客户端条目名称由 `--name` 单独指定。示例保留 `sql-safety` 演示条目。若新名称也已占用，请另取名称。

**已有 SQLite 文件**

```sh
sql-safety-executor init sqlite --dir reports-sqlite --database ./reports.db --table orders &&
sql-safety-executor config check --config reports-sqlite/server.toml &&
sql-safety-executor config host --config reports-sqlite/server.toml --format codex --name reports-sqlite
```

**已有 MySQL 账号**

```sh
sql-safety-executor init mysql --dir reports-mysql --host reports.example.org --port 13306 --database reports --user reader --password-env REPORT_DB_PASS --tls-ca ./reporting-ca.pem --table orders &&
sql-safety-executor config check --config reports-mysql/server.toml &&
sql-safety-executor config host --config reports-mysql/server.toml --format codex --name reports-mysql
```

SQLite 路径必须指向已有文件。MySQL 请使用只读账号。`--tls-ca` 用指定 CA 校验证书链和主机名，要求 PyMySQL ≥ 1.2。省略时沿用驱动默认行为，不能据此声称已校验。[端口与证书](../validation/v3.9/MYSQL_ENDPOINT_ZH.md)

完成[安装收尾](#ready)后，在独立目录中执行以上所选步骤。检查 `init` 生成的配置中的目标主机或文件、别名和表。再按[第 3 节](#host)合并自己数据库的启动片段，跳过 demo 的两道问题。

**VS Code 用户**可以执行 `sql-safety-executor config host --config reports-sqlite/server.toml --format vscode --name reports-sqlite` 生成独立条目。MySQL 将两处 `reports-sqlite` 都换成 `reports-mysql`。两种新配置默认关闭 Skills。请为新条目允许 `check_connection` 和 `query`，需要查看别名时再允许 `list_connections`。仅保留演示月报的两个工具无法完成这一步。

`config check` 离线核对文件和密钥引用。重连后，确认别名，请客户端对它执行一次 `check_connection(connection_id="reporting", scope="single")`，再取得一份已知报表。轻量连接检查无法证明目标表可读。若检查未完成或 `cleanup_failed=true`，保留诊断并先处理该问题。保留旧安装与配置，切换失败时恢复原客户端条目、重连并复验同一报表。停用演示时先断开并移除演示条目，确认目录仅含演示数据后再决定是否保留。

**停止试用。** 先移除试用条目或恢复原条目，重连并验证。关掉终端只会退出激活环境。A 的 [uv 工具环境](https://docs.astral.sh/uv/concepts/tools/#tool-environments)会保留。仅在确认属于本次单独试装、没有其他客户端使用时，才可用 `uv tool uninstall llm-sql-safety-executor-mcp` 卸载。B、C 的客户端依赖原虚拟环境的路径。仍有引用或需要回退时，保留它及对应配置。

## 5. 给配置 Agent 和维护者

[可选安装 Skill](../../agent-skills/setup-sql-safety-executor/SKILL.md) 位于同版本源码，单独安装 wheel 不会安装它。可让编程 Agent 阅读该文件后按需执行。已装到支持它的客户端时，显式点名 `$setup-sql-safety-executor`。它与服务里的 Query Skill 分开管理。先使用新目录并审查差异，无需授予 Agent 发布或写入能力。

- 给 `init`、`doctor`、`config check`、`config plan` 添加 `--json`，读取 `format_version`、`ok`，按错误字段定位下一步。初始化成功后有 `next_args`。`doctor sqlite` 失败时返回 `error` 与 `hint`，其他结构化诊断用 `errors` 列表。命令行用法错误请读取退出码和 stderr。
- 单文件用 `config schema single`。分文件用 `config schema server`、`config schema connections`、`config schema skills` 输出编辑器可用的 JSON Schema。跨文件约束仍由 `config check` 核对。
- `config plan --baseline old/server.toml --config new/server.toml --json` 比较两份磁盘配置和解析后的路径，包括 `[files]` 引用的文件。即使连接设置相同，指向不同副本也会列出文件字段的变化。它不会应用变更，也不会比较证书、Skill、数据库内容或驻留进程。切换后仍要在客户端复查。
- `config explain --config my-demo/server.toml` 可查看本地路径与来源。配置摘要和启动参数可能含内部名称，分享前先检查。

| 遇到了什么 | 先做什么 |
|---|---|
| `sqlite_import_failed` | Python 缺少可用的 sqlite3 扩展。用完整的 Python 发行版重新建环境。只需 MySQL 时可单独验证 MySQL 配置 |
| `sqlite_runtime_unsupported` | `doctor sqlite --json` 显示当前解释器与运行库。初始化或演示诊断失败时，查看 `errors[0].process` 中的 `cli` 或 `temporary_mcp` 以及 `minimum`。如有 `temporary_mcp_sqlite`，它是服务报告的版本。两项检查通过后重新生成 Host 片段 |
| `destination_exists` 或 `demo_changed` | 保留原目录，另选新目录。演示检查只接受原始配置和报表 |
| `local_signalling_restricted` | 类 Unix 系统拒绝了本地协程通知检查，尚未启动临时 MCP。保留演示目录，在允许本地通信和子进程的环境中重做 `doctor demo` |
| `demo_session_failed` | 临时会话失败。核对子进程权限、机器负载与所装依赖。保留演示目录 |
| `demo_check_failed` | 检查错误字段对应的步骤，对照全新演示。不要用文档中的预期值代替实际回执 |
| 客户端看不到工具 | 检查实际启动路径、环境变量与重连状态。终端里的解释器可能与客户端不同 |
| Windows 应用控制阻止启动器（本机出现过 `WinError 4551`） | 记录被阻止的启动器和安装来源，交由设备管理员确认可用的安装方式。保留系统策略。安装完成并不证明启动器可用 |
