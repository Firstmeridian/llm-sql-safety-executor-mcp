# Configure one database and review optional report changes

[中文](WORKSPACE_ZH.md) · [First use](FIRST_USE.md) · [Full reference in Chinese](CONFIGURATION_ZH.md)

**For a first query, section 1 is enough.** Version 3.9.0b1 accepts both standalone TOML and existing split files. Keep working deployments unchanged. The optional workspace lets an agent prepare a change for a local operator to review and approve.

## 1. Choose an editor

For an existing SQLite file with an `orders` table, save these seven lines as `server.toml`. Relative paths start in the configuration directory. A sole alias becomes the default.

```toml
schema_version = 1
layout = "single"
[connections.west]
type = "sqlite"
sqlite.path = "reports.db"
read.mode = "allowlist"
read.tables = ["orders"]
```

To generate a file instead, complete the [demo](FIRST_USE.md) and run these commands next to `my-demo`. Use a fresh name for `local`.

```sh
sql-safety-executor init sqlite --dir local --single-file --alias west --database my-demo/demo.db --table orders &&
sql-safety-executor config check --config local/server.toml &&
sql-safety-executor config host --config local/server.toml --format codex --name local-west
```

- For a form, run `sql-safety-executor config wizard --output setup.html`. Open the offline page, save the generated TOML as a new file, check its paths and run `config check`. The page does not read your current files or connect to a database. For editor completion run `sql-safety-executor config schema single`.
- For MySQL, adapt `sql-safety-executor init mysql --single-file --dir accounts --alias west --host db.example.org --database billing --user reports --password-env REPORTS_DB_PASSWORD --table invoices`. Set the named variable separately for the CLI and your client. Use `--tls-ca /path/to/ca.pem` for verified TLS. Keep passwords out of commands, forms and prompts.
- Compare an edited copy with `config plan --baseline local/server.toml --config candidate.toml`. Inspect local paths before sharing `config explain --config candidate.toml`. The server uses the same loader for generated files, manual edits and workspace proposals. A static check leaves the database unopened. Confirm the table with a real query from your client.
- Use `[files]` for split files and `layout = "single"` for a standalone file. Combining them is invalid. Explicitly configure `[skills.publication]` when enabling Skills in a standalone file. Legacy split configurations retain their previous behavior when that section is absent. New read-only installations can keep publishing tools off.

## 2. Let an agent draft a report

Use the `local/server.toml` from section 1. If you started with split files, use `--single-file` in a new directory and keep the originals. Import a single-file configuration with one read-only allowlist connection, no `[skills]` or `[observability]`, and an existing SQLite file or MySQL password from an environment variable. Import resolves the SQLite path. The original file remains independent. Use a fresh directory for `team`. If initialization fails, check the error before operating on an existing workspace.

```sh
sql-safety-executor maintenance init --dir team --config local/server.toml &&
sql-safety-executor maintenance status --dir team &&
sql-safety-executor maintenance host --dir team --role reader --format codex &&
sql-safety-executor maintenance host --dir team --role maintainer --format codex
```

Give ordinary clients only the `reader` entry. A maintainer sees table names and can inspect full report definitions. Give that entry only to a trusted client. Connecting both roles to one client gives it both sets of capabilities. Other formats are `vscode` and `json`. The commands print entries and leave client settings unchanged.

The maintenance MCP exposes three tools. `inspect_workspace` returns a `revision`. Pass it as `expected` with a `change` to `propose_change`. Then `publish_approved_change` can select the exact proposal after local approval. Testing, approval, revocation and rollback are local CLI actions. Agents with shell or filesystem access under the operator's account can use that access too. Use separate operating system permissions if independent review must be enforced.

**Inspect before proposing.** Call `inspect_workspace` with no arguments for discovery or creation. For edits, supply the existing `report_name`. Tool hints describe a read-only inspection, an additive draft and a change to the selected revision. Clients choose when to ask for confirmation. Each submission creates a new proposal ID. If a response is lost, check the revision and local records before trying again. Publication still requires separate local approval.

### Try a SELECT report

Save this as `change.json`. For `edit`, supply the complete replacement under the same name. SQL bindings must match the named parameters. Send one change per proposal.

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

