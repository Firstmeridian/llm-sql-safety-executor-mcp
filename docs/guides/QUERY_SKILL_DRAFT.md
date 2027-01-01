# Review a monthly Query Skill draft

[中文](QUERY_SKILL_DRAFT_ZH.md) · [Local checker](../../scripts/validation/query_draft.py) · [Tests](../../tests/test_query_draft.py)

Use this exercise to review a change to the packaged SQLite sales report. A developer or local coding agent edits **two files in a new directory**. The checker creates its own temporary demo for each run. It accepts no deployment configuration, credentials, database path or Python Skill.

## Make one reviewable change

Run from a trusted repository checkout with the project dependencies installed and a supported SQLite runtime. Use a new directory under an existing parent, outside any deployed Skill directory. The checker uses the same templates as `init demo`. You do not need an existing demo.

```bash
PYTHONPATH=src python -m scripts.validation.query_draft start --dir monthly-draft
PYTHONPATH=src python -m scripts.validation.query_draft check --dir monthly-draft
```

The first check should return `success: true` and an empty `changed_files` list. Existing directories, including empty ones, are never reused by `start`.

1. In `monthly-draft/skill_def.md`, change `version: "1.0"` to `version: "1.1"`. Update the description to explain that orders without a known amount still count.
2. In `monthly-draft/query.sql`, replace `COUNT(*) AS order_count` with `COUNT(id) AS order_count`. Every order in this demo has a primary key. The updated expression should count every order, including those with a NULL amount.
3. Review the patch and run the checks again.

```bash
PYTHONPATH=src python -m scripts.validation.query_draft diff --dir monthly-draft
PYTHONPATH=src python -m scripts.validation.query_draft check --dir monthly-draft
```

`diff` prints the local source changes, including SQL. Keep sensitive data out of the draft. Match each changed file's two SHA-256 values in the diff headers to `sha256` in the JSON check result. If they differ, repeat the review. A successful check exits with 0. A failed check exits with 1 and reports an `error_code` and, when relevant, a `period`.

**Try a failed revision.** Change the count to `COUNT(total_amount)`. The original January rows still look right, but the checker should return `rows` for `2026-12`. The first day has four orders and only three known amounts. Restore `COUNT(id)`, inspect the diff and check again.

## What the checker verifies

The directory must contain exactly `skill_def.md` and `query.sql`, each a regular UTF-8 file of at most 8 KiB. Links and extra files are rejected. Keep the demo's Skill name, Query type, `query.sql` source, scope and parameter definitions. Only the description, version, Markdown body and SQL are editable in this exercise. Use one flat SELECT over `orders` with `:year` and `:month`. Joins, subqueries and CTEs are outside this example.

Each check copies the two files into a fresh demo, adds synthetic orders, and invokes the application's `execute_query_skill` handler with its normal policy and parameter validation. It compares ordered rows and all four columns, then checks that the database bytes are unchanged. Required integer inputs have ranges 1–9999 for year and 1–12 for month. Eight invalid calls cover missing, extra, out-of-range and malformed inputs.

| Period | Rows | Expected behavior |
|---|---:|---|
| January 2026 | 5 | Original daily counts, revenue and averages |
| February 2026 | 0 | Successful empty month |
| December 2026 | 4 | The first day has count 4, revenue 50 and average 16.67. The 9th has two NULL amounts, zero revenue and a NULL average. The 15th has a known zero. The 31st has a negative amount. |
| January 2027 | 1 | The first order of the new year belongs only to January |
| February 2028 | 1 | Leap day is included |

The fixture mixes date-only values with timestamps, including midnight. The result columns in order are `date`, `order_count` (integer), `revenue`, `avg_order_value`. Check `columns` for alias, order or count-type mistakes. For `parameter_contract` or `sql_parameters`, compare both the declaration and the SQL placeholders. For `report_contract`, restore the original scope. For `truncated`, check the date filter and grouping.

The temporary deployment limits replies to five rows and 2,048 result characters. Truncated replies fail. SQLite has a 16 KiB length limit and a one-second query budget enforced through its progress handler. These controls are for local review of trusted drafts. They do not provide an operating-system sandbox or a wall-clock deadline for the whole process.

## Hand off for review

You can give a local coding agent this instruction.

> Create a new monthly draft, clarify the treatment of NULL amounts, and keep all existing grants and parameters. Show the two-file diff, per-file hashes, checked months and any failed case. Stop before deployment. Do not change an existing Skill or Host configuration.

The checker runs locally without an MCP server or a model. The demo disables publication, and the checker never calls reload or enables writes. `published` stays false and `running_host` stays unverified. A separate reviewer still needs to check the intended database's columns, date format, time zone, business rules, permissions and workload. If approved, use the [controlled publication process](QUERY_SKILL_RELOAD.md) for the intended instance and verify the report in the actual consuming Host. Keep the previous version available for rollback.
