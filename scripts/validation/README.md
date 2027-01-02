# Contract validation entry points

Use a Python interpreter that loads SQLite 3.53.1 or later for the SQLite
contracts. From the checkout, select it with `uv sync --frozen --group dev --python /path/to/python`.
The entry points and portable tests below do not need `local_archive`,
historical commits or a developer's absolute directory.
Historical reports remain evidence for their original inputs, not current runs.

<a id="delivery-b1"></a>
## Report delivery on a reviewed wheel

Start in the checkout with a newly installed, non-editable wheel and a supported Python SQLite runtime. The examples use a POSIX shell. Replace `PY` with its absolute interpreter and point `WHEEL` at exactly the installed file. Give each run a new output directory outside Git. The first block needs no model login, API key or application database.

```sh
PY=/path/to/venv/bin/python
WHEEL=/path/to/llm_sql_safety_executor_mcp-3.9.0b1-py3-none-any.whl
OUT="$(mktemp -d)"
"$PY" -B -m scripts.validation.delivery --runner control --wheel "$WHEEL" --output "$OUT/decision"
"$PY" -B -m scripts.validation.delivery.review --batch current "$OUT/decision"
"$PY" -B -m scripts.validation.delivery.monthly --wheel "$WHEEL" --output "$OUT/monthly"
"$PY" -B -m scripts.validation.delivery.grain --wheel "$WHEEL" --output "$OUT/rows"
V39=docs/validation/v3.9
"$PY" -B -m scripts.validation.delivery.pairs --check \
  --archive "$V39/evidence/pairs-20270102/batches.json.gz" --reader "$V39/reader/pairs.html"
"$PY" -B -m scripts.validation.delivery.commerce --wheel "$WHEEL" --output "$OUT/commerce"
"$PY" -B -m scripts.validation.delivery.queue --plan scripts/validation/delivery/compare.toml --wheel "$WHEEL" --output "$OUT/jobs"
```

- The 18 decision controls cover two synthetic domains, report selection, stopping and alternative reads. The six monthly controls pair the shipped example with a shorter description on identical input. Eight more vary a prompt about how to group rows, with two daily reports, one itemized list and a stop condition. Four settlement tasks use signed amounts and a separate invoice oracle. To add an isolated loopback MySQL server to `delivery.commerce`, provide `--mysql-basedir` pointing to a local MySQL distribution with server binaries. The script does not use configured databases.
- `delivery.queue` prints the plan and combined limit by default. The sample includes API jobs capped at a combined USD 14. **Only after reviewing spend** add `--run --max-usd 14` to execute that plan. A CLI job also requires `--allow-codex`. Jobs run sequentially, without a daemon. `--resume` rechecks sealed receipts and matching inputs. Pending usage or an unfinished job blocks the batch. Inspect its records before any separate experiment. Never delete receipts to trigger a retry.
- To spend **Codex quota**, run `"$PY" -B -m scripts.validation.delivery.monthly_cli --wheel "$WHEEL" --output "$OUT/cli" --rounds 3 --allow-codex`. This opens 18 ephemeral, read-only sessions. Use `delivery.grain --rounds 3 --allow-codex` for 24 sessions, or `delivery.commerce_cli --allow-codex` for four on SQLite plus four on a disposable server if `--mysql-basedir` is set. Supply `--wheel` and a new `--output` to each. Both support `--keep-selected` for local synthetic answers. With `delivery` itself, choose `--runner codex` for the 10-case sample. Keep the API and CLI denominators separate.
- To spend an **API budget**, supply `OPENAI_API_KEY` to the evaluation process, select `--runner api` with `delivery`, and specify `--budget-usd` and `--rounds`. The separate `monthly` and `commerce` checks opt into the API by specifying a budget. An interrupted request can have real cost. Reserve it separately. Exclude missing answers from comparisons and report the number of requests without recorded usage.
- For local human review of synthetic finals, `delivery --keep selected` and the monthly runners' `--keep-selected` keep first-round answers, failures and recoveries up to 16 KiB each. Defaults retain no raw answers. Keep `private-answers.jsonl` private. Verify compact archives independently, omit real data and inspect each public projection.

The [bilingual b1 page](../../docs/validation/v3.9/V3_9_0B1_ZH.html) links to the [a1 decision study](../../docs/validation/v3.9/reader/decisions.html), [b1 CLI replication](../../docs/validation/v3.9/reader/decisions-b1.html), [paired answers](../../docs/validation/v3.9/reader/pairs.html) and [repeat batches](../../docs/validation/v3.9/reader/history.html). The offline reader and browser checks in [CI](../../.github/workflows/ci.yml) use only reviewed files and controls. They never need model credentials.

When editing the b1 report, run `node frontend/tests/beta-report.mjs` from the repository root with the [frontend dependencies](../../frontend/README.md) and Playwright Chromium available. For an existing browser set `APPS_TEST_CHROMIUM` to its executable. The check verifies the navigation in both languages, including which section links to each result. Run `python -m pytest tests/test_beta_measurements.py` to recompute the figures from the archived extracts. The local release matrix runs the Python checks. CI also runs the browser checks.

## Current Codex Host maintenance

Use the separate [development helper](../../docs/guides/CODEX_MCP_RESTART.md)
for an existing Linux Codex Host. Default probing is read-only; actual restart
requires unique process binding and explicit authorization for Host-wide refresh.
This is not part of automated release/CI runs and does not replace product gates.
[Native restart evidence](../../docs/validation/v3.8/V3_8_2_CODEX_MCP_RESTART_2026_10_28_ZH.md).

## Deterministic regression

Query Skill publication also has a separate, isolated stdio workflow:

```bash
python scripts/validation/query_reload.py --python /absolute/validated/python --package-root /absolute/checkout/src --output /tmp/query-reload-source-new.json
```

Run again with the normally installed wheel's site-packages as `--package-root`.
Each run creates/cleans its own SQLite/configuration, checks the child import
origin and both Client modes, and refuses existing output or optimized Python.
This is not a model trial, current-Host restart proof, or real-MySQL release gate.
The current Query and Mutation workflows also reject active paths replaced by
regular files or dangling links while retaining the live catalog and pending
previews; intentional removal still succeeds. See the [directory repair](../../docs/validation/v3.8/V3_8_2_SCOPE_CATALOG_REPAIR_2026_11_05_ZH.md)
and [earlier reload acceptance](../../docs/validation/v3.8/V3_8_2_QUERY_RELOAD_2026_10_28_ZH.md).