For a separate settings change, try `{"operation":"configure","settings":{"result_rows":25,"query_seconds":10}}`. Allowed settings are `result_rows` (1–10,000), `result_chars` (2–4,000,000), `query_seconds` (1–120) and `apps_enabled` (boolean). Connection details, grants, secrets and Mutation Skills stay outside this workflow.

Replace `REV` with the current full `revision`, and `ID` with the complete `id` returned by `propose`. Save `{"floor":100}` in `params.json`. A report test performs a real read and prints its result locally. Review settings changes without the report test.

```sh
sql-safety-executor maintenance propose --dir team --expected REV --input change.json
sql-safety-executor maintenance review --dir team --id ID
sql-safety-executor maintenance test --dir team --id ID --params params.json
```

**Check the value inside the row.** The demo should return `result.data` equal to `[{"orders":2}]`. One summary row represents two matching orders. Check `result.success=true` and `result.truncated=false`. A query error or a partial result makes `maintenance test` exit with code 2 while preserving any receipt. Stop and investigate. An exit code of 0 still requires checking the values before approval.

### Select a version and reconnect

Review the diff, parameters, business rules and test result before approving. The default lifetime is 60 minutes. Choose 1 to 1,440 with `--minutes`. Withdraw an unused approval with `maintenance revoke --dir team --id ID`. If it expires, review again and revoke before reapproving, or submit a new proposal. On `stale_revision`, inspect the current version and make a new proposal against it.

```sh
sql-safety-executor maintenance approve --dir team --id ID --minutes 15
sql-safety-executor maintenance publish --dir team --id ID
sql-safety-executor maintenance status --dir team
```

Publish once, locally or through the maintenance tool. Existing readers keep their selected snapshot. When there are no calls in flight, start a fresh reader from the actual client and check the report list and results. `running_host = "unverified"` means live confirmation is still due.

To select the preceding snapshot, run `maintenance rollback --dir team --expected CURRENT_REV`. This creates a new revision. Reconnect and verify again. Rollback leaves database contents, past answers and client settings unchanged. The directory contains versions, proposals and audit material. Limit access and back up the whole directory with changes paused. On `workspace_busy`, check for an active operation before intervening. Leave `HEAD`, history and snapshots intact.

For example, reconnect the `reader` after publishing `orders-above` and call it on `west` with `{"floor":100}`. Expect `[{"orders":2}]` again. For a row limit change, use a known query with more rows than the limit. Verify returned rows, total rows and the truncation flag. [Client and rollback checks (Chinese)](../validation/v3.9/V3_9_0B1_ZH.md#maintenance-preview)

## 3. Upgrade and fall back

Keep the previous interpreter, configuration files, reports and client entry. Test a new install separately. Version 3.9.0b1 recognizes the original a1 demo. To return to a1, use its original split files and demo directory. The older demo verifier reports `demo_changed` on the new demo and the older package does not understand standalone files or workspaces. Verify the old demo, then check the actual client. [Migration observations in Chinese](../validation/v3.9/V3_9_0B1_ZH.md)

<a id="from-v22"></a>

### Upgrading a v2.2 client

1. Save the original launch command, interpreter, working directory and `.env` together. Record the permitted tables, limits and one known answer. Keep this installation usable.
2. Install b1 in a new environment. Use [the database setup steps](FIRST_USE.md#mysql) to create a separate TOML file for the same tables. Check the effective scope, default connection and limits with `config check` and `config explain`. Compare them to the old settings before updating a client. Never paste the contents of `.env` into a prompt.
3. Open a separate client session. Check a known total, an empty period, a truncated query and an identifier beyond JavaScript’s safe integer range. The new result includes `connection_id`. Read `{"$type":"integer","value":"9007199254740993"}` as exact decimal text or an arbitrary-precision integer. Conversion to a floating-point number can change the identifier.
4. To roll back, finish pending calls, restore the old client entry with its original environment, reopen the session and verify the same report. Reconnecting cannot undo database writes. See the [two-database rehearsal](../validation/v3.9/V3_9_0B1_ZH.md#from-v22).
