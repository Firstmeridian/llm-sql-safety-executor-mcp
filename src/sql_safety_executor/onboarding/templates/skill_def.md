---
name: sample-monthly-sales-report-sqlite
version: "1.0"
description: >
  SQLite monthly sales by order date, one row per active day in date order.
  Order count includes refunds, zero amounts and missing amounts.
  Revenue sums signed known amounts. Average order value excludes missing amounts
  and rounds to two decimals. For a day with no known amounts, revenue is 0 and the average is null.
type: query
source: query.sql
risk: low
idempotent: true
databases: [sqlite]
connection_ids: [demo]
category: reporting
ui:
  title: Daily sales summary
  metric_note: Each order counts, including refunds. The average excludes missing amounts. With no known amounts, revenue is 0 and the average is null.
  empty_note: No orders were returned for the requested month.
  chart: {type: line, x: date, y: revenue}
params:
  year:
    type: int
    required: true
    min: 1
    max: 9999
  month:
    type: int
    required: true
    min: 1
    max: 12
---
For each day with orders, count every order. Average only known amounts.
When all amounts are NULL, the report returns zero revenue and a NULL average.
An empty month returns no rows.
