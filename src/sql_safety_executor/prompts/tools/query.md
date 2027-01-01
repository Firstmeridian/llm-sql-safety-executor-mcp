Execute one read-only SQL statement on the selected connection.

This is the primary tool for free-form read-only SQL. Use metadata tools
for schema discovery and reviewed Query Skills for defined workflows.
Submit a SELECT, DESCRIBE, or non-ANALYZE EXPLAIN. Use list_tables()
and describe_table() instead of raw SHOW statements.

Returns rows on success. Every statement is checked against connection
policy. On failure, check success=false, error_code, error and any hint.
Stay on the same connection and within its grants and approval rules.

Examples:
    query("SELECT COUNT(*) AS total FROM orders")
    query("SELECT id, name FROM products ORDER BY id LIMIT 10")
