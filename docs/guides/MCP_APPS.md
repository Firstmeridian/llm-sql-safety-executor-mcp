# Read-only MCP Apps analysis (v3.9.0b1)

English | [中文](MCP_APPS_ZH.md)

Apps is an optional graphical enhancement. Raw queries and Query Skills continue to return text and structured results. Compatible hosts can render tables, charts and Query Skill parameter forms. The installed Python server needs no Node development server. The November 23 session on VS Code `1.147.0` / Copilot Chat `0.75.0` verified display, local exploration and in-card reruns of an isolated SQLite report. Native downloads, raw `query` cards, parameter and model-only rejection, and wire-level teardown remain outside that session's evidence. [Host acceptance record (Chinese)](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

**Reading the card.** When a first request fails, is cancelled or disconnects before any usable result, the new Viewer replaces its waiting message with `No usable result received.` A successful empty result shows `No rows returned.` If a refresh fails, check the parameters of the last successful result still on screen. [Inspector Web 2.21.0 tests](../validation/v3.9/V3_9_0B1_ZH.md#inspector-web) cover plain queries, a denial, in-card reruns, cancelling a download and the actual JSON file. Test desktop clients separately.

## Enable and use

Add this top-level section to the existing `server.toml`, validate with `config check`, then restart the intended consumer using the normal workflow:

```toml
[apps]
enabled = true
```

The default is false. Skill reload does not reload configuration. Clients without Apps support continue to receive ordinary tool results.

- **When enabled (`apps.enabled = true`)**: **no new MCP tools are exposed**; tool names, counts, input schemas and server instructions stay identical. The server registers one versioned `ui://` resource, attaches audience and View metadata to existing tools (`execute_query_skill` is callable by `model` and `app`; `query` binds the read-only Viewer while remaining `model`-only; all other tools remain `model`-only), and projects presentation context into `execute_query_skill` result `_meta["sql-safety-executor/apps"]`.
- **When disabled (`apps.enabled = false`, the default)**, the server skips `ui://` resource registration, packaged HTML reads, tool Apps metadata and presentation `_meta`. `execute_query_skill` skips Viewer-only context construction, the definition signature for that execution and three deep copies. Query Skills with a valid `ui` section remain discoverable, reloadable and runnable.

In either mode, `query`, Query Skills and `sample` tag integers beyond JavaScript's safe range with `$type: "integer"`. Internal `COUNT` values remain native numbers. Catalog startup and `reload_skills()` validate `ui`, and the shared definition signature includes `ui` to detect UI-only changes on reload. Both `list_skills` and `get_skill_detail` omit `ui`. The installed package still includes shared models, configuration and Viewer assets. MySQL idle reclamation is controlled independently per connection. [Disabled-path verification and performance observations](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#followup-20261116) · [MySQL idle reclamation](#independent-mysql-idle-reclamation)

Parameter forms additionally require the existing Skills feature to be enabled and a runnable Query Skill on the selected connection. The Apps switch does not enable Skills, grant connection access or authorize writes.

1. **Initial display and continued use.** An Apps-capable Host can open the Viewer from an Agent's `query` or `execute_query_skill` result. If the Host keeps the card mounted after the reply, local inspection can continue. Query Skill reruns also require an active bridge and the Host's `serverTools` capability.
2. **Local interactions.** Sort, search, filter, paginate, change displayed columns and formats, or choose chart axes using already received rows. These actions make zero MCP tool calls and zero database queries. Optional file downloads pass frontend-prepared text to the Host's `ui/download-file`.
3. **Parameter reruns.** Open **Query parameters** to edit a Query Skill's inputs. Editing updates the draft. With the bridge online and Host tool forwarding available, a locally valid **Run query** or Enter submission sends one `tools/call` for `execute_query_skill`. The Viewer takes `skill_name` and `connection_id` from the current card and `params` from the submission. The server executes the published Query Skill under the parameter checks, connection and table permissions, SQL read policy, timeouts, output limits and optional audit. The result refreshes the card without requiring a new Agent turn. Raw `query` cards offer local exploration and export.
4. **Export scope and conversation boundary.** Export covers all received rows or the filtered set across all local pages, including columns hidden from the table. Selectable export text remains available when Host download is unsupported. The Viewer keeps rerun and filter state locally. Host policy determines what is recorded in the conversation or passed to the model. Use the conversation when the Agent needs to analyze new data.

`row_count` counts returned rows; `total_rows` counts rows fetched for this SQL, which may already contain LIMIT. Server truncation and Viewer display limits are reported separately. Draft parameters and last successful result parameters remain distinct. A failed rerun can retain the previous result with its original context; it does not become an empty result or a successful result for the new parameters. There is no polling, automatic retry or background completion query.

Use a copy of the bundled SQLite database in VS Code Copilot Chat to verify interaction after the agent reply, the rerun count, empty results and errors, and export contents. [Real-host walkthrough (Chinese)](MCP_APPS_HOST_ACCEPTANCE_ZH.md)

## Skill metadata

Since `3.9.0b1`, `ui.metric_note` and `ui.empty_note` accept up to 512 characters each of nonempty plain text. The first describes the metric. The second applies only to a successful untruncated result with zero total rows, zero returned rows and an empty data array. Client filtering, a row too large to return or a failed refresh cannot establish an empty period. Notes do not update the model context. Include decisive business rules in `description` for report discovery. See the [monthly example](../../skills/sample-monthly-sales-report-sqlite/skill_def.md).

Query Skills may add optional pure-data `ui` metadata in `skill_def.md` frontmatter:

```yaml
ui:
  title: Daily sales
  columns:
    date: {label: Date, format: date}
    revenue: {label: Sales, format: decimal}
    order_count: {label: Orders, format: integer}
  table:
    priority_columns: [date, revenue, order_count]
  chart: {type: line, x: date, y: revenue, initially_open: true}
  form: {order: [year, month]}
```

The bundled SQLite monthly report uses these fields. Declare `unit` only when known. The Viewer does not infer currency. The supported column hints are `label`, `format` and `unit`, with formats `text/integer/decimal/date/datetime`. `form.order` controls parameter field order. Two optional display presets specialize the shared Viewer.

- `table.priority_columns` lists 1–100 distinct result labels. Matching columns are shown initially in that order. Other available columns can be enabled from **Column settings**. If the field is omitted or no labels match, the Viewer shows its available columns in result order. Search, chart selection and export retain access to hidden columns within their existing limits.
- `chart` requires `type`, `x` and `y`. It supports `line/bar/scatter`. A preset selects the chart and axes. The card starts with the chart closed unless `initially_open: true` is set and the result can be plotted. Opening or closing it afterwards affects the current card. Result columns missing from a preset leave the table usable.

Both presets control presentation only. Use a server build that recognizes them, including with Apps disabled. The Catalog validates them as Skill metadata and includes them in the existing reload signature.

Business parameter definitions remain in `params`: `int/float/str/bool`, `required/min/max/enum/description`. Omitted optional values, empty strings, zero and false remain distinct. Integer controls preserve decimal text for server coercion. Dates remain strings. Skills without UI metadata still get a generic table/form.

Invalid declarations follow normal Catalog startup rules; explicit reload rejects an invalid candidate atomically and retains the old Catalog. Execution SQL, UI metadata and normalized parameters use the same request snapshot. A later rerun uses the current definition; incompatible parameters cause an error. Reopen through the Agent to obtain the new definition rather than automatically retrying or executing old SQL.

## Numeric and export contract

In v3.8.3, public read results (`query`, Query Skills and `sample`) encode integers outside ±9007199254740991 as:

```json
{"$type":"integer","value":"9007199254740993"}
```

This also applies with Apps disabled. Small integers and booleans keep their existing representation. Cell consumers must recognize the tag or explicitly convert in their business SQL. Custom Mutation results are not rewritten. Charts do not silently round these values. JSON export preserves the server representation, including Decimal/date strings and binary/non-finite tags; it does not reconstruct database-native types.

CSV escapes delimiters, quotes and newlines and mitigates text formulas. This can change text representation and cannot guarantee identical interpretation by every spreadsheet. Spreadsheets may also convert long numbers automatically; use JSON when checking exact large integers and the returned representation. Host download failure falls back to selectable export text; clipboard permission is optional.

Exports are limited to 5,000 rows and 4,000,000 UTF-16 code units in the final text, including CSV headers, delimiters and line endings. The export area reports the current format, scope and outcome. A new export attempt or a scope, filter or sort change clears the previous copyable text. Query errors remain visible independently.

## Shared layout and customization

Every result uses the shared Viewer. It groups the title, connection and status at the top and keeps truncation, failures and stale-result messages visible. The table scrolls horizontally inside the card, with sortable headers and pagination. Search remains visible. The column settings, filter, chart and export sections can be opened when needed. The Query Skill form starts collapsed. The parameters that produced the current result appear above it.

Use **Column settings** to show or hide columns and choose **Default**, **Text** or **Exact number** for a column. **Exact number** enables exact numeric sorting and makes eligible numeric strings available for plotting, which is useful for raw SQL results containing decimal values encoded as text. Plain text such as `00123` keeps its original text by default. Numeric values align to the end of the cell. Valid, explicitly declared dates can be sorted as dates, with the original date/time text and offset kept. The Viewer distinguishes null, missing fields, empty strings, zero and false. Long text, structured values and binary data have bounded previews and keyboard-accessible details.

Card settings are local. A successful rerun of the same Skill on the same connection keeps applicable column and chart choices, clears local search and filtering, and returns to the first page. Export uses the original returned values and fields. Skill authors have the declarative fields above and share the same UI styling, layout and controls.

These VS Code Copilot Chat screenshots illustrate `sample-monthly-sales-report-sqlite` with December 2025 data from `analytics_rich_sqlite`. The November 23 acceptance run used the isolated `demo` connection and January 2026 data. [Host acceptance record (Chinese)](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

1. The **priority-column table** shows the title, connection, status and result parameters above the collapsed form. `ui.table.priority_columns` initially displays `Date`, `Sales` and `Orders` alongside search, filter, column settings and pagination.

   ![Query Skill monthly report header and table](../../readme_pic/sample-monthly-sales-report-sqlite-2.png)

2. The **preset line chart** opens automatically through `ui.chart.initially_open`. Its series uses filtered rows across table pages within the chart limits. The export and `Result details` panels are collapsed below it.

   ![Preset sales line chart and collapsed panels](../../readme_pic/sample-monthly-sales-report-sqlite-3.png)

3. The **expanded parameter form** lets you edit `year` and `month` and click `Run query` to refresh the card in place.

   ![Expanded parameter form with Run query](../../readme_pic/sample-monthly-sales-report-sqlite-1.png)

Open `Export returned data` to prepare CSV or JSON for filtered or received rows, including hidden columns such as `avg_order_value`. Copyable text is available alongside any download support the Host offers. Open `Result details` for the Skill name, version and definition signature.

Edit `frontend/src/style.css` for visual styles, `frontend/index.html` for structure, and `frontend/src/main.ts` for forms/charts/interaction. Rebuild generated assets as described in [frontend/README](../../frontend/README.md), restart the actual consumer and reopen the View. Do not edit generated HTML directly. Skill-only metadata changes can use Query reload followed by another query; existing Views do not receive live declaration updates.

The Viewer applies the initial and updated Host theme and supported style variables. The system color scheme supplies a fallback when the Host omits a theme. High-contrast forced colors use system colors. An open chart shares the Viewer palette and can update without resetting the table, parameters or chart selection. See the [official theme patterns](https://github.com/modelcontextprotocol/ext-apps/blob/main/docs/patterns.md).

## Connections and teardown

A single tool call / Agent turn, the frontend Viewer card, the Host-to-MCP session/process, and the server's database engine/pool have four separate lifecycles; completion or closure in one layer does not imply closure in another:

| Event | Frontend Viewer | Host-to-MCP and database pool |
| --- | --- | --- |
| Query returns | The Host can display the result in a new or existing card | The query's scoped DB checkout has returned to the pool. The physical connection, MCP session and server can stay available |
| Agent finishes its reply | Local inspection can continue in a retained card. Reruns require an active tool-capable bridge | Reply completion leaves MCP and database lifetime to the Host and server |
| Host `ui/resource-teardown` request | Clears View data and resources and replies `{}` before Host removal | The shared MCP session and database pools are independent of the View |
| Page `pagehide` event | Clears View data and resources and attempts to close the bridge | Browser-side fallback with no teardown response. It leaves the shared MCP session and database pools alone |
| `app.onclose` (bridge disconnected) | Releases charts and size observers and disables reruns, keeping received rows for read-only table/export use | Does not prove that the backend MCP service or database pool has closed |
| Opted-in MySQL idle reclamation | A retained card can keep displaying received rows | The server releases available connections in the idle pool and keeps MCP running. The next database operation reconnects lazily |
| Normal MCP service shutdown | Host policy determines whether the card stays visible | Stops the sweeper if running, then closes instantiated adapters |

Apps do not allocate a database connection per View. HTML is read once during registration; resource reads do not query the database. Database operations reuse existing scoped connections/pools, cleaned up during normal runtime shutdown. See the [official architecture](https://apps.extensions.modelcontextprotocol.io/api/documents/overview.html).

There is no application idle expiry, automatic reconnect or query polling. The ten-second timeout applies only to initialization. Host policy determines when a View is retained or unmounted; hidden does not mean destroyed. Active Views hold data, DOM, charts and listeners. A managed ResizeObserver and at most one queued animation frame coalesce size notifications, without polling. No continuous model inference or background SQL is introduced, but retained Views still cost resources. The 5,000-row analysis and 4,000,000-character export limits are operation limits, not memory limits: the View can retain the full received result and additional strings, while its Host may retain its own result copy.

The protocol requires the Host to send `ui/resource-teardown` before unmounting the View and recommends waiting for the View's response before removing its container. This project implements the Viewer receiver and response and verifies them with a controlled Host harness. Each Host controls when it sends the request and removes its container. Reply completion has no prescribed teardown trigger. Closing a panel or conversation can lead to teardown if the Host removes the View then. See the [MCP Apps specification](https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx#notifications-host--view).

The frontend registers `app.onteardown` and uses idempotent cleanup from `frontend/src/lifecycle.ts`: abort local SDK waits, destroy charts, disconnect the size observer, cancel queued animation frames, and clear result/parameter/export data, associated DOM and listeners before returning the response. The handler keeps the bridge open for that response and remains registered after permanent cleanup, allowing repeated requests to receive a valid `{}` response. `pagehide` performs permanent cleanup and best-effort bridge closure when leaving the page.

`app.onclose` means the bridge has disconnected. It releases charts, size reporting and pending requests and disables reruns, while retaining received rows for the local table, filtering and text export. There is no automatic reconnect. Collapsing the export section in this disconnected state clears the export string/textarea cache; the rows remain available, so reopening and choosing export regenerates the text locally. Collapsing while active keeps its existing behavior. Late responses cannot resurrect a released View. Aborting a local wait or receiving a Host cancellation notification does not prove that server SQL was interrupted.

The maintainer chose to omit both a local result-release button and a Host-close request button: this result card remains readable, while the Host owns its container controls. SDK 2.0.4 offers `app.requestTeardown()` as a notification, whose successful delivery does not prove Host acceptance or completion; no capability currently establishes support. The Viewer does not call it. See [App teardown](https://apps.extensions.modelcontextprotocol.io/api/classes/app.App.html#onteardown) and [Host teardown](https://apps.extensions.modelcontextprotocol.io/api/classes/app-bridge.AppBridge.html#teardownresource).

None of these frontend cleanup paths closes the MCP process, Host-to-MCP session or shared database pool. Database connections may remain until independent idle reclamation or normal service shutdown.

**Reopening a historical card** depends on the Host's saved tool result and its ability to resolve the originating server entry and load the Viewer resource at `ui://sql-safety-executor/results-v1.html`. A restored card can show the saved rows. Submitting a fresh query requires an active bridge and Host tool forwarding. In the tested editor-managed VS Code setup, reopening the QA conversation after removing `sql-apps-qa` left its card on the loading prompt. The original tool inputs and outputs could still be expanded.

## Independent MySQL idle reclamation

An existing MySQL alias in `connections.toml` can opt in:

```toml
[connections.reporting.lifecycle]
idle_reclaim_enabled = true
idle_timeout_seconds = 1200
```

The feature defaults off, with a 1200-second (20-minute) timeout configurable as a strict positive integer. Enabling it for SQLite is a configuration error. This implementation releases only idle MySQL pool connections, retaining the Engine, its session initialization listener, pinned SQL modes and CTE semantic identity. Reclamation requires no active operation and expiry since the last complete operation; in-flight queries, transaction cleanup and still-running synchronous workers remain active after a frontend disconnect or cancelled wait.

A managed runtime worker uses a nominal wait interval capped at 30 seconds, sends no SQL/ping, and stops at service shutdown. Actual reclamation can take longer due to scheduling, active operations and connection closure. The next operation lazily establishes physical connections, with possible cold-start latency and no automatic write replay. This setting is independent of `[apps]`: ordinary text/CLI calls, metadata and Skills on the same alias use it, including when Apps is disabled. Configuration is a process snapshot and changes require restart. See the [configuration contract (Chinese)](CONFIGURATION_ZH.md#mysql-idle-reclaim).

Keep the default off initially. Consider opting in for an alias that sees only a few queries a day while Copilot or Codex keeps services running for hours, or when several service processes hold idle MySQL sessions for long periods. Start with `1200` seconds. Frequent consecutive queries benefit from warm connections when session capacity is ample. Local Viewer filtering, pagination and export do not reset the idle timer.

## Runtime cost and switch scope

Enabled Apps add HTML residency and resource transfer, tool metadata, Query Skill presentation-context serialization, and browser rendering, filtering, charting and export work. The generated manifest records the HTML byte size. Local search and sorting scan bounded returned data. Pagination changes the table page, while an open chart remains scoped to all filtered rows. Closing the chart releases its Chart.js instance. File size and local timings describe their measured inputs and paths. [Generated manifest](../../src/sql_safety_executor/mcp/apps/assets/manifest.json) · [Validation report](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md)

When `apps.enabled=true` is set on a Host that does not render Views, server-side UI resource registration and `execute_query_skill` presentation-context projection still occur; keep `apps.enabled=false` when no GUI is needed to skip that runtime presentation work (see [Enable and use](#enable-and-use) for the shared contracts retained relative to v3.8.2). Editing TOML does not remove retained Host Views or revoke read permissions.

## Boundaries and packaging

Only `execute_query_skill` is App-callable. All other tools, including raw query, Mutation, MRTR approval, reload and metadata tools, are model-only. Compliant hosts enforce this declaration; it is not proof of caller origin or a replacement for server authorization. The shared rerun tool allows Query Skills within existing permissions, not a cryptographic binding to the initially opened Skill.

One fixed versioned `ui://` resource uses minimal CSP without external network dependencies. Skill/database text cannot supply executable markup or callbacks. Result `_meta["sql-safety-executor/apps"]` contains the form's execution context; hosts can inspect it and it is not a confidential channel. Telemetry continues to select diagnostic fields rather than recording complete context/parameters.

Sources and the frontend lockfile live under `frontend/`. The generated HTML and manifest ship inside the Python package. The validation report records browser harness results against each installed package and the scenarios checked on VS Code Copilot. Host behavior for other products and versions requires evidence from those products and versions. [Frontend build instructions](../../frontend/README.md) · [Validation report (Chinese)](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md)
