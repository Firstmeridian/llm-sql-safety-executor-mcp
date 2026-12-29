---
name: sample-monthly-sales-report-sqlite
version: "1.0"
description: Daily order counts, revenue and average order value for one calendar month in the demo database.
type: query
source: query.sql
risk: low
idempotent: true
databases: [sqlite]
connection_ids: [demo]
category: reporting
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
