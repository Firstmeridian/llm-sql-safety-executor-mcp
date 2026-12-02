"""MongoDB/Redis read-only Query Skills: isolation, authorization order and result shape.

Unit tests use fake driver clients. Live checks run only when
NOSQL_TEST_MONGO_URI / NOSQL_TEST_REDIS_HOST point at disposable servers.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import pytest
import yaml
from bson import Decimal128, ObjectId, encode
from fastmcp import Client

from sql_safety_executor import create_server, load_config
from sql_safety_executor.config import ConfigError
from sql_safety_executor.config.loader import explain_config
from sql_safety_executor.nosql import mongodb_reader, redis_reader
from sql_safety_executor.nosql.registry import NoSQLRegistry
from sql_safety_executor.skills.catalog import SkillCatalog
from tests.test_v38_config import bundle as bundle  # noqa: F401

MONGO_SPEC = {
    "operation": "find_unique", "collection": "orders",
    "match": {"field": "order_id", "param": "order_id", "max_length": 16},
    "projection": ["order_id", "status"],
}
REDIS_SPEC = {
    "operation": "hmget",
    "key": {"prefix": "order:summary:", "param": "order_id", "max_length": 16},
    "fields": ["status", "total"],
}
STR_PARAM = {"order_id": {"type": "str", "required": True}}


def write_nosql_skill(root, name, db_type, spec, *, params=STR_PARAM, **extra):
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    declaration = {"name": name, "type": "query", "source": "read.yaml", "risk": "low",
                   "databases": [db_type], "params": params, **extra}
    (directory / "skill_def.md").write_text("---\n" + yaml.safe_dump(declaration) + "---\n", encoding="utf-8")
    (directory / "read.yaml").write_text(yaml.safe_dump(spec), encoding="utf-8")


class FakeCursor:
    def __init__(self, documents, error=None):
        self.documents, self.error, self.closed = documents, error, False

    def __iter__(self):
        if self.error is not None:
            raise self.error
        return iter(self.documents)

    def close(self):
        self.closed = True


class FakeMongo:
    def __init__(self, documents=(), error=None):
        self.documents, self.error, self.calls, self.cursors = list(documents), error, [], []

    def get_database(self, name):
        self.database = name
        return self

    def get_collection(self, name, codec_options=None):
        self.collection = name
        return self

    def find(self, filter, projection, **options):
        from bson.raw_bson import RawBSONDocument

        self.calls.append((filter, projection, options))
        cursor = FakeCursor([RawBSONDocument(encode(d)) for d in self.documents], self.error)
        self.cursors.append(cursor)
        return cursor

    def close(self):
        pass


class FakeRedis:
    def __init__(self, values=None, error=None):
        self.values, self.error, self.calls = values, error, []

    def hmget(self, key, fields):
        self.calls.append((key, list(fields)))
        if self.error is not None:
            raise self.error
        return list(self.values) if self.values is not None else [None] * len(fields)

    def close(self):
        pass


@pytest.fixture
def deployment(bundle, tmp_path):  # noqa: F811
    main, connections, skills, save = bundle
    root = tmp_path / "nosql-skills"
    write_nosql_skill(root, "mongo-order", "mongodb", MONGO_SPEC)
    write_nosql_skill(root, "redis-order", "redis", REDIS_SPEC)
    write_nosql_skill(root, "mongo-secret", "mongodb", {**MONGO_SPEC, "collection": "secrets"})
    write_nosql_skill(root, "mongo-scoped", "mongodb", MONGO_SPEC, connection_ids=["other_mongo"])
    skills["skills"]["directory"] = str(root)
    skills["skills"]["audit"]["queries"] = True
    connections["nosql_connections"] = {
        "orders_mongo": {"type": "mongodb",
                         "mongodb": {"uri": {"value": "mongodb://reader:topsecret@db.invalid/"},
                                     "database": "shop"},
                         "read": {"collections": ["orders"]}, "limits": {"max_value_bytes": 200}},
        "orders_cache": {"type": "redis", "redis": {"host": "cache.invalid"},
                         "read": {"key_prefixes": ["order:summary:"]}, "limits": {"max_value_bytes": 8}},
    }
    server = create_server(load_config(save(use_skills=True)))
    runtime = server.gateway_runtime
    clients: dict = {}
    created: list[str] = []

    class Swappable:  # the registry caches one client; tests swap the fake behind it
        def __init__(self, alias):
            self.alias = alias

        def __getattr__(self, name):
            return getattr(clients[self.alias], name)

    def factory(config):
        created.append(config.connection_id)
        return Swappable(config.connection_id)

    runtime.nosql = NoSQLRegistry(runtime.config.nosql_connections, client_factory=factory)
    try:
        yield server, clients, created, tmp_path
    finally:
        runtime.close()


async def call(server, name, arguments):
    async with Client(server) as client:
        result = await client.call_tool(name, arguments, raise_on_error=False)
    if result.is_error and not result.structured_content:
        return None, result.content[0].text
    return result.structured_content, result.meta


async def run_skill(server, skill, order_id, connection_id):
    args = {"skill_name": skill, "params": {"order_id": order_id}}
    if connection_id is not None:
        args["connection_id"] = connection_id
    return await call(server, "execute_query_skill", args)


async def test_mongo_unique_lookup_sends_one_bounded_find(deployment):
    server, clients, _, _ = deployment
    clients["orders_mongo"] = mongo = FakeMongo([{"order_id": "A1", "status": "paid"}])
    payload, meta = await run_skill(server, "mongo-order", "A1", "orders_mongo")
    assert payload["data"] == [{"order_id": "A1", "status": "paid"}] and payload["matched"] is True
    assert meta["db_type"] == "mongodb" and meta["connection_id"] == "orders_mongo"
    assert mongo.calls == [({"order_id": "A1"}, {"order_id": 1, "status": 1, "_id": 0},
                            {"limit": 2, "batch_size": 2})]
    assert (mongo.database, mongo.collection) == ("shop", "orders")
    assert all(cursor.closed for cursor in mongo.cursors)


async def test_mongo_no_match_is_not_absence_proof(deployment):
    server, clients, _, _ = deployment
    clients["orders_mongo"] = FakeMongo([])
    payload, _ = await run_skill(server, "mongo-order", "A1", "orders_mongo")
    assert payload["success"] and payload["matched"] is False and payload["data"] == []
    assert "not" in payload["note"] and "proof" in payload["note"]


@pytest.mark.parametrize("documents,code", [
    ([{"order_id": "A1", "status": "x"}] * 2, "nosql_duplicate_match"),
    ([{"order_id": "A1", "status": "x", "extra": 1}], "nosql_unexpected_field"),
    ([{"order_id": "A1"}], "nosql_field_missing"),
    ([{"order_id": "A1", "status": ObjectId()}], "nosql_unsupported_value"),
    ([{"order_id": "A1", "status": {"nested": 1}}], "nosql_unsupported_value"),
    ([{"order_id": "A1", "status": "x" * 300}], "nosql_value_too_large"),
])
async def test_mongo_data_failures_return_nothing(deployment, documents, code):
    server, clients, _, _ = deployment
    clients["orders_mongo"] = mongo = FakeMongo(documents)
    payload, _ = await run_skill(server, "mongo-order", "A1", "orders_mongo")
    assert payload["success"] is False and payload["error_code"] == code
    assert payload["failure_category"] == "data" and "data" not in payload
    assert all(cursor.closed for cursor in mongo.cursors)


async def test_mongo_scalar_conversions(deployment):
    server, clients, _, _ = deployment
    when = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    for status, expected in [(when, "2026-01-02T03:04:05Z"), (Decimal128("12.50"), "12.50"),
                             ((1 << 63) - 1, {"$type": "integer", "value": str((1 << 63) - 1)}),
                             (None, None), (True, True)]:
        clients["orders_mongo"] = FakeMongo([{"order_id": "A1", "status": status}])
        payload, _ = await run_skill(server, "mongo-order", "A1", "orders_mongo")
        assert payload["data"][0]["status"] == expected, status


@pytest.mark.parametrize("error_factory,code,category", [
    (lambda e: e.ExecutionTimeout("slow", 50), "nosql_timeout", "execution"),
    (lambda e: e.ServerSelectionTimeoutError("down"), "nosql_timeout", "execution"),
    (lambda e: e.OperationFailure("denied", 13), "nosql_permission_denied", "execution"),
    (lambda e: e.AutoReconnect("reset"), "nosql_connection_failed", "execution"),
    (lambda e: e.OperationFailure("bad hint", 2), "nosql_query_failed", "execution"),
])
async def test_mongo_driver_errors_are_mapped_without_retry(deployment, error_factory, code, category):
    from pymongo import errors

    server, clients, _, _ = deployment
    clients["orders_mongo"] = mongo = FakeMongo(error=error_factory(errors))
    payload, _ = await run_skill(server, "mongo-order", "A1", "orders_mongo")
    assert (payload["error_code"], payload["failure_category"]) == (code, category)
    assert len(mongo.calls) == 1 and "No automatic retry" in payload["hint"]


async def test_redis_hit_reads_one_server_built_key(deployment):
    server, clients, _, _ = deployment
    clients["orders_cache"] = cache = FakeRedis([b"paid", b"12.50"])
    payload, _ = await run_skill(server, "redis-order", "A-1_x", "orders_cache")
    assert payload["data"] == [{"status": "paid", "total": "12.50"}]
    assert payload["cache_hit"] is True and payload["data_source"] == "cache" and "stale" in payload["source_note"]
    assert cache.calls == [("order:summary:A-1_x", ["status", "total"])]


@pytest.mark.parametrize("values,code", [
    ([b"paid", None], "nosql_partial_cache_entry"),
    ([b"paid", b"\xff"], "nosql_unsupported_value"),
    ([b"paid", b"123456789"], "nosql_value_too_large"),
    ([b"paid"], "nosql_unexpected_reply"),
])
async def test_redis_data_failures_return_nothing(deployment, values, code):
    server, clients, _, _ = deployment
    clients["orders_cache"] = FakeRedis(values)
    payload, _ = await run_skill(server, "redis-order", "A1", "orders_cache")
    assert payload["success"] is False and payload["error_code"] == code and "data" not in payload


async def test_exact_budgets_are_accepted(deployment):
    server, clients, _, _ = deployment
    clients["orders_cache"] = FakeRedis([b"12345678", "é".encode() * 4])
    payload, _ = await run_skill(server, "redis-order", "A" * 16, "orders_cache")
    assert payload["data"] == [{"status": "12345678", "total": "éééé"}]
    document = {"order_id": "A1", "status": ""}
    document["status"] = "x" * (200 - len(encode(document)))
    assert len(encode(document)) == 200
    clients["orders_mongo"] = FakeMongo([document])
    payload, _ = await run_skill(server, "mongo-order", "A1", "orders_mongo")
    assert payload["matched"] is True
    document["status"] += "x"
    clients["orders_mongo"] = FakeMongo([document])
    payload, _ = await run_skill(server, "mongo-order", "A1", "orders_mongo")
    assert payload["error_code"] == "nosql_value_too_large"


async def test_redis_miss_and_empty_string(deployment):
    server, clients, _, _ = deployment
    clients["orders_cache"] = FakeRedis(None)
    payload, _ = await run_skill(server, "redis-order", "A1", "orders_cache")
    assert payload["cache_hit"] is False and payload["data"] == [] and "does not" in payload["note"]
    clients["orders_cache"] = FakeRedis([b"", b""])
    payload, _ = await run_skill(server, "redis-order", "A2", "orders_cache")
    assert payload["cache_hit"] is True and payload["data"] == [{"status": "", "total": ""}]


@pytest.mark.parametrize("error_factory,code", [
    (lambda e: e.TimeoutError(), "nosql_timeout"),
    (lambda e: e.ConnectionError(), "nosql_connection_failed"),
    (lambda e: e.NoPermissionError("NOPERM"), "nosql_permission_denied"),
    (lambda e: e.AuthenticationError(), "nosql_permission_denied"),
    (lambda e: e.ResponseError("WRONGTYPE Operation against a key"), "nosql_wrong_key_type"),
])
async def test_redis_driver_errors(deployment, error_factory, code):
    from redis import exceptions

    server, clients, _, _ = deployment
    clients["orders_cache"] = cache = FakeRedis(error=error_factory(exceptions))
    payload, _ = await run_skill(server, "redis-order", "A1", "orders_cache")
    assert payload["error_code"] == code and len(cache.calls) == 1


@pytest.mark.parametrize("skill,value,connection_id,message", [
    ("mongo-order", "A1", None, "explicit MongoDB/Redis connection_id"),
    ("mongo-order", "A1", "demo", "not compatible"),
    ("mongo-order", "A1", "orders_cache", "not compatible"),
    ("mongo-order", "A1", "missing", "Unknown connection_id"),
    ("mongo-scoped", "A1", "orders_mongo", "connection_ids"),
    ("mongo-order", {"$ne": 1}, "orders_mongo", "JSON string"),
    ("mongo-order", 7, "orders_mongo", "JSON string"),
    ("mongo-order", "A" * 17, "orders_mongo", "max_length"),
    ("mongo-order", "A\x00", "orders_mongo", "NUL"),
    ("redis-order", "a:b", "orders_cache", "ASCII letters"),
    ("redis-order", "*", "orders_cache", "ASCII letters"),
])
async def test_rejections_happen_before_any_client_exists(deployment, skill, value, connection_id, message):
    server, _, created, _ = deployment
    payload, error = await run_skill(server, skill, value, connection_id)
    assert payload is None and message in error
    assert created == []


async def test_missing_optional_driver_is_reported(deployment):
    server, _, _, _ = deployment

    def missing(config):
        raise ImportError("No module named 'redis'")

    server.gateway_runtime.nosql = NoSQLRegistry(server.gateway_runtime.config.nosql_connections, missing)
    payload, _ = await run_skill(server, "redis-order", "A1", "orders_cache")
    assert payload["error_code"] == "nosql_driver_not_installed" and "[redis]" in payload["hint"]


async def test_connection_read_policy_denies_before_client_creation(deployment):
    server, _, created, tmp_path = deployment
    payload, _ = await run_skill(server, "mongo-secret", "A1", "orders_mongo")
    assert payload["error_code"] == "collection_access_denied"
    assert payload["failure_category"] == "authorization" and created == []
    audit = (tmp_path / "audit.jsonl").read_text(encoding="utf-8")
    assert "collection_access_denied" in audit and "topsecret" not in audit


async def test_sql_paths_never_resolve_nosql_aliases(deployment):
    server, _, created, _ = deployment
    for tool, args in [
        ("query", {"sql": "SELECT 1", "connection_id": "orders_mongo"}),
        ("list_tables", {"connection_id": "orders_cache"}),
        ("check_connection", {"connection_id": "orders_mongo"}),
    ]:
        payload, error = await call(server, tool, args)
        assert payload is None and "SQL tools cannot use it" in error, tool
    assert created == []


async def test_discovery_on_nosql_and_sql_targets(deployment):
    server, _, created, _ = deployment
    payload, meta = await call(server, "list_skills", {"connection_id": "orders_mongo", "available_only": False})
    states = {s["name"]: s["executable"] for s in payload["skills"]}
    assert states == {"mongo-order": True, "mongo-scoped": False, "mongo-secret": False, "redis-order": False}
    assert payload["current_database_type"] == "mongodb" and meta["connection_id"] == "orders_mongo"
    payload, _ = await call(server, "list_skills", {"connection_id": "demo"})
    assert payload["skills"] == [] and payload["unavailable_skills"] == 4
    payload, _ = await call(server, "get_skill_detail", {"skill_name": "redis-order", "connection_id": "orders_cache"})
    assert payload["skill"]["executable"] and "explicit MongoDB/Redis connection_id" in payload["usage_hint"]
    payload, _ = await call(server, "list_connections", {})
    assert [c["connection_id"] for c in payload["connections"]] == ["demo"]
    assert {c["connection_id"]: c["db_type"] for c in payload["nosql_connections"]} == {
        "orders_cache": "redis", "orders_mongo": "mongodb"}
    assert "topsecret" not in json.dumps(payload) and "invalid" not in json.dumps(payload)
    assert created == []


@pytest.mark.parametrize("entry,code", [
    ({"type": "mongodb", "redis": {"host": "h"}}, "mongodb_settings_required_redis_forbidden"),
    ({"type": "redis", "redis": {"host": "h"}, "read": {"collections": ["orders"]}}, "collections_require_mongodb"),
    ({"type": "mongodb", "mongodb": {"uri": {"env": "X"}, "database": "d"},
      "read": {"collections": ["system.users"]}}, "invalid_collection_name"),
    ({"type": "redis", "redis": {"host": "h"}, "read": {"key_prefixes": ["*"]}}, "invalid_key_prefix"),
    ({"type": "redis", "redis": {"host": "h"}, "eval": True}, None),
])
def test_nosql_connection_config_is_strict(bundle, entry, code):  # noqa: F811
    _, connections, _, save = bundle
    connections["nosql_connections"] = {"cache": entry}
    with pytest.raises(ConfigError) as info:
        load_config(save())
    if code is not None:
        assert code in str(info.value)


def test_nosql_alias_cannot_shadow_sql_alias_and_secrets_are_redacted(bundle):  # noqa: F811
    _, connections, _, save = bundle
    connections["nosql_connections"] = {"demo": {"type": "redis", "redis": {"host": "h"}}}
    with pytest.raises(ConfigError, match="nosql_alias_conflicts_with_sql_connection"):
        load_config(save())
    connections["nosql_connections"] = {"docs": {"type": "mongodb", "mongodb": {
        "uri": {"value": "mongodb://u:topsecret@h/"}, "database": "d"}}}
    explained = json.dumps(explain_config(load_config(save())), default=str)
    assert "topsecret" not in explained and "nosql_connections.docs.mongodb.uri" in explained


@pytest.mark.parametrize("change", [
    {"type": "mutation"},
    {"databases": ["mongodb", "redis"]},
    {"tables": ["orders"]},
    {"params": {"a": {"type": "str", "required": True}, "b": {"type": "str", "required": True}}},
    {"params": {"order_id": {"type": "str", "required": False}}},
    {"params": {"order_id": {"type": "float", "required": True}}},
    {"spec": {**MONGO_SPEC, "filter": {"$where": "1"}}},
    {"spec": {**MONGO_SPEC, "match": {"field": "order_id", "param": "order_id"}}},
    {"spec": {**MONGO_SPEC, "match": {**MONGO_SPEC["match"], "param": "other"}}},
    {"spec": {**MONGO_SPEC, "projection": ["$where"]}},
    {"spec": {**MONGO_SPEC, "operation": "aggregate"}},
])
def test_catalog_rejects_unreviewable_nosql_skills(tmp_path, change):
    change = dict(change)
    spec = change.pop("spec", MONGO_SPEC)
    write_nosql_skill(tmp_path, "candidate", "mongodb", spec, **change)
    assert SkillCatalog().discover(tmp_path) == {}


def test_driver_options_disable_retries_and_bound_time():
    from sql_safety_executor.nosql.models import NoSQLConfig
    from pydantic import SecretStr

    config = NoSQLConfig(connection_id="c", db_type="redis", query_timeout_seconds=2,
                         connect_timeout_seconds=3, max_value_bytes=10, redis_host="h",
                         redis_password=SecretStr("pw"), mongodb_uri=SecretStr("mongodb://h/"),
                         mongodb_database="d")
    mongo = mongodb_reader.client_options(config)
    assert (mongo["retryReads"], mongo["retryWrites"], mongo["timeoutMS"], mongo["connect"]) == (False, False, 2000, False)
    redis_options = redis_reader.client_options(config)
    assert redis_options["retry"].get_retries() == 0 and redis_options["retry_on_error"] == []
    assert redis_options["socket_timeout"] == 2 and redis_options["socket_connect_timeout"] == 3


LIVE_MONGO = os.environ.get("NOSQL_TEST_MONGO_URI")
LIVE_REDIS = os.environ.get("NOSQL_TEST_REDIS_HOST")


@pytest.fixture
def live(bundle, tmp_path):  # noqa: F811
    main, connections, skills, save = bundle
    root = tmp_path / "nosql-skills"
    write_nosql_skill(root, "mongo-order", "mongodb", MONGO_SPEC)
    write_nosql_skill(root, "redis-order", "redis", REDIS_SPEC)
    skills["skills"]["directory"] = str(root)
    connections["nosql_connections"] = {}
    if LIVE_MONGO:
        connections["nosql_connections"]["live_mongo"] = {
            "type": "mongodb", "mongodb": {"uri": {"value": LIVE_MONGO}, "database": "nosql_skill_test"},
            "read": {"collections": ["orders"]}}
    if LIVE_REDIS:
        connections["nosql_connections"]["live_redis"] = {
            "type": "redis", "redis": {"host": LIVE_REDIS, "db": 15},
            "read": {"key_prefixes": ["order:summary:"]}}
    server = create_server(load_config(save(use_skills=True)))
    try:
        yield server
    finally:
        server.gateway_runtime.close()


@pytest.mark.skipif(not LIVE_MONGO, reason="set NOSQL_TEST_MONGO_URI to a disposable MongoDB")
async def test_live_mongo_sends_exactly_one_find(live):
    from pymongo import MongoClient, monitoring

    assert LIVE_MONGO is not None
    admin = MongoClient(LIVE_MONGO)
    orders = admin["nosql_skill_test"]["orders"]
    orders.drop()
    orders.create_index("order_id", unique=True)
    orders.insert_one({"order_id": "A1", "status": "paid", "secret": "s"})
    commands: list[str] = []

    class Listener(monitoring.CommandListener):
        def started(self, event):
            if event.database_name == "nosql_skill_test":
                commands.append(event.command_name)

        def succeeded(self, event):
            pass

        def failed(self, event):
            pass

    monitoring.register(Listener())
    try:
        payload, _ = await run_skill(live, "mongo-order", "A1", "live_mongo")
        assert payload["data"] == [{"order_id": "A1", "status": "paid"}]
        assert commands == ["find"]
    finally:
        orders.drop()
        admin.close()


@pytest.mark.skipif(not LIVE_REDIS, reason="set NOSQL_TEST_REDIS_HOST to a disposable Redis")
async def test_live_redis_sends_exactly_one_hmget(live):
    import redis

    admin = redis.Redis(host=LIVE_REDIS, db=15)
    admin.flushdb()
    admin.hset("order:summary:A1", mapping={"status": "paid", "total": "1"})
    admin.config_resetstat()
    try:
        payload, _ = await run_skill(live, "redis-order", "A1", "live_redis")
        assert payload["data"] == [{"status": "paid", "total": "1"}]
        stats = admin.info("commandstats")
        assert stats["cmdstat_hmget"]["calls"] == 1
        assert not any(name.startswith(("cmdstat_scan", "cmdstat_keys", "cmdstat_hgetall")) for name in stats)
    finally:
        admin.flushdb()
        admin.close()
