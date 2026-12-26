# Configuration examples

English | [中文](README_ZH.md)

These public v3.8 templates use the server's strict TOML loader and contain no deployment secrets. Run the examples from the repository root with the Python from [Quick Start](../../README.md#sqlite-quickstart). The service environment needs only runtime dependencies.

The Bash examples use `.venv-mcp/bin/python`. Substitute your own environment's Python if needed. For a single command in PowerShell, use `.\.venv-mcp\Scripts\python.exe`. The wheel contains the service and Viewer. To run outside the checkout, provide your own files and pass the absolute path to `server.toml` with `--config`.

SQLite templates require the server interpreter to load SQLite 3.53.1 or later when using a SQLite alias. The MySQL template can run independently of the host's SQLite version. [Runtime check and migration](../../docs/guides/CONFIGURATION_ZH.md#sqlite-runtime-minimum)

## Choose a template

| Directory | Connections / default | Skills | Mutation authorization |
|---|---|---|---|
| [reference](reference/server.toml) | SQLite `demo`, with an optional MySQL section | Disabled by default | None |
| [sqlite](sqlite/server.toml) | SQLite `demo`; default `demo` | Disabled | None |
| [mysql](mysql/server.toml) | MySQL `reporting`; default `reporting` | No Skills file referenced, so disabled | None |
| [multi](multi/server.toml) | SQLite `demo` and MySQL `reporting`; default `demo` | Query Skills enabled | Global writes disabled |
| [mutation](mutation/server.toml) | Separate SQLite `demo_write`; default `demo_write` | Enabled | Only `sample-update-order-status` on `demo_write`; MRTR disabled |

The SQLite demo allows reads from `orders`, `users`, and `products`. The configured MySQL examples and the mutation template limit reads to `orders`. No template enables UNION. Configured table names express permission, and table availability depends on the target database. Query Skill availability also depends on backend, declared scope/profile and schema readiness.

## Read and copy the reference templates

Keep the original names when copying the three files together. The main file already references its siblings. [server.toml](reference/server.toml) · [connections.toml](reference/connections.toml) · [skills.toml](reference/skills.toml)

The bundled SQLite database contains two of the three allowed names. `list_tables` returns `orders` and `products`. Granting access to `users` does not create that table. The main file references the Skills template, whose defaults keep Skills disabled. Apps, writes, telemetry and idle pool reclamation also start disabled. The MySQL block is commented out, so checking or running the demo requires no credentials.

Comments cover optional fields, literal defaults, inherited values and alternatives. Uncomment the keys you need and their table headers where necessary. Merge keys into any table already present in your file. Where a comment says to omit a key for inheritance or an unset value, leave it commented to get that behavior.

```bash
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/reference/server.toml
.venv-mcp/bin/python -m sql_safety_executor config explain --config config/examples/reference/server.toml
```

Copy the files into your deployment directory and adjust relative paths using the table below. If you already have a configuration, merge the fields you need. Run `config check` and `config explain` on the new main file to verify the default connection, effective settings and read scope before pointing your Host at it.

To configure a MySQL alias, enable the commented MySQL block and supply its connection details, one password source and the desired read scope. Change `server.default_connection` if that alias should become the default.

## File responsibilities

Every referenced TOML declares `schema_version = 1`.

- `server.toml` names the connections/optional Skills files and the required default connection. It can also configure tools, output limits, common timeouts, logging and telemetry.
- `connections.toml` declares each target independently: backend, database identity, credentials, read scope and connection-level mutation permission.
- `skills.toml` configures trusted definitions, discovery/readiness, global mutation admission, preview tokens, optional MRTR and audit. Omitting its reference disables Skills; a referenced missing file is an error.

The server requires `--config`; it does not discover `.env` or accept implicit `DB_*` / `SKILLS_*` overrides. Unknown fields and invalid types fail validation. File paths resolve relative to the TOML that declares them. Configuration, secrets and shared dependencies remain snapshots until restart. `reload_skills()` defaults to Query publication; explicit `skill_type="mutation"` publishes trusted Mutation entries in each receiving instance. See the [Query](../../docs/guides/QUERY_SKILL_RELOAD.md) and [Mutation contracts](../../docs/guides/MUTATION_SKILL_RELOAD.md).

`skills.policy.exclude_profiles` accepts an array of strings, trims surrounding whitespace, lowercases and deduplicates them: `["DEMO", " demo "]` excludes `demo`. Empty/whitespace entries are errors; `[]` excludes nothing. Both discovery and execution enforce this policy. With reads denied or an empty read allowlist, even a tableless Query Skill is unavailable. `config check/explain` report safe semantic error codes without exposing configuration values; see the [configuration contract](../../docs/guides/CONFIGURATION_ZH.md).

## SQLite: check and start

The SQLite template uses the bundled `sample_data/demo.db` and requires no credentials:

```bash
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/sqlite/server.toml
.venv-mcp/bin/python -m sql_safety_executor config explain --config config/examples/sqlite/server.toml
.venv-mcp/bin/python -m sql_safety_executor serve --config config/examples/sqlite/server.toml
```

`check` and `explain` parse the same configuration and resolve secrets, but do not connect to databases or import business Skills. `explain` redacts secrets and describes effective settings and disabled features. Neither command proves database connectivity or Skill readiness. `serve` starts the stdio MCP process; normally a Host launches it using those arguments.

## MySQL and multiple targets

Set the MySQL host, user, database and allowed tables for your deployment. Both `mysql` and `multi` explicitly resolve `REPORTING_DB_PASSWORD` from the launching process. For example, in Bash:

