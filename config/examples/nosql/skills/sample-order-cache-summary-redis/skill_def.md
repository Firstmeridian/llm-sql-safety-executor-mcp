---
name: sample-order-cache-summary-redis
version: "1.0"
description: >
  Read a cached order summary hash from Redis. Values may be stale.
triggers:
  - cached order status
type: query
source: read.yaml
risk: low
idempotent: true
databases: [redis]
profiles: [demo]
params:
  order_id:
    type: str
    required: true
    description: "Business order id; letters, digits, '_' and '-' only"
category: orders
---

## Usage

```
execute_query_skill("sample-order-cache-summary-redis", {"order_id": "ORD-1001"}, "orders_cache")
```

## Output

One HMGET on `order:summary:<order_id>`. `cache_hit=false` means no declared
field was cached; it does not prove the order is absent. A hash missing only
some declared fields fails with `nosql_partial_cache_entry`.
