# Contract validation entry points

Use a Python interpreter that loads SQLite 3.53.1 or later for the SQLite
contracts. From the checkout, select it with `uv sync --frozen --group dev --python /path/to/python`.
The entry points and portable tests below do not need `local_archive`,
historical commits or a developer's absolute directory.
Historical reports remain evidence for their original inputs, not current runs.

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

The configured test account must permit creating/dropping disposable databases,
triggers and disconnecting its own fixture sessions. Running this profile
explicitly authorizes those temporary fixtures; use a dedicated test service.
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
and `RELEASE_MYSQL_PASSWORD`. This generates temporary TOMLs, references the
password by environment variable and removes the files afterward. The current
adapter uses MySQL's default port. No private configuration is committed.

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
file hashes. The existing `validation` identity also includes recursive root
`skills/**` Python/SQL/Markdown files (including referenced Markdown) and static
`tests/fixtures/**` SQL/Markdown inputs. Additions and deletions change that
identity as well as edits. Bytecode, audit logs and private connection TOMLs are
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

`.github/workflows/ci.yml` runs deterministic regression on pushes/PRs.
For both `push` and `pull_request`, B37 adds `src/**` and `skills/**` triggers to
`.github/workflows/release-contracts.yml`, so source and Skill/demo definition
changes trigger the existing normally installed-wheel release gate: deterministic
regression, SQLite contracts and explicit live MySQL/InnoDB/result/metadata
contracts. Existing dependency/validation triggers and manual dispatch remain,
including `pyproject.toml`, `uv.lock`, `.python-version`, both CI workflows,
`scripts/validation/**`, `tests/test_contract_sentinels.py` and
`tests/test_release_gate.py`. The input-fingerprint follow-up also adds
`tests/fixtures/**` to both events. Changes to `tests/test_fts_*.py`,
`tests/test_sqlite_*.py` or `tests/test_external_read_review_v382.py` also
trigger full release validation on both events. The gate tests assert these paths. A trigger
is not a passing gate, and fast regression is not live acceptance. A PR outside
these paths can still require release acceptance. Repository branch protection/
release approval remains the maintainer's responsibility.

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