```bash
read -r -s -p "Reporting database password: " REPORTING_DB_PASSWORD
export REPORTING_DB_PASSWORD
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/mysql/server.toml
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/multi/server.toml
```

An IDE Host must receive the variable in its own launch environment. A value stored only in `.env` is not read. All configured credentials are resolved during loading, so the multi-target template needs this variable even when SQLite is the default.

Alternatively, in your private connections file choose exactly one source:

```toml
mysql.password = { file = "secrets/reporting.password" }
# Alternatives: { env = "REPORTING_DB_PASSWORD" } or { value = "..." }
```

Place this key inside the chosen `[connections.<id>]` table, replacing the existing `mysql.password` key. Paths are relative to that connections file. Secret files must be nonempty UTF-8, at most 64 KiB; whitespace and a trailing newline are part of the password. No fallback source is tried. Keep real credentials out of tracked templates.

For multiple connections, omitted `connection_id` selects the explicit default. Unknown aliases fail without fallback. Read tools do not automatically query every connection; only `check_connection(scope="all")` explicitly selects all configured targets for diagnostics, when the request permits that scope.

## Controlled mutation example

This template intentionally points to a separate disposable database. Prepare it once:

```bash
.venv-mcp/bin/python scripts/setup_sqlite_demo.py --output local_data/mutation-demo.db
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/mutation/server.toml
```

The setup script refuses to overwrite an existing file. Its initial order has `id=1` and `status="pending"`. Save the following request parameters to a private JSON file, then supply its path:

```json
{"order_id": 1, "new_status": "confirmed"}
```

```bash
.venv-mcp/bin/python -m examples.manual_mutation_approval \
  --config config/examples/mutation/server.toml --flow preview \
  --skill sample-update-order-status --connection-id demo_write \
  --params-file /absolute/path/to/params.json
```

The reference Host displays the review and accepts only literal `APPROVE` before expiry. An approval performs a real write to the disposable database. Write admission requires all five configuration gates: Skills enabled, global mutations enabled, the connection in `allowed_connections`, connection mutation enabled, and the Skill in its allowlist. Read allowlists do not universally constrain mutation SQL. Adding the reset Skill also requires explicitly admitting that Skill; the public template does not grant it.

For MRTR, set `skills.mutation.mrtr.enabled = true` in your private Skills file and run the Host with that deployment's `--config` and `--flow mrtr`. This requires MCP `2026-07-28`, client form elicitation and a managed single-statement Skill. Older clients can use preview/execute; an unsupported MRTR call is rejected. The server trusts the Host's approval decision, without independently authenticating a human. Do not automatically retry unknown outcomes or lost responses; inspect business state first. Restart invalidates unused proposals.

Keep preview/execute as the deployment default; enable MRTR only for a Host verified with that deployment. The [October 1 acceptance audit](../../docs/validation/v3.8/V3_8_MRTR_NATIVE_2026_10_01_ZH.md) records working native Codex IDE interactions and a Copilot protocol rejection, with remaining UI cases listed separately. This is not a claim that all clients lack MRTR. Enabling MRTR leaves legacy execution available and does not independently prove human approval. Do not automatically switch write paths after an approval failure or unknown result.

## Copying templates into local configuration

Use the ignored `config/server.toml`, `config/connections.toml` and `config/skills.toml` for local deployment. Review existing files before copying; preserve your current settings and secrets. Copy all files referenced by the chosen main file, then adjust paths because their declaring directory has changed:

| Field | Template under `config/examples/<name>/` | Copy under `config/` |
|---|---|---|
| SQLite demo `sqlite.path` | `../../../sample_data/demo.db` | `../sample_data/demo.db` |
| Mutation `sqlite.path` | `../../../local_data/mutation-demo.db` | `../local_data/mutation-demo.db` |
| Explicit `skills.directory` for bundled Skills | `../../../skills` | `../skills` |
| Mutation `skills.audit.path` | `../../../logs/demo-mutations.jsonl` | `../logs/demo-mutations.jsonl` |
| Reference telemetry and Skill audit paths | `../../../logs/tool_calls.jsonl`, `../../../logs/skill_audit.jsonl` | `../logs/tool_calls.jsonl`, `../logs/skill_audit.jsonl` |
| Reference optional log file | `../../../logs/server.log` | `../logs/server.log` |
| `files.connections` / `files.skills` | Sibling filenames | Unchanged if still siblings |

For the reference files as provided, only the active SQLite path needs to change when copying to the repository's `config/`. The rows for optional paths apply when you set those keys explicitly. An omitted field with a relative default is resolved using the directory of the new file.

`config/*.toml`, `config/secrets/` and `mcp_config.local.json` are ignored; `config/examples/` is public and tracked. Other custom locations need their own ignore rules. Python Skills are trusted code; directory containment does not sandbox them. Use explicit, reviewed paths.

Check the local copy before pointing your Host at its absolute `server.toml` path. Stop the old process before switching versions. Rollback requires matching code, dependencies and configuration together. For every field, default and old-to-new mapping, see the [configuration and migration guide](../../docs/guides/CONFIGURATION_ZH.md); see also the [client guide](../../docs/guides/TEST_MCP_CLIENT_GUIDE.md) and [validation limits](../../docs/validation/v3.8/V3_8_VALIDATION_ZH.md).


v3.8.2 also supports component-based `read.relations` and a complete optional `mysql.sql_mode` array. See the [current configuration contract](../../docs/guides/CONFIGURATION_ZH.md#v382结构化声明与会话约定). These examples retain simple grants; runtime dependencies include pinned SQLGlot.
