# MCP Apps viewer

The Python server ships the generated `result_viewer.html`, `manifest.json` and
third-party licenses under `src/sql_safety_executor/mcp/apps/assets/`. Running an
installed Python package needs no Node, browser service, CDN or external assets.
The maintained source is this directory; do not edit the generated HTML directly.

Use Node 24 and npm 11 (packageManager: npm 11.17.0):

```bash
cd frontend
npm ci
npm test
npm run build
npx playwright install chromium
APPS_TEST_PYTHON=/absolute/path/to/validated/python npm run test:browser
git diff --exit-code -- ../src/sql_safety_executor/mcp/apps/assets
```

The Python interpreter must have this project installed (editable is acceptable
for development). Browser tests use the official AppBridge as an automated host,
a sandboxed iframe, generated production HTML and a real stdio Python server
with a disposable SQLite fixture. They do not establish compatibility with a
real GUI product. No configured databases or private deployment settings are used.

Vite bundles the official MCP Apps SDK and the three required Chart.js controllers
into one HTML. Versions and transitive dependencies are locked. The deterministic
manifest has the HTML SHA256, byte count and direct build/runtime dependency
versions; `THIRD_PARTY_LICENSES.txt` ships applicable runtime license notices.
Build output contains no timestamps. CI rebuilds and checks generated files.
Production bundling removes SDK console calls so parameter/result payloads are
not copied into the browser console. UI errors remain visible; server logging
and audit policy remain independent. The test Host logs only disposable fixtures.

The shared Viewer groups result status, a table with a sticky header, pagination
and expandable controls. The Query Skill parameter form starts collapsed, with
the parameters for the displayed result shown above it. **Column settings**
toggles visibility and offers **Default**, **Text** or **Exact number** for each
column.
Skill `ui.table.priority_columns` can supply the initial visible column order.
Skill `ui.chart` selects a chart and axes. It starts collapsed unless the Skill
sets `initially_open: true` and the returned data can be plotted. Closing a chart
releases its instance. Pagination updates only the table. A successful rerun of
the same Skill on the same connection keeps applicable column and chart choices
and clears search and filters. See the [Apps guide](../docs/guides/MCP_APPS.md#skill-metadata).

The Viewer preserves the result contract and its integer/binary/float tags.
Numeric values align at the end of the cell. Decimal strings can use the
existing Skill format hint or the card's **Exact number** control for precise
comparison. Plain text keeps text semantics and leading zeros. Valid declared
dates sort by date and display their original text. Null, missing, empty
string, zero and false are distinguishable. The exact comparator bounds the
decimal input to 512 characters and exponent magnitude to 1,000,000.

Charts use current filtered rows across all pages. Category axes are equally
spaced. Charts preserve row order and null gaps and operate without aggregation.
Decimal conversion is limited to plot coordinates. The chart reports skipped,
potentially approximate and limited points. Export operates on original values
across all pages of the requested row scope, including available hidden columns.
JSON retains protocol tags. CSV quotes fields and prefixes text with spreadsheet
formula markers, which may change its text representation. Prefer JSON for
machine processing.

Local analysis considers at most 5,000 returned rows and 100 columns, renders at
most 100 rows per page, and plots at most 2,000 points. Text previews show at most
160 characters on the first line. Cell details and searchable text are capped at
20,000 characters. Parameter forms
support at most 100 parameters and 20,000 input characters per field. Search/filter
terms have a 256-character limit. Exports are limited to 5,000 rows and 4,000,000
UTF-16 code units of serialized text, including delimiters and CSV headings.
Wide results require JSON export to retain every field. These bounds
are operation limits, not a memory cap: the Viewer can retain the full received
result, additional strings and DOM/chart objects, while the Host may retain its
own result copy. They do not change server SQL/result limits. Limits and
truncation are shown; no automatic database fetch expands the data.

Optional fields have explicit include controls, distinguishing omission from
empty text, zero and false. Integer input remains decimal text for authoritative
server coercion. Requery pins the resolved connection ID and uses only
`execute_query_skill`; no SQL is generated in the browser. Once a user submits,
its correlated response is authoritative and late host result notifications are
ignored. Cancellation invalidates an in-flight response and aborts the local SDK wait;
this does not prove that server SQL was interrupted. No automatic retry occurs.
Editing/failed queries mark retained results with their original parameters.
Query buttons and Enter handlers invoke the SDK directly; no `allow-forms`
sandbox permission or browser form navigation is required.

Host-mediated downloads use the SDK capability when advertised. A prepared
export provides selectable text for manual copying if download or clipboard
access fails. Export feedback has its own status area. A superseded export can no
longer supply copyable text or change the current feedback. Without server-tool
capability the Viewer remains usable and requery is
disabled. Initialization failure is explicit and the ordinary host text/JSON path
remains available. No UI activity automatically sends results back to the model.

Local lifecycle handling lives in `src/lifecycle.ts`. The `app.onteardown` handler
responds to Host `ui/resource-teardown` after idempotent local cleanup: abort pending
SDK waits, destroy charts, stop size observation/queued frames, clear result and
export data, and release associated DOM/listeners. It does not close the transport
before the teardown response. Keep `app.onteardown` registered after permanent
cleanup so repeated Host requests can still receive a valid `{}` acknowledgement.
`pagehide` performs permanent cleanup and best-effort
bridge closure. A bridge `app.onclose` releases active resources but retains returned
rows for local table/filter/text export; requery and chart rebuilding are disabled.
In the disconnected state, collapsing the export section clears its string/textarea
cache. Rows remain available for another local export; active-state collapsing
keeps its existing behavior. No local result-release or Host-close-request button
is provided, following the maintainer's decision.
Late callbacks cannot restore a released View. The View never closes the shared
server or database pool. The Host sends teardown and owns actual unmounting;
neither a completed tool call nor a finished conversation turn triggers it here.
Hidden or offscreen does not imply disposal. Actual Host teardown behavior needs
separate GUI evidence.

SDK automatic resizing is disabled. One managed ResizeObserver queues at most
one animation frame and sends only changed dimensions. Lifecycle cleanup cancels
the frame and disconnects the observer. Theme and supported style variables apply
from initial and updated Host context. CSS supplies system and forced-color
fallbacks, with resolved palette colors shared by the chart. Theme changes and
local display actions make no MCP tool calls or database queries.

Server-side MySQL idle reclamation is configured independently per connection in
`connections.toml`: `lifecycle.idle_reclaim_enabled=false` and
`lifecycle.idle_timeout_seconds=1200` by default. Only MySQL can opt in; enabling it
for SQLite is rejected. A managed runtime worker checks idle adapters without SQL
or pings, waits for complete synchronous operations/transaction cleanup to finish,
and disposes returned pool connections while retaining the Engine/session contract.
The next operation lazily reconnects with possible cold-start latency. This backend
setting applies to text/CLI/metadata/Skill calls as well as Apps reruns, and is
unaffected by the Apps switch. It does not close the Host/MCP session or replay
writes. See the [configuration contract](../docs/guides/CONFIGURATION_ZH.md#mysql-idle-reclaim).
