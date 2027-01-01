---
name: setup-sql-safety-executor
description: Install a supplied SQL Safety Executor MCP wheel or a pinned checkout, check Python's SQLite runtime, prepare a new read-only configuration, and print a reviewable stdio client entry. Use for first installation, demo verification, or diagnosing setup. Do not use for business SQL or for publishing Skills.
---

# Set up SQL Safety Executor

Work locally. Use a fresh environment. Keep the demo, deployment files and client settings outside source checkouts. Preserve the user's running services and existing files. Keep passwords and full environment dumps out of the chat. Record which interpreter and package the client will actually launch.

## Install only if needed

1. Identify the supplied wheel and its expected SHA-256, or the exact approved checkout. Never assume the default branch or the public package index contains this prerelease. Verify the expected digest when supplied. Use the user's offline wheel directory if present.
2. Choose one installation. Replace angle-bracket values with real paths in an argument array. Use an absolute interpreter when environments differ.
   - With a suitable Python 3.12+, run `<python> -m venv <new-env>` and `<env-python> -m pip install <wheel>`. Offline, insert `--no-index --find-links <wheel-directory>` after `install`. For a bundle with a hashed `runtime.txt`, follow its offline hash verification and two-step installation instructions. Run `<env-python> -m pip check`.
   - For a supplied wheel and uv, use `uv tool install --managed-python --python 3.12.14 <wheel>` if no tool of that name is installed. Offline, the managed interpreter must already be available. Insert `--offline --no-index --find-links <wheel-directory>` after `install`. Use the resulting executable. Keep existing installations intact.
   - For a pinned checkout, set `UV_PROJECT_ENVIRONMENT` to a new absolute path only for this process. From the checkout run `uv sync --managed-python --python 3.12.14 --locked --no-dev --no-editable`. Offline, add `--offline` and use this route only with a prepared cache and interpreter.
3. In the next steps, `sql-safety-executor` means the installed executable or `<env-python> -I -m sql_safety_executor`. Use `bin/python` on Linux and macOS, `Scripts/python.exe` on Windows. Check `--version`. For SQLite run `doctor sqlite --json`. If SQLite is below 3.53.1, select a suitable Python build and check it again. Updating the sqlite3 command line alone does not change Python's library. MySQL-only users can skip this probe.

## Verify a demo

Use `init demo --dir <new-dir> --json`. The parent must already exist. For every `init`, stop if the command failed, including when the directory already exists. Only use the configuration path returned by a successful command. Run `config check --config <server.toml> --json`, then `doctor demo --dir <new-dir> --json`. Take the January daily rows and February result from this actual receipt. If any step fails, report the failing step, code and next check. A refused or missing result is never an empty month. Do not replace failed checks with expected values.

Compare the CLI and temporary MCP SQLite versions when the receipt includes them. If the child reports `sqlite_runtime_unsupported`, retry with a managed Python whose own SQLite meets the minimum. Keep the same environment constraints as the client. A working CLI or temporary server still leaves the running Host unverified.

If `local_signalling_restricted` is returned, the temporary server has not started. Keep the demo and explain what local process support is needed. Do not change sandbox settings. If an isolated Codex trial specifically requires this server on startup, offer `--format codex --codex-required` and explain that a failed launch can block that session. Keep everyday entries optional.

## Connect an existing database only when requested

Use a separate new directory. With v3.9.0b1 or newer, if the user prefers manual editing, add `--single-file` to the SQLite or MySQL initializer. Alternatively, offer `config wizard --output <new-file.html>` for an offline form. Validate the actual saved TOML with the installed CLI. Do not start a maintenance server or change a live workspace as part of setup.

Get the intended alias, database and allowed read tables from the user. Never broaden this list for convenience. Use `init sqlite --help` or `init mysql --help` to inspect current flags. Use an existing SQLite file or a MySQL read-only account. For MySQL have the user provide the password through a named environment variable outside chat, with the intended port and trusted CA if required. Pass only the variable name. Do not import a user's Mutation Skill or enable publishing. Run `config check --config <server.toml> --json` offline. When replacing an existing setup, review `config plan --baseline <old-server.toml> --config <new-server.toml> --json` with the user. A valid file leaves connectivity and live settings unverified.

## Hand off to a client

Run `config host --config <server.toml> --format codex`, `--format vscode`, or `--format json` for a client using mcpServers. Show only the relevant entry and variables the client needs. When adding a second service alongside the demo, choose a distinct entry name with `--name` (for example, `reports-sqlite`). This name is separate from the connection alias. To update an existing entry, retain its name and configuration path. The demo defaults to `sql-safety`. The separate `config/examples/sqlite` checkout also uses the database alias `demo` and has no monthly report.

Use a separate entry for an existing database. Its generated profile has Skills turned off. Verify that the client can call `check_connection` and `query` on the intended alias. Stop if diagnostics are incomplete or report cleanup failure. Do not overwrite client configuration or restart a shared service. After a user-approved change and reconnect, check the alias and the requested report in that actual client. A temporary demo check proves only that local route. Explain how to disconnect the new entry and return to the previous setup. Preserve diagnostic files unless instructed otherwise.