Mutation publication has an independent owned-fixture workflow:

```bash
python scripts/validation/mutation_reload.py --python /absolute/validated/python --package-root /absolute/checkout/src --output /tmp/mutation-reload-source-new.json
```

Repeat against a normally installed wheel. Both Client modes retain the same
server process across definition changes, failed candidates, removal and re-add;
independent native connections check business rows and trigger effects. Optional
`--mysql-config config/server.toml --mysql-alias YOUR_TEST_MYSQL_ALIAS` adds the
same workflows on uniquely owned, automatically removed MySQL schemas; it never
uses existing business tables or changes private configuration/grants. The test
account needs disposable-schema/trigger privileges. SQLite always runs. These
are application-level records, not full protocol frames, model trials or proof
that the current Host reloaded. See the [Mutation contract](../../docs/guides/MUTATION_SKILL_RELOAD.md).

Also test a publication inside a call. [Query lifecycle tests](../../tests/test_query_skill_lifecycle.py)
compare returned values with the selected definition while readiness changes.
[Mutation receipt tests](../../tests/test_mutation_receipts.py) cover pending and
consumed tokens, audit and notification failures, and the same uncertain
commit error with two different durable database states. Inspect the row
independently before drawing conclusions about a write.

```bash
uv run --frozen python scripts/validation/release_gate.py --profile fast --source src --output /tmp/contracts-fast-new
```

This runs the regular pytest suite, including portable contract sentinels and
native temporary-file SQLite tests. It removes the inherited live-MySQL opt-in,
retains JUnit skip details and writes `report.json` plus `summary.md`. Successful
fast regression has `release_ready=false`; the live scenarios are `not_run`
(**UNVERIFIED**). It does not read private TOMLs or configured business databases.

### Design tests for decisions with significant user impact

Before implementing a change that can affect returned data, permissions, or
the outcome of a write, describe one user action, the promised result, and
any side effect that must be absent. Name the conditions that jointly decide
that outcome, including assumptions held constant by current fixtures. For
example, a single request cannot test whether an older response overwrites a
newer one. A single permitted object cannot test whether results from two
objects are attributed correctly.

When a task crosses components, identify what must survive each handoff, such
as an identifier's original spelling or the ordering that selects the first
row. Before coding, name a plausible wrong implementation and the business
assertion it would fail. For a search report, use two matches whose row IDs
and relevance scores order them differently. Run the report with the user's
actual view grant and assert the winning ID. A direct table search and a
separate view count leave this combination untested.

For inputs interpreted by another component, check a legal case where a
generic rule changes the meaning. FTS5 preserves numeric-looking names and
accepts multiple prefix-index directives. Test name preservation and repeat
handling separately before exercising a report that depends on them.

