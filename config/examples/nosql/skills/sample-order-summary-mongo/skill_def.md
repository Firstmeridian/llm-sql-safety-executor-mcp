---
name: sample-order-summary-mongo
version: "1.0"
description: >
  Look up one order summary in MongoDB by its unique business order_id.
triggers:
  - order status
  - order summary
# MongoDB/Redis Skills are always read-only Query Skills.
type: query
# Reviewed read specification (YAML), not a query language.
source: read.yaml
risk: low
idempotent: true
# Exactly one NoSQL database type.
databases: [mongodb]
# Optional alias scope; every call still needs an explicit connection_id.
# connection_ids: [orders_mongo]
profiles: [demo]
# Exactly one required str/int parameter; read.yaml bounds string length.
params:
  order_id:
    type: str
    required: true
    description: "Business order id, for example ORD-1001"
category: orders
---

## Usage

```
execute_query_skill("sample-order-summary-mongo", {"order_id": "ORD-1001"}, "orders_mongo")
```

## Output

Zero or one row with order_id, status and updated_at. `matched=false` means
no document matched at read time. More than one matching document fails with
`nosql_duplicate_match`; the declared lookup field should have a unique index.
