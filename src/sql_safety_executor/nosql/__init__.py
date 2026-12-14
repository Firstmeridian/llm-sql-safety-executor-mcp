"""Fixed, reviewed MongoDB/Redis read Skills; never a generic NoSQL query API.

Only ``specs`` and ``models`` are imported by configuration and catalog code.
Driver modules (PyMongo, redis-py) are imported lazily on first execution.
"""

NOSQL_DB_TYPES = frozenset({"mongodb", "redis"})

# Shared reviewed-name syntax (configuration and Skill specifications).
MONGO_COLLECTION_PATTERN = r"^[A-Za-z_][A-Za-z0-9_-]{0,119}$"
MONGO_DATABASE_PATTERN = r"^[A-Za-z0-9_-]{1,63}$"
REDIS_PREFIX_PATTERN = r"^[A-Za-z0-9_][A-Za-z0-9_:.-]{0,127}$"