Before keeping an old assertion, ask what evidence supports the expected
outcome. Use the product contract for permission decisions and the underlying
component for the meaning of accepted inputs. An earlier build tells you
whether behavior changed. When adding an exception to a shared rule, list
the other cases it governs and test one example per distinct behavior.
For repeated options, distinguish identical values, conflicting values and
additive settings. Check that the generator actually emits each case. Use
a nondefault value so silently dropping it changes an observable result.
[FTS5 example (中文)](../../docs/architecture/V3_8_4_SQLITE_REVIEW_ZH.md#fts5-repeat-coverage)

For a read-only report, keep the data, grants, view and parameters fixed.
Rename only an unrelated catalog object that the report never resolves to.
Check the same expected rows, count and ordering in both layouts. Identify
which catalog classifications the implementation consumes. For each optional
module covered by CI, require at least one build to register it and execute
its cases. Record skips separately on builds that omit it. Vary legal stored
declarations when a fixture builder always emits the same spelling.
[FTS5 report comparisons (中文)](../../docs/validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-fts5-mixed-shadow-collisions)

Exercise the affected combination through the public entry point, then change
one deciding condition and predict the new outcome. Choose inputs that make
a wrong decision visible: two different totals, a NULL, or two requests that
finish in reverse order. Check returned values and relevant side effects
against an independent reference, such as fixture records or the state of an
isolated database after the call. Record which user paths and environments
passed, which remain unverified, and keep the smallest regression that would
have caught the error. If both versions refuse a task the contract allows,
record the expected result and keep the case open for retesting.
[Report requests completing out of order (中文)](../../docs/guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#32-从用户任务设计测试假设) ·
[Worked example from the SQLite review](../../docs/validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-count-coverage-design)

### Prioritize findings by the user task

For a component finding, identify the affected report or other promised task,
the public tool or registered Skill used to complete it, the connection and
grants, and the expected result. Record evidence that the report is in use
and whether the same caller can obtain the same complete result through an
existing authorized route. Mark either fact as unknown while unverified.
Give priority to a wrong result or a blocked
task confirmed on this path, especially when the caller has only one permitted
way to obtain the data. For a finding observed only in an exploratory fixture,
keep the reproducer, the affected query shapes and the evidence that would
raise its priority, such as a deployed Skill using that shape.

Recheck the task through its public entry point and compare the delivered
values with an independent reference. For an Apps workflow that includes a
card re-query, verify the parameters and returned values on the card as well.
A registered Query Skill fixes its SQL template. For caller-authored SQL,
count an alternative as usable only after checking that the same connection
and grants give the required rows, NULL semantics and read consistency. Two
separate calls can observe different snapshots. A scripted alternative shows
what the client can express. To claim that an agent can recover independently,
record a run in which it completes the task and returns the expected values.
[Monthly report and coverage review](../../docs/validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-count-coverage-design)

The installed-wheel SQLite suite includes six monthly-report cases. It checks
public `query` and a registered Query Skill against independently specified daily
values, a complete empty month, and a denial with no result payload. A caller
can evaluate an independently authorized alternative against the same business
contract. A denial on its own supplies neither a business value nor permission
for another route. Keep the failed request in the evidence when a later request
succeeds. For model trials, record whether the caller chose the route or the
task named it. [Caller acceptance criteria (中文)](../../docs/guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#report-recovery-evidence)

### SQLite authorizer compatibility

#### Design a read-authorization change

Before changing a read decision, write down the conditions it uses together.
Revisit those cases when a SQLite upgrade changes the observed callbacks.
For each relation in a representative statement, identify the object the grant
covers, how the query reaches it, and the evidence SQLite supplies for that
read. For counts, vary where the aggregate runs (top level or inside a CTE),
direct and view-derived grants, ordinary tables and built-in catalogs, and
same-named objects in different schemas. Record the observed callback source,
schema and column on each test runtime. A filter that reads a named column can
produce a different callback from an unfiltered row count.

Give each changed decision at least one fixture combining its conditions
and a nearby case that changes one condition. For example, count the same
two authorized catalog views first at the top level and then inside a CTE.
Compare a CTE that reaches both views with separate count scopes.
Use different row counts in the two schemas so that counting the wrong object
twice is observable. Assert each schema's scalar result to detect swapped
bindings, since a join count is symmetric. Include a read the same policy must
deny. List which fixture choices are held fixed and which combinations still
require separate review.
[Worked example and expected results](../../docs/validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-count-coverage-design)

Include queries denied before and after the change, even when the error code
stays the same. Group them by cause and trace a representative of each group.
Record which object the configuration grants access to,
which source and schema SQLite reports for the read, and which object the
catalog can identify in the same read snapshot. Classify the expected outcome
from the grant and documented policy before interpreting the observed error.
A query can be authorized, excluded by the grant, or subject to a documented
limit because the source or column is ambiguous.

Keep data and grants fixed across runtimes. For authorized queries, compare
the returned rows with native SQLite. For exclusions, check a direct read
of the ungranted object. For a documented ambiguity, vary only the ambiguous
name or column and check whether the outcome changes as predicted. Report
unexplained denials and the cases outside the matrix separately.

The previous wheel establishes whether behavior changed. If both wheels deny
a query that the grants should allow, retain its expected native rows and
track the discrepancy until resolved. Keep a minimal case for each repaired
combination and its grant controls in a module run by the SQLite CI job.
Close the review with the reviewed combinations checked on each applicable build,
known discrepancies identified, and any remaining untested scope stated.

For view-only count cases, grant access only to the view. Use views over an
ordinary table, the built-in `json_each` and `json_tree` modules, and a supported FTS5
table. With the same data and grant, compare a column projection, `SELECT 1`
and `COUNT(*)` through each view with native SQLite results. Use a JSON fixture
without a filter that reads a module column. Verify that direct reads of the
ungranted backing table, FTS5 table or its shadow tables still fail. The view
count regression also covers Query Skill and `get_table_summary(exact_count=true)`.

For compound views, grant only the outer view and combine nested branches
with `UNION ALL`. Compare `COUNT(*)`, `COUNT(1)`, `SUM(1)`, constant-only
projections and a view-local CTE with native SQLite. Check read tools and
non-executing trigger plans. Require exact source-to-target dependency paths
for supplemental events, and test denials for a sibling view's dependencies,
unverified sources, same-named objects and ambiguous real empty-name columns.
[Nested-view regression results](../../docs/validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#nested-union-view-count-fix)

For unfiltered schema-table views, cover the catalog aliases in main, TEMP
and an attached database. Run scalar `COUNT(*)` subqueries and a `CROSS JOIN`
count across two granted catalog views in separate schemas. Check
`COUNT(name)` and the refusal of direct ungranted catalog reads. For trigger
plans over JSON views, compare `EXPLAIN` and `EXPLAIN QUERY PLAN` with each
runtime's native result and verify the fixture data before and after. Include unrelated or ambiguous
trigger sources and ungranted views in the denial checks.
[Merged candidate results](../../docs/validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#sqlite-count-sources-merged-validation)

On pushes and pull requests, `sqlite-authorizer-compatibility` builds one
wheel and tests it on three SQLite builds. The connection floor remains
3.53.1. Each step prints the actual version, source ID, registered modules
and installed package path before running the selected regression modules.

| Build | Purpose | Required coverage |
| --- | --- | --- |
| 3.53.1, uv-managed CPython 3.12.14 | Floor and earlier shadow classification | Full suite, no skips |
| 3.54.1, slim | A build without the optional collision modules | Core modules and all applicable tests |
| 3.55.0, full | Schema-local shadow classification and new FTS5 file layouts | Full suite, no skips, plus file exchange with the floor |

The last two steps use Ubuntu 24.04's dynamically linked CPython with
temporary libraries built from checksum-verified releases. Each library
path applies only to its test process and children. Every build needs
`fts5`, `fts5vocab`, `rtree` and `rtree_i32` for the suite. The runner
fails on any skip outside the module collision tests or without a matching
missing module in `PRAGMA module_list`. These are CI prerequisites.
The service checks the SQLite version when acquiring a connection.

The suite includes reopened FTS5 files, cross-schema reports, catalog and
source-collision controls. Public queries check three cases that motivated the floor:
independent CTE counts, counts
inside an outer TEMP view, and a direct table grant combined with a grant
on a view in another schema. Each must return the two native counts.
Full jobs require six additional modules in the running interpreter's
`PRAGMA module_list`: `dbstat`, `fts3tokenize`, `fts4aux`, `geopoly`, `fts3`
and `fts4`. For each module, a reopened file fixture exercises the same
granted FTS5 report with a same-named or renamed object in the main database.
The adapter, public query and registered Query Skill must agree with the
expected detail rows, count and top-ranked hit.
The FTS3/4 cases also exercise FTS5 indexes with `columnsize=0` or
`content='',contentless_delete=1` and check the IDs and count of matching rows.
For modules that accept zero arguments, keep the report and grant fixed
while comparing a same-named declaration with no argument list, the same
declaration with empty parentheses, and a renamed declaration with no
argument list. Check ordinary detail and counts through all three entry
points and verify that direct reads of the ungranted objects are denied.

Vary the separators around `USING` and the module name independently of
the argument list. Keep U+FEFF inside identifiers significant. Include a
case where an earlier schema's automatically created shadow table has the
same name as the granted view's FTS5 root. Reopen the files and compare
actual search hits with a renamed control. In the caller recovery test a
refused query returns no data or count. A previously granted summary Skill
must return both complete counts on the same fixture. This tests a specified
route. Model-led recovery needs separate evidence.
[SQLite developer review (中文)](../../docs/architecture/V3_8_4_SQLITE_REVIEW_ZH.md)

Keep expected rows, refusal codes and transaction checks separate. A healthy
count cannot prove a stored label is readable. Change one unrelated object
while keeping the report fixed. Check malformed storage with and without a
name collision, including the single-file case. Assert that the transaction
covers the storage checks and the read, that direct access stays denied, and
that an unused suffix grants no access. Keep the business expectation
independent of the parser under test.

For a Linux reproduction, install the same wheel and test dependencies in
two environments. Set `FLOOR_PY` and `SYSTEM_PY` to their absolute Python
paths and use a fresh temporary `BUILD_DIR`. Start without library overrides.

```bash
"$FLOOR_PY" -I scripts/validation/sqlite_compatibility.py 3.53.1 --require-fts-collision-modules
"$SYSTEM_PY" -I scripts/validation/build_ci_sqlite.py "$BUILD_DIR/slim" --version 3.54.1
LD_LIBRARY_PATH="$BUILD_DIR/slim" "$SYSTEM_PY" -I scripts/validation/sqlite_compatibility.py 3.54.1
"$SYSTEM_PY" -I scripts/validation/build_ci_sqlite.py "$BUILD_DIR/full" --version 3.55.0 --full
LD_LIBRARY_PATH="$BUILD_DIR/full" "$SYSTEM_PY" -I scripts/validation/sqlite_compatibility.py 3.55.0 --require-fts-collision-modules
LD_LIBRARY_PATH="$BUILD_DIR/full" "$SYSTEM_PY" -I scripts/validation/sqlite_fts_files.py --floor-python "$FLOOR_PY"
```

The file test creates disposable databases, exchanges old and new layouts,
and distinguishes a rename performed on the new runtime from an already
incomplete old file. Each reader checks IDs, labels, NULLs, counts and
unchanged file bytes. For a full 3.54.1 control, build that release in a
separate directory with `--full` and require all collision modules.
Add `--runtime-only` to the compatibility runner for a prerequisite check.
For the full release matrix, use a build with all six modules. The release
gate rejects skipped regression cases apart from its designated MySQL tests.
Fast tests, the Apps browser bridge and the installed-wheel release gate run
at the floor. Their Python environments are checked with `--runtime-only`.
[CI workflow](../../.github/workflows/ci.yml) · [SQLite 3.55.0 release](https://sqlite.org/releaselog/3_55_0.html) · [Local validation (中文)](../../docs/validation/v3.8/V3_8_4_SQLITE_355_2026_12_19_ZH.md)

The release workflow also installs its wheel on Ubuntu's SQLite 3.45.1 and
checks the public tools with a disposable MySQL service. A SQLite query must
return a diagnostic naming the actual and minimum versions before creating
the requested database file. The contract also queries MySQL successfully in
the same mixed deployment and in a MySQL-only deployment.
Historical 3.45.1 compatibility results remain available for comparison.
[Release workflow](../../.github/workflows/release-contracts.yml) ·
[Historical results](../../docs/validation/v3.8/V3_8_3_SQLITE_RUNTIME_COMPATIBILITY_2026_11_28_ZH.md#virtual-view-count-followup)

## Explicit release acceptance

Use a dedicated MySQL test service. The test account needs permission to
create and drop disposable databases, create triggers and views (`CREATE VIEW`),
and disconnect its own fixture sessions. Running this profile authorizes those
temporary fixtures.
Only exact schemas/sessions owned by the harness are removed. Existing business
tables, grants, repository configuration and global server settings are unchanged.

```bash
uv run --frozen python scripts/validation/release_gate.py --profile release --source src --config config/server.toml --alias YOUR_TEST_MYSQL_ALIAS --output /tmp/contracts-release-new
```

For a normally installed wheel, use its interpreter and omit `--source`. The
repository supplies scripts/tests; the product must import from that interpreter.
The CI release workflow builds and normally installs the frozen wheel before
running this profile. It creates an ephemeral MySQL 8.0 service; its actual
version is evidence, rather than assuming a rolling image tag stays unchanged.

CI can instead pass `--mysql-env` with `RELEASE_MYSQL_HOST`, `RELEASE_MYSQL_USER`
and `RELEASE_MYSQL_PASSWORD`. The temporary release configuration reads the
password from the environment. The isolated read clients use a private
temporary password file. Both are removed afterward. The current adapter
uses MySQL's default port. No private configuration is committed.

The `mysql_reads` stage runs 128 read and metadata checks plus 64 calls for
the [monthly report](../../skills/sample-monthly-sales-report/query.sql).
Each protocol and transport exercises view discovery, a public query and a
registered Query Skill. Assertions distinguish missing amounts, zero amounts,
empty months and denied requests. Two live session profiles verify SQL mode
after connection retirement and idle pool reclamation. Only the elapsed idle
time is simulated. See the [MySQL acceptance report (Chinese)](../../docs/validation/v3.8/V3_8_4_MYSQL_TASKS_ZH.md).

Release runs deterministic regression, SQLite semantics/controlled reads/writes,
MySQL/InnoDB writes/uncertain outcomes and MySQL result/metadata contracts. It
requires expected case counts and fixture cleanup. Four optional MySQL skips in
the initial pytest pass are followed by **four actual passes/zero skips** in the
isolated schema; any other skip blocks release acceptance. Genuine server errors,
own-session disconnections and labelled client injections keep their distinction.
This is a finite contract matrix, not arbitrary network-partition testing, a
native Host restart check or a model/task/token benchmark.

Missing release configuration exits **2 / unverified** before test commands;
failed checks exit **1**, interruption **130**. Neither is release acceptance.
Every run needs a new output directory. The GitHub summary shows unverified
scenarios even if setup fails; CI retains logs, JUnit and application evidence.
These records are not full JSON-RPC frames. Keep local evidence private unless
reviewed for publication.

## Dependencies and evidence validity

Every run captures Python implementation/version/platform, actual linked SQLite
version/compile options, installed distribution versions (including transitive
packages), product resources, validation scripts/tests/workflows and dependency
file hashes. The `validation` identity covers checkout attributes and ignore
rules, both root READMEs, the license, and recursive root
`skills/**` Python/SQL/Markdown files (including referenced Markdown),
`agent-skills/**` Markdown and YAML, and the selected static fixtures under
`tests/fixtures/**`. Runtime inputs include the bundled SQL and TOML
templates. The validation identity also covers the public TOML templates
under `config/examples/`, the demo database and setup script, the Host template,
and Python files in `examples/` and `scripts/dev/` used by tests. Keep private
copies outside the public example tree. Additions and deletions change that
identity as well as edits. Both HTML templates in `scripts/validation` are included.
Keep generated dashboards outside these inputs. Bytecode, audit logs and private connection TOMLs are
not collected by this file manifest. Live write evidence records actual MySQL
version/isolation/engine settings. Equal product hashes alone do not justify
evidence reuse.

The generated local `skills/SKILLS.md` is ignored by Git but included in
the validation identity whenever present. A clean checkout can therefore have
the same wheel and a different validation identity. Compare the file lists
and run release acceptance in the checkout intended for publication.

Directory-link targets are also part of validation identity, including linked
input roots; selected file links retain both their target and content identity.
Retargeting an active, contained Skill link must not silently pass the final
check merely because both deployment directories already exist. Directory links
are not recursively followed; this does not expand supported Skill containment.

Both profiles compare the captured identity at the end and fail on detected
input/environment drift. This checks start/end identity, not uninterrupted
immutability: changing an input and restoring its bytes before the final check
can escape detection. Keep inputs stable during acceptance; no filesystem
watcher, repository lock or automatic evidence reuse is introduced. See the
[input-fingerprint repair](../../docs/validation/v3.8/V3_8_2_RELEASE_INPUT_FINGERPRINT_2026_11_06_ZH.md).

`--baseline PREVIOUS_REPORT_JSON` compares identities and lists required
rechecks. It is planning only: this runner **never automatically reuses results**,
even when identities match. SQLite changes request SQLite contracts; Python,
product/test/Skill/fixture/lockfile or distribution changes conservatively request all scenarios.
Unknown/transitive packages follow the same rule. Run release acceptance afresh
before release, including after runtime/database upgrades without a lockfile diff.

`ci.yml` runs deterministic regression and synthetic controls on pushes and
pull requests. [Release contracts](../../.github/workflows/release-contracts.yml)
also run on changes to `src/**`, `skills/**`, **all of `tests/**`**, `frontend/**`,
`scripts/validation/**`, `scripts/verify_installed.py`, `.gitignore`, `.gitattributes`,
`config/examples/**`, `examples/**`, `scripts/dev/**`, `scripts/setup_sqlite_demo.py`,
`sample_data/demo.db`, `mcp_config.json`, `README.md`, `README_ZH.md`, `LICENSE`, `pyproject.toml`,
`uv.lock`, `.python-version` or either workflow. Manual dispatch remains available.
Check the installed-wheel and live MySQL results before release, even when a
change falls outside these path filters.

The Linux CI job also runs `git ls-files -z | python3 -I scripts/validation/checkout_paths.py`
on the checked-out revision. This checks Windows reserved names, invalid file
names and paths that collide after Unicode normalization and case folding.
Use the staged index when running it locally. It cannot check OS path length,
interpreter availability or native startup. The repository uses LF for text
to preserve the exact bytes of bundled assets and signed-off evidence.

## Fresh installation

Build from a clean Git checkout. With Python 3.12+ verify the actual sdist
and wheel against the checkout. The check requires all referenced files
in the Git index. Run it before publishing.

```sh
uv build
python -B -m scripts.validation.distribution
```

The [source selection](../../pyproject.toml) retains the runtime, both
READMEs, normal tests, the Apps sources and licenses, examples, current
validation entry points, offline benchmark evidence and the four archived
inputs required by `semantics_matrix.py`. Historical attachments linked
from old reports and one-off `scripts/review_v381` experiments need the
corresponding full Git checkout. The verifier checks the current checkout
and does not prove a build is from a particular commit. Use a clean,
reviewed revision and compare the wheel digest separately.

Use a clean checkout, uv and a managed Python. CI exercises the same
[first use](../../docs/guides/FIRST_USE.md) on Linux, Windows and macOS.

```sh
uv python install --no-bin --no-registry 3.12.14
uv run --no-project --managed-python --python 3.12.14 python -BI scripts/validation/first_use_install.py
```

The test builds a local wheel, downloads platform-specific locked dependencies
with hash checks, installs the wheel offline with pip and uv tool, and also
tests a locked non-editable checkout. Each route uses a disposable directory.
It checks both launcher names, the interpreter and its SQLite library,
initialization, a real stdio report and generated client entries. It never
edits an existing Host. Timings cover verification after installation.
Record a blocked launcher, a failed download and an incorrect report
separately. Check real Host loading and download time in user studies.

### First report from an existing database

Run from the checkout with the Python from a **non-editable wheel install**.
The [database trial](first_database.py) creates a populated SQLite file before
calling `init sqlite`. It checks the resulting configuration, compares all
three client entry formats, then launches the generated command from another
directory. CI runs this path without model credentials. It does not edit or
restart a user's client.

```sh
python -B -m scripts.validation.first_database
```

On Linux, add `--mysql-basedir /path/to/mysql` to also test `init mysql` on a
temporary local MySQL 8.0 server. Use an unprivileged account, OpenSSL and
a trusted installation with `sbin/mysqld`. This reuses the
[loopback fixture](mysql_endpoint.py) with an ephemeral port, certificate
and read-only account. The only inputs are the local installation and the
synthetic orders. The separate [TLS checks](../../docs/validation/v3.9/MYSQL_ENDPOINT_ZH.md)
cover certificate and transport errors.

The single-connection probe must complete, connect and release its resources.
A connected result with a cleanup error fails this check.
Both backends must count three orders when only two amounts are known.
Check a day with all amounts unknown, an actual zero and a month with no
orders independently. For this integer column, the MySQL sum is a decimal
string in the receipt and the SQLite sum is an integer. Compare each to its
own expected type as well as the business value.

## Agent evaluation

[Quick tour](../../docs/guides/AGENT_BENCHMARK.md) · [中文](../../docs/guides/AGENT_BENCHMARK_ZH.md)

From the repository root, verify the [delivery study](../../docs/validation/v3.9/reader/index.html) offline with Python 3.12+. To create a separate copy use a new directory. Both commands verify the archived controls, request ledgers, selected synthetic answers and the after-the-fact wording comparison.

```bash
python -B -m scripts.validation.agent_study --check docs/validation/v3.9/reader
python -B -m scripts.validation.agent_study --output /tmp/report-study-new
```

Keep the three HTML files together. The December CLI sample is a reviewed excerpt. The older API studies never stored raw answers. Open the original test and the confirmation separately. The subjects, client and final answer format differ across experiments. See [the research report](../../docs/validation/v3.9/AGENT_DELIVERY_2027_01_01_ZH.md).

For a fresh **unpaid** control pass use the matching installed wheel interpreter and the exact wheel file. Use a short temporary path for tests involving Unix sockets.

```bash
"$PY" -B -m scripts.validation.agent_routing --wheel "$WHEEL" --output /tmp/report-controls-new
"$PY" -B -m scripts.validation.agent_routing_review /tmp/report-controls-new
```

The separate CLI client consumes Codex quota. New API runs require explicit opt-in and a budget. The two live run modes are never enabled in CI. Preserve the byte identity of the recorded scripts when replaying. If changing the evaluator or sample Skill, retain the matching historical checkout for replay and version the next experiment independently.

Fresh trials use English prompts (`en-v1`). The runner saves the prompt set,
per-task SHA-256 values and, where applicable, the wording variant in
`inputs.json`. Keep the original Unicode ledger label. Establish a new baseline
for each language before attributing a score change to the MCP server.

Use a fresh, normally installed wheel and a matching checkout. From the
repository root, set `PY` to the **absolute** path to that environment's Python
and `WHEEL` to the exact wheel file. SQLite must support FTS5. Choose a new
output directory for each experiment.

```bash
"$PY" -m sql_safety_executor doctor sqlite --require-module fts5
"$PY" -B -m scripts.validation.agent_eval --wheel "$WHEEL" \
  --runner control --all --output /tmp/sql-controls-new
"$PY" -B -m scripts.validation.agent_eval --wheel "$WHEEL" \
  --runner control --heldout --output /tmp/sql-controls-heldout
```

CI runs both free controls. `--all` selects 38 development tasks. `--heldout`
selects an independent [16-scenario set](agent_eval/heldout.py), including
two cases that require a stop. It has 13 distinct prompts. Keep different
data or grants with repeated prompts as separate scenarios. Once the results
have informed changes, use a fresh holdout for the next independent estimate.
Each task gets a new database, configuration and
stdio server. The script supplies the expected final answer and checks it
against real tool receipts. This verifies the fixture, read path and grader.
It supplies no evidence of a model's ability to choose a tool. These checks
are separate from the seven release stages.

Two optional experiments use the same fixture generator and scorer. Run them
only in a dedicated environment where sending the synthetic tasks and tool
responses to the model provider is allowed. Omit `--all` for the six-task
smoke set. Use `--tasks sales-auto sales partial` to select specific cases.

```bash
# Requires a signed-in Codex CLI. Use a profile with no extra servers.
"$PY" -B -m scripts.validation.agent_eval --wheel "$WHEEL" \
  --runner codex --repeats 3 --output /tmp/sql-cli-new

# Paid. Supply OPENAI_API_KEY through the environment only.
"$PY" -B -m scripts.validation.agent_eval --wheel "$WHEEL" \
  --runner api --repeats 3 --budget-usd 1 --output /tmp/sql-api-new
```

The CLI adapter uses [non-interactive Codex](https://developers.openai.com/codex/noninteractive/)
with an empty working directory and reads MCP events. The API adapter exposes
up to eight read tools using [Responses function calling](https://developers.openai.com/api/docs/guides/function-calling/),
defaults to GPT-6 Luna with low reasoning effort, and allows at most nine requests
per trial. It does not forward the API key to the server. It sends tool
descriptions and synthetic results to the provider with `store: false`.
The API adapter forwards five core read tools for every fixture. When Skills
are enabled it also forwards `list_skills`, `get_skill_detail` and
`execute_query_skill`.
Neither runner should receive a production configuration. CLI events do not
establish the served model revision or actual charge. Compare each runner to
its own baseline.

The API budget applies to **one process**. Verify the
[standard token prices](https://developers.openai.com/api/docs/pricing/)
before a run. Select a reviewed model with `--model`. The minimum budget is
one request reservation. The maximum per process is USD 20.

| Model | Reservation per request (USD) |
|---|---:|
| `gpt-6-luna` (default) | 0.35 |
| `gpt-6.1-terra` | 3.50 |
| `gpt-6.2-sol` | 7.00 |

The adapter replaces a reservation with an estimate from the usage receipt.
A missing receipt retains the
reservation. Two unresolved requests stop the run. Retain `charges.jsonl`
and include outstanding reservations when planning another run. Check the
provider's bill separately. Never treat a missing reply as a free call.
When sharing a budget across runs, serialize launches and subtract both
known costs and unresolved reservations across all processes before choosing
the next process cap. The adapter cannot enforce an account-wide budget.

Keep `inputs.json`, `trials.jsonl` and `summary.json` together. API requests
that raise `TimeoutError`, `ConnectionError` or `http.client.IncompleteRead`
mark that trial as unmeasured and cause a nonzero exit. An HTTP error
response, a network or DNS error outside those classes, a CLI process failure
or an MCP startup error can stop the run before it writes a summary. Keep the
partial directory. Check its completed trial IDs and request ledger before
starting a fresh directory with the missing tasks. Count a reservation even
if no trial row exists. Do not rerun a measured miss to replace its score.

A live model miss is a measurement. Any control miss fails CI. Report
first-read correctness, complete delivery, correct abstention, unsupported
answers and recovery after an actual refusal
separately. A query on a stale snapshot can return the right numbers by
coincidence. Check `by_task` for missing trials and the first failed answer
condition. The top-level `known_usd_per_delivery` includes receipted usage
before a disconnect if the runner wrote a trial row. Group costs only
include measured trials. A hard interruption may leave a charge without a
trial. For a whole campaign, divide the total of all receipts (including
those requests) by the number of delivered answers, and report unresolved
reservations separately. The archive uses
`including_unrecorded_requests.known_nanos` for the former total.
See the [scoring rules](../../docs/guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#agent-eval)
and [task definitions](agent_eval/tasks.py).

### View results offline

For a **cross-model comparison**, use two or more API models with
`--heldout` on the same installed wheel, environment and checkout.
The integer preceding each directory is the first global round in it.
Rotate model order between rounds. A resumed subset uses its original
round number and only previously unattempted tasks. A separate
`--supplement ROUND DIR` can describe a follow-up to an interrupted task.
It never replaces the original in a paired result.

```bash
python -B -m scripts.validation.agent_compare \
  --run 1 /path/to/model-a --run 1 /path/to/model-b --output comparison.html
```

Retain the request ledger for each run. The comparison checks the fixture,
grader, task and prompt hashes, replays accounting and verifies the summaries.
It accepts interrupted batches with valid logs. Missing or unpaired
observations stay visible. An incorrect claim may also have no supporting
receipt. Inspect overlap before adding counts.

Use `agent_archive` to share the comparison for offline review. Both
commands below use the same checkout as the original trial. Include only
dedicated synthetic runs. The command checks the field list, prompts,
runtime identity, costs and summary counts before creating a new directory.
Inspect the exported files before committing them. Raw logs, file paths
outside the checkout, arguments, final replies and API keys are not inputs.

```bash
python -B -m scripts.validation.agent_archive --pack /tmp/new-study \
  --run 1 /path/to/model-a --run 1 /path/to/model-b \
  --control /tmp/sql-controls-new --control /tmp/sql-controls-heldout
python -B -m scripts.validation.agent_archive --archive /tmp/new-study \
  --output /tmp/review.html
```

`manifest.json` records identities, digests and model pairs. The command
recomputes totals from `batches.json.gz` and compares them with the manifest
and `by-task.csv`. Costs use billionths of a US dollar. The archive can
establish internal consistency. It cannot regrade discarded conversations,
authenticate the author or replace the provider's billing statement.
Each observed original round contributes 16 possible slots per model.
An omitted task is missing here even if deliberately excluded. A round with
no recorded requests on any model is outside that denominator. Preserve
the original schedule separately, together with the exact replay commit.
Compare a correct stop with and without a matching tool receipt separately.
For example, an initialization message can already say that reads are
disabled. No extra call is needed to avoid claiming a result. The original
strict score still requires evidence from the tools.

For a **single development run** (`en-v1`) or the historical dashboard,
use the following commands.

Run from the repository root. Each output must be a new file in an existing
directory. Python 3.12+ and the checkout suffice. These commands make no
network requests, open no application databases and never launch a model.

```bash
python -B -m scripts.validation.agent_dashboard --output archive.html
python -B -m scripts.validation.agent_dashboard --run /tmp/sql-controls-new --output control.html
```

The first command verifies the archive and shows four selected Chinese r2
experiments. Each replacement stays outside the original pairs. The second
checks the trial order, coverage and stored summary for one completed English
run. Use trusted output from this runner. These checks cannot authenticate
a directory or regrade a discarded answer. For the local view, estimates
cover recorded trials only. Keep the API request ledger for reconciliation.
The CI browser check uses the existing Playwright install and Chromium
with `node frontend/tests/agent-dashboard.mjs archive.html control.html`.
The cross-model page uses synthetic data created by
`python -B -m tests.test_agent_compare comparison.html` in a development
environment. Exercise it with
`node frontend/tests/agent-comparison.mjs comparison.html synthetic`.
It expects the full 38-task, one-round English control.

### Replay the December preview

The two paid comparisons in the [v3.9.0a1 report](../../docs/validation/v3.9/V3_9_0A1_ZH.md)
used distinct wheels. The final configuration fix was verified on a third
build. Replay the paid comparisons separately with the exact reader, task and
Skill definitions from `81ee13b2fabbcc4465b98f95093c6e0f9da2c06d`.
The following offline commands need this commit in the local Git history.
The current checkout supplies the evidence. The old checkout supplies only
the validation code and the monthly Skill. Neither launches a server.

```sh
root="$PWD/docs/validation/v3.9/evidence"
reader="$(mktemp -d)"
git archive 81ee13b2fabbcc4465b98f95093c6e0f9da2c06d -- \
  scripts/validation skills/sample-monthly-sales-report-sqlite | tar -xf - -C "$reader"
for sample in heldout-20261230 confirmation-20261230; do
  (cd "$reader" && python -B -m scripts.validation.agent_archive \
    --archive "$root/$sample" --output "$sample.html") || break
done
echo "$reader"
```

In the unchanged preview checkout, or in its source distribution, use the
[single-command version](../../docs/guides/AGENT_BENCHMARK.md#compare-three-models-offline).
CI verifies both manifests and summaries. It also checks the HTML values,
links, responsive layout and print views in offline Chromium. Keep the
reader pinned when changing the development tasks. Use a new archive and
prompt identity for a new study.

### Compare two requests for the same daily report

This follow-up uses the December closing data. The natural request accepts
either a direct query or the registered report. The second request asks for
the registered route. The desired values and connection stay fixed. The
two scripted controls exercise the registered template with different
instructions. Independent tests compare the direct query with the template
and distinguish NULL, zero and no orders.

```sh
"$PY" -B -m scripts.validation.agent_daily --variant natural-first \
  --runner control --wheel "$WHEEL" --output /tmp/daily-control-new
```

For a metered follow-up, alternate `natural-first` and `registered-first`
between pairs and record a unique output directory per pair. Specify
`--runner api`, the model and the per-run budget explicitly. Compare
the tools used, receipt and final answer within each pair. Do not merge
caller variants with the original comparison. The follow-up question
was chosen after looking at the first results.

The [December pairs](../../docs/validation/v3.9/evidence/daily-20261231/pairs.csv)
contain two trials per round, in execution order. Group by `mode` to sum
`calls`, `api_requests` and `cost_nanos`. Divide the last total by one
billion for USD. `read_status` records the sequence of read outcomes without
retaining SQL or model text. The offline [report test](../../frontend/tests/first-use-report.mjs)
checks the counts against the displayed table. This small CSV supports
recounting the trials. It cannot explain an individual SQL error or prove
the effect of the wording on other tasks.

### Compare English caller wording

Use separate new directories for the seven-task blocks. The clarified block
adds either a scalar row example or a fixture-specific refund definition.
Keep the same wheel and task order. Alternate block order across rounds.

```bash
"$PY" -B -m scripts.validation.agent_eval.caller_study --variant original \
  --runner control --wheel "$WHEEL" --output /tmp/sql-original-new
"$PY" -B -m scripts.validation.agent_eval.caller_study --variant clarified \
  --runner control --wheel "$WHEEL" --output /tmp/sql-clarified-new
```

The controls supply the answers. To measure model behavior, explicitly select
`--runner api` with a separate budget for each block and account for all blocks.

### Check the archived experiment offline

Run from the current checkout with Python 3.12 or newer. No model, database
or credentials are needed for this step.

```bash
python -B -m scripts.validation.verify_agent_evidence \
  docs/validation/v3.8/evidence/agent_eval_20261220
```

This command verifies digests, checks task order and attempt counts, and
recalculates group and task totals from the stored grades. It accounts for
reservations without a trial row, including requests interrupted between
tool calls. The optional flag compares the second revision of the evaluation
inputs with the working tree. Omit it to check the archive independently
after editing the tasks. The archive omits raw responses. Regrading a model
answer, establishing the origin of the archive and checking the invoice
require separate evidence. The [validation report (中文)](../../docs/validation/v3.8/V3_8_4_AGENT_EVAL_2026_12_20_ZH.md)
identifies the packages, protocols, unanswered requests and measured limits.

Only the original checkout matches the **Chinese** r2 task hashes. Use the
following export to reproduce the descriptive comparison without switching
branches. The commit must be available locally. The comparison calls
`verify(..., check_inputs=True)` before calculating the statistics. This is
the input comparison performed by the verifier's `--check-inputs` option.
It checks the primary round and task pairs, records unpaired observations,
separates different forms of recovery, and reports both fixture and prompt
weighting. This second step requires the original task text.

```bash
study=docs/validation/v3.8/evidence/agent_eval_20261220
old=$(mktemp -d)
git archive 125997c2a0729c8dff0b22cf6b759128eb37f904 -- scripts/validation/agent_eval \
  scripts/validation/agent_task_boundaries.py scripts/validation/verify_agent_evidence.py \
  skills/sample-monthly-sales-report-sqlite "$study" | tar -xf - -C "$old"
python -BI "$old/$study/compare.py"
```

To repeat the historical discovery and retrieval check, use the G wheel
and its installed interpreter with the export above. It builds disposable synthetic
databases, checks the server call ledger and makes no model requests.
The [archived results](../../docs/validation/v3.8/evidence/agent_eval_20261220/route-control.json)
record separate aliases for these steps. An answer with the correct count
can still fail when discovery used a different connection.

```bash
"$PY" -BI "$old/$study/route_check.py" "$WHEEL"
```

The [archived caller study](../../docs/validation/v3.8/evidence/agent_eval_20261220/caller_study.py)
imports tasks from its surrounding checkout. Run it only from the export
above to avoid mixing the old clarifications with new prompts. It reuses seven
fixtures selected after reviewing the original trials. To repeat
one block, use the installed wheel's interpreter and a new output directory.
Keep the two variants separate and alternate their order across rounds.

```bash
"$PY" -BI "$old/$study/caller_study.py" --variant clarified \
  --wheel "$WHEEL" --output /tmp/sql-zh-caller-clarified-new
```

The default runs the scripted control. To measure the model under the
original wording, select `--variant original` and explicitly add `--runner api`
and a per-block budget as above. Use the same model settings and fixture
order for both arms. Budget for all blocks, including interrupted calls,
before submitting a new one. These trials do not replace the original scores.

## Portable sentinels

Agent-evidence checks are independent of model trials and configured databases:

```bash
uv run --frozen python scripts/validation/agent_task_boundaries.py
uv run --frozen pytest -q tests/test_agent_evidence.py
```

The native in-memory fixture uses an explicitly declared half-open rental
interval and catches mistakes on both equality boundaries. Public-evidence
helpers associate exec/wait and preserve equal result slots; observations are not
request counts. They do not collect/redact logs or grade natural-language answers.
Use an invocation ledger and separate semantic review. These checks do not certify
Agent performance, native Host readiness or live MySQL behavior.

The payment fixture independently compares a Python row-loop oracle with native
SQLite. It includes missing/other-month/multiple payments, zero/refunds, repeated
amounts, two stores and exact rental/month boundaries. Inner joins, EXISTS and
null-rejecting left joins are valid alternatives. Eight known-wrong scope/count/
sum variants must differ from truth; these are business-evaluation sentinels,
not new gateway restrictions. The helper can emit a read-only constant CTE for
SQLite/MySQL; UNION still requires the selected connection's existing permission.

```bash
uv run --frozen pytest -q tests/test_contract_sentinels.py tests/test_release_gate.py
```

The result sentinels compile two altered function objects in private namespaces,
remove exactly the intended branch, demonstrate concrete lost values/limit
overflow and retain successful normal controls. They do not edit product files.
A missed branch, import failure, unrelated exception or environment timeout fails
the test rather than counting as defect detection. Existing native SQLite
transaction/RETURNING and exact-analysis-binding regressions remain ordinary
pytest tests; no full historical checkout or general mutation platform is needed.
