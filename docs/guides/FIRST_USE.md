# From installation to your first report

[中文](FIRST_USE_ZH.md) · [Configuration reference (Chinese)](CONFIGURATION_ZH.md) · [Release notes](../releases/RELEASE_NOTES_v3_9.md) · [First-use log](../validation/v3.9/FIRST_RUN.html) · [Upgrade and rollback](WORKSPACE.md#3-upgrade-and-fall-back)

**Start with a fresh environment and a new folder.** The demo creates its own configuration, synthetic orders and monthly report. No database account, Node.js or Docker is needed. Look for five orders and 1,709.93 in January, followed by a successful empty result for February.

## 1. Pick one installation

This guide covers the **3.9.0b1 preview**. Build a specific candidate commit or obtain the wheel from the maintainer. Check its source and SHA-256. Do not assume that PyPI or the default branch carries the preview. Run in a writable location and keep your current installation intact.

| What you have | Choose | What you manage |
|---|---|---|
| uv and the wheel | A · uv tool, fewest steps | uv manages Python and the tool environment. Check the executable path and avoid an existing installation of the same name |
| A checkout for review or development | B · a specific Git commit + uv | Pick the commit and a separate environment. Use the repository lockfile |
| A suitable Python, or an offline workstation | C · pip + venv | Select the interpreter and manage a virtual environment and platform-specific dependencies |

All three use the same setup below. The server requires Python 3.12+. **SQLite connections, including the demo, require SQLite ≥ 3.53.1 as loaded by Python.** Updating the sqlite3 command line alone does not change this check. Finish [the common checks](#ready) for every installation, including MySQL-only setups.

**No wheel yet?** Use B directly. To prepare a wheel for A or C on another machine, run the first three commands in B and then `uv build --wheel --managed-python --python 3.12.14 --out-dir dist/trial` in that checkout. Copy the resulting `.whl` to the installation folder. Compare its SHA-256 before and after transfer using `sha256sum`, `shasum -a 256` on macOS or `Get-FileHash` in PowerShell. For an offline installation, also prepare [platform-specific dependencies and hashes (Chinese)](CONFIGURATION_ZH.md#已有-python-或离线机器).

**Already trying b1?** The [four preview builds](../validation/v3.9/V3_9_0B1_ZH.md#builds) share one filename. Compare the full SHA-256 with the [current trial digest](../validation/v3.9/V3_9_0B1_ZH.html#identity) before installing. Use a separate folder and environment for each build. Coming from v2.2? [Keep the old client entry and configuration for rollback](WORKSPACE.md#from-v22).

### A · Local wheel with uv

```sh
uv tool install --managed-python --python 3.12.14 ./llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
uv tool dir --bin
sql-safety-executor --version
```

If the command is missing from PATH, use the executable in the directory printed by the second command. If a tool of the same name is already installed, choose C. Once a version is released on PyPI, you can replace the wheel path with the exact published package and version. Tool installation resolves dependencies independently of the repository's `uv.lock`. [uv tool environments](https://docs.astral.sh/uv/guides/tools/)

### B · Pinned checkout with uv

The commands pin the [tested server revision](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/commit/acdb7da5cb60d50b618b69247c65500d6cc387b6). Use a fresh checkout and stop if a command fails. Skip the first three lines if you already have a separate checkout at that revision. Keep this guide open. The evaluation records were added in a later commit.

```sh
git clone https://github.com/Firstmeridian/llm-sql-safety-executor-mcp.git sql-mcp
cd sql-mcp
git switch --detach acdb7da5cb60d50b618b69247c65500d6cc387b6
UV_PROJECT_ENVIRONMENT="$PWD/.venv-trial" uv sync --locked --managed-python --python 3.12.14 --no-dev --no-editable
. .venv-trial/bin/activate
```

In PowerShell replace the last two lines with these three. If activation is restricted, run `.\.venv-trial\Scripts\sql-safety-executor.exe` directly.

```powershell
$env:UV_PROJECT_ENVIRONMENT = Join-Path $PWD '.venv-trial'
uv sync --locked --managed-python --python 3.12.14 --no-dev --no-editable
.\.venv-trial\Scripts\Activate.ps1
```

Use a fresh terminal and close it after the trial. Sync reconciles the target environment, so keep it separate from development. Rebuild after source changes to update the non-editable installation. [uv project sync](https://docs.astral.sh/uv/concepts/projects/sync/)

### C · Local wheel with pip

```sh
python3 -m venv .venv-trial
. .venv-trial/bin/activate
python -m pip install ./llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
python -m pip check
```

On Windows use `py -3.12 -m venv .venv-trial` or the full path of a verified Python and activate as in B. You can use the environment's executables directly without activating it. The single project wheel needs a source of dependencies. [Python packaging guide](https://packaging.python.org/en/latest/guides/installing-using-pip-and-virtual-environments/)

**Offline installation.** The [bundle instructions](CONFIGURATION_ZH.md#已有-python-或离线机器) put both the project wheel and all dependencies for the target platform in `wheelhouse/`. Activate a fresh environment as above. Instead of the two pip commands, go to the directory containing `runtime.txt` and `wheelhouse/`, verify the project wheel's SHA-256 separately and run the following.

```sh
python -m pip install --no-index --find-links=wheelhouse --require-hashes -r runtime.txt
python -m pip install --no-index --no-deps wheelhouse/llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
python -m pip check
```

If you received a trusted offline ZIP, first check its SHA-256 against the sender's record. If `unzip` is unavailable, run `python -I -m zipfile -e trial.zip new-directory` with your archive name and a new destination. Follow the enclosed instructions to verify the contents and install, then check the demo.

<a id="ready"></a>
### Finish any of the three installations

**Leave the checkout first.** If you skipped activation, keep the absolute path to the launcher. Use a new writable directory outside any Git checkout for the demo and deployment files. For example, pick a fresh name in your home directory.

```sh
mkdir "$HOME/sql-mcp-trial" && cd "$HOME/sql-mcp-trial"
```

In Windows PowerShell use `New-Item -ItemType Directory -Path "$HOME\sql-mcp-trial" -ErrorAction Stop | Set-Location`.

```sh
sql-safety-executor --version
```

Expect `3.9.0b1`. The alternative command name is `llm-sql-safety-executor-mcp`. When several environments exist, use the absolute interpreter for every step, e.g. `"/path to/venv/bin/python" -I -m sql_safety_executor --version`. In PowerShell use `& 'C:\trial env\Scripts\python.exe' -I -m sql_safety_executor --version`.

**Run one command at a time. Stop on failure.** On `destination_exists`, choose a fresh name. The old directory may connect to a different database. Follow only the paths and commands printed by a successful initialization. Before PowerShell 7, omit the trailing `&&` below and check that `$LASTEXITCODE` is 0 before each next step.

For MySQL only, go straight to [section 4](#mysql).

## 2. Verify the monthly report locally

```sh
sql-safety-executor doctor sqlite &&
sql-safety-executor init demo --dir my-demo &&
sql-safety-executor doctor demo --dir my-demo
```

If you need full-text search, also run `sql-safety-executor doctor sqlite --require-module fts5`.

Choose a new directory under an existing parent. Initialization refuses to overwrite even an empty directory. The `demo` connection reads only `orders` and leaves mutations, publication and Apps off. The final command checks the tool list, count, registered report and empty February through a temporary stdio server. Your own client still needs a separate check.

| January | 10 | 11 | 12 | 13 | 14 |
|---|---:|---:|---:|---:|---:|
| Orders | 1 | 1 | 1 | 1 | 1 |
| Revenue | 1,349.98 | 84.99 | 45.00 | 139.97 | 89.99 |

**Check the CLI, the temporary server and your own client separately.** `doctor sqlite` inspects the current CLI process. Run `sql-safety-executor doctor demo --dir my-demo --json` in the same terminal. On success, compare `cli_sqlite` with `temporary_mcp_sqlite`. The server reports its own runtime through a query on the demo database. Both must meet the minimum but may differ. The result still says `running_host: unverified`. Check your client in step 3.

A temporary `LD_LIBRARY_PATH` setting can affect only the CLI. A child using the same Python path may still load an older library. Prefer a managed Python distribution that includes a suitable SQLite runtime. Keep the demo directory, install the tool with that Python and repeat both checks. If `doctor demo` returns `local_signalling_restricted`, keep the directory and retry where local process communication and child processes are available.

<a id="host"></a>
## 3. Connect a client

Both the interpreter and the demo directory must remain available. For a trial in a temporary directory, install again in a permanent location, create and verify a fresh demo there, then print a new snippet. Avoid moving virtual environments or saving temporary paths in your everyday client.

```sh
sql-safety-executor config host --config my-demo/server.toml --format codex
sql-safety-executor config host --config my-demo/server.toml --format vscode
```

Pick the line for your client. Each prints a snippet. Review the absolute executable, arguments and configuration path. Merge only the new entry, preserving other services. The default client entry is `sql-safety`. Choose `--name sql-demo` to avoid an existing name. This keeps the database alias `demo`.

- [Codex](https://developers.openai.com/codex/mcp/) uses TOML under `mcp_servers`. Add the generated section to `~/.codex/config.toml` or a trusted project's configuration.
- [VS Code](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) uses `servers` in `mcp.json`. Keep machine-specific paths local. For the monthly report you can allow just `list_skills` and `execute_query_skill`. Ask the agent to use `list_skills(connection_id="demo", detail_level="full")` to see parameters before execution. With the default summary, also allow `get_skill_detail` and request `detail_level="execution"` for parameters. Keep this demo’s `server.toml`. The separate `config/examples/sqlite` checkout example uses the same database alias `demo` and has no registered report.
- Try `--format json` for a client using `mcpServers`. Supply required environment variables according to its documentation. Keep passwords out of snippets and chat.

**If Codex cannot see tools on the first turn**, check server startup and the executable. For a dedicated trial, print this alternative and compare it with the original entry. The example uses the default name. **Keep your original `--config` path and server name**. If you used `--name sql-demo`, append it here as well. Review the difference and update only that entry.

```sh
sql-safety-executor config host --config my-demo/server.toml --format codex --codex-required
```

This adds `required = true` and `startup_timeout_sec = 90` to that server. Codex normally waits for a live connection when a server is required. Startup failure can prevent the session from opening. Remove both lines after the trial to restore the optional setup for everyday work. Codex also has a separate initial catalog wait for optional servers. Increasing the server timeout alone does not guarantee first-turn discovery. See the [Codex configuration reference](https://developers.openai.com/codex/config-reference/).

In [two setup trials](../validation/v3.9/V3_9_0B1_ZH.md#inspector-web), both temporary checks succeeded. One client session made no tool calls. If the agent cannot see the tools, check the connection first. A missing call says nothing about how many orders the month had.

Reconnect and try the two questions in separate new conversations in the same client. This lets you check that the second answer used a fresh result.

> On demo, use the registered SQLite monthly report for January 2026. Give me order counts and revenue for each day with orders, plus the monthly totals. Check February too and say whether the request succeeded.

> How did daily sales look on demo in January 2026?

For the first question, check `demo`, `sample-monthly-sales-report-sqlite` and both sets of year and month parameters. Expect `success=true` and `truncated=false` on both calls. January has `row_count=total_rows=5`, one row per active day. Sum the daily `order_count` values to get the order total, which also happens to be five. February has both row counts at zero and `data=[]`.

An authorized direct query also works for the second. A refusal, timeout or truncated result cannot establish an empty month. Report incomplete evidence as such.

**Name the registered report when its definitions match the task.** For example, this report counts orders with missing amounts but averages only known amounts. In a [paired December experiment](../validation/v3.9/V3_9_0A1_ZH.md#daily-routing), naming the report helped one model deliver the required result. Check parameters, coverage and receipts for each new task.

**When asking in your own words, try an optional reminder.** “Before reading, identify what one output row represents. Check whether timestamps need to be grouped or preserved and which dates belong. Keep any required source. Before answering, compare the result with that row definition.” Three orders on one day should produce one daily row and three entries in an itemized list. [Compare the paired trials](../validation/v3.9/reader/pairs.html).

**Pick the one instruction your task needs.** For example,

- For daily totals, “Group by calendar day. Average over orders with known amounts, including zero.”
- For individual orders, “Keep the order ID and original time for each order. Omit daily totals.”
- For a required report, “If it is incomplete, explain why you stopped. Quote no partial amounts or counts.”

In one [Chinese-language trial](../validation/v3.9/V3_9_0B1_ZH.md#calendar-review), all nine order details were correct. An extra daily summary missed one order. Check any additional claims against the data too.

<a id="mysql"></a>
## 4. Connect your own database

**Prefer one editable file?** Add `--single-file` to the initialization commands below or generate an offline form with `sql-safety-executor config wizard --output setup.html`. Keep the prior directory until you have verified the new entry. See the [seven-line example and optional workspace](WORKSPACE.md).

Each example creates two read-only configuration files in a new directory by default. Add `--single-file` for one file. Substitute real identifiers and paths. Repeat `--table` as needed. For MySQL, make `REPORT_DB_PASS` available securely to your local process and to the Host before starting. Supply only the variable name here.

Pick one path. Both default to alias `reporting` with no monthly Skill. The `--name` flag names the client entry independently of the alias. These examples preserve the `sql-safety` demo. Choose another name if the suggested one is taken.

**Existing SQLite file**

```sh
sql-safety-executor init sqlite --dir reports-sqlite --database ./reports.db --table orders &&
sql-safety-executor config check --config reports-sqlite/server.toml &&
sql-safety-executor config host --config reports-sqlite/server.toml --format codex --name reports-sqlite
```

**Existing MySQL account**

```sh
sql-safety-executor init mysql --dir reports-mysql --host reports.example.org --port 13306 --database reports --user reader --password-env REPORT_DB_PASS --tls-ca ./reporting-ca.pem --table orders &&
sql-safety-executor config check --config reports-mysql/server.toml &&
sql-safety-executor config host --config reports-mysql/server.toml --format codex --name reports-mysql
```

The SQLite file must already exist. Use a read-only MySQL account. With PyMySQL ≥ 1.2, `--tls-ca` checks the server chain and hostname using a trusted CA. Omitting it retains driver defaults and makes no such assurance. [Endpoint checks (Chinese)](../validation/v3.9/MYSQL_ENDPOINT_ZH.md)

Use the separate working directory from [the installation checks](#ready). Review the host, alias and table list in the configuration created by `init`. Follow [section 3](#host) to merge your database entry and skip the demo questions.

**For VS Code**, generate a separate entry with `sql-safety-executor config host --config reports-sqlite/server.toml --format vscode --name reports-sqlite`. For MySQL, replace both occurrences of `reports-sqlite` with `reports-mysql`. The new profiles have Skills disabled. Allow `check_connection` and `query` in this entry, plus `list_connections` if you need to discover the alias. The two demo tools alone cannot run this check.

`config check` resolves files and password references offline. After reconnecting, confirm the alias. Ask the client to run `check_connection(connection_id="reporting", scope="single")` once, then verify a known report. A light connectivity check cannot prove table access. If the check is incomplete or `cleanup_failed=true`, keep the diagnostics and resolve that first. Keep the previous installation and configuration. To roll back, restore the old client entry, reconnect and check the same report. To retire the demo, disconnect and remove its entry before deciding whether to keep its files.

**Finish a trial.** Remove the trial entry or restore the previous one, reconnect and verify. Closing a terminal leaves the environments on disk. A keeps a [persistent uv tool](https://docs.astral.sh/uv/concepts/tools/#tool-environments). Only run `uv tool uninstall llm-sql-safety-executor-mcp` for a dedicated trial installation no other client uses. For B and C, keep the original environment path and its configuration for any client that still refers to them or may need a rollback.

## 5. For maintainers and setup agents

The [optional setup Skill](../../agent-skills/setup-sql-safety-executor/SKILL.md) lives in the matching checkout and ships separately from the wheel. Ask a local coding agent to read that file, or invoke `$setup-sql-safety-executor` explicitly if installed in a compatible client. It is separate from server-side Query Skills. Work in a new directory and review changes without granting publication or mutation capabilities.

- Use `--json` with `init`, `doctor`, `config check` or `config plan`. Read `format_version`, `ok` and any error fields. Successful initialization includes `next_args`. A failed `doctor sqlite` returns `error` and `hint`. Other structured diagnostics use an `errors` list. For command syntax errors check the exit code and stderr.
- Use `config schema single` for one file. For split files, `config schema server`, `config schema connections` and `config schema skills` print editor schemas. Use `config check` for cross-file constraints.
- `config plan --baseline old/server.toml --config new/server.toml --json` compares loaded settings and resolved paths, including the files referenced by `[files]`. When two deployments point to different copies of the same settings, the file fields change even if the connection settings match. The command applies nothing and excludes certificate, Skill and database contents and the running process. Verify the client after switching.
- `config explain --config my-demo/server.toml` includes local paths and origins. Review internal names and launch arguments before sharing.

| Symptom | First check |
|---|---|
| `sqlite_import_failed` | Use a Python build with a working sqlite3 module for the demo. MySQL-only users can check their own configuration separately |
| `sqlite_runtime_unsupported` | `doctor sqlite --json` identifies the current interpreter and runtime. For setup or demo failures, check `errors[0].process` (`cli` or `temporary_mcp`) and `minimum`. When available, `temporary_mcp_sqlite` gives the server's version. Regenerate the Host entry once both checks pass |
| `destination_exists` or `demo_changed` | Keep the current folder. Use a fresh directory for the original demo configuration and report |
| `local_signalling_restricted` | The Unix event loop signalling check was denied before starting MCP. Keep the demo and repeat `doctor demo` where local IPC and subprocesses are permitted |
| `demo_session_failed` | The temporary session failed. Check subprocess permissions, load and dependencies. Keep the demo |
| `demo_check_failed` | Check the named step against a fresh example. Never substitute documented expectations for a missing result |
| Tools missing in your client | Check the actual command, inherited variables and reconnection. The shell may use a different interpreter |
| Windows application control blocks a launcher (`WinError 4551` observed locally) | Record the affected launcher and package source. Confirm permitted deployment methods with the device administrator. Keep system policy in place. A successful install alone cannot prove the launcher works |
