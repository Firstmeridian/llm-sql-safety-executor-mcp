---
# Stable public identifier; it must match this Skill directory name.
name: sample-monthly-sales-report
# Skill implementation version, independent from the server release version.
version: "1.0"
# Short catalog description shown to Agents and operators.
description: >
  MySQL monthly sales by order date, one row per active day in date order.
  Order count includes refunds, zero amounts and missing amounts.
  Revenue sums signed known amounts. Average order value excludes missing amounts
  and rounds to two decimals. For a day with no known amounts, both revenue and the average are null.
# Natural-language discovery hints; they do not grant execution permission.
triggers:
  - monthly sales
  - revenue report
  - sales summary
  - monthly revenue
# Execution kind: query Skills use a reviewed SQL template and never write.
type: query
# Execution file relative to this directory; paths and suffixes are validated.
source: query.sql
# Review classification shown in discovery metadata.
risk: low
# Repeating the same query does not change database state.
idempotent: true
# Compatible database types. This is separate from connection alias scope.
databases: [mysql]
# Optional deployment scope (aliases, not DB types or permissions). Omit it to
# let callers choose any otherwise-authorized compatible connection.
# connection_ids: [trade_analysis_mysql, sales_reporting_mysql]
# Operational tags used by skills.policy.exclude_profiles and catalog filtering.
profiles: [demo]
# Strict input schema; undeclared params and invalid values are rejected.
params:
  # Calendar year used by the reviewed SQL template.
  year:
    # Coerce and validate the value as an integer.
    type: int
    # The caller must supply this parameter.
    required: true
    # Human-readable parameter guidance shown in Skill metadata.
    description: "Year (e.g. 2026)"
  # Calendar month used by the reviewed SQL template.
  month:
    # Coerce and validate the value as an integer.
    type: int
    # The caller must supply this parameter.
    required: true
    # Inclusive lower bound.
    min: 1
    # Inclusive upper bound.
    max: 12
    # Human-readable parameter guidance shown in Skill metadata.
    description: "Month (1-12)"
# Catalog grouping only; it is not an authorization boundary.
category: reporting
ui:
  title: Daily sales summary
  metric_note: Each order counts, including refunds. The average excludes missing amounts. With no known amounts, both revenue and the average are null.
  empty_note: No orders were returned for the requested month.
  chart: {type: line, x: date, y: revenue}
# Related catalog entries for navigation; this does not invoke them.
related_skills:
  - sample-monthly-sales-report-sqlite
---

## Usage

```
execute_query_skill("sample-monthly-sales-report", {"year": 2026, "month": 1})
```

## Output Format

Returns daily summary rows: date, order_count, revenue, avg_order_value

## Notes

- Data is sorted by date in ascending order
- revenue and avg_order_value are in the database's native currency unit
- This query uses MySQL functions (YEAR, MONTH). For SQLite, use a
  different skill or modify the SQL template accordingly.
