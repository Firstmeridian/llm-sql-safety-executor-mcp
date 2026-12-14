"""Strict file schemas. No environment sources or implicit configuration search."""

from typing import Literal, LiteralString, get_origin

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_core import PydanticCustomError

from sql_safety_executor.nosql import (
    MONGO_COLLECTION_PATTERN,
    MONGO_DATABASE_PATTERN,
    REDIS_PREFIX_PATTERN,
)


def _config_error(code: LiteralString) -> PydanticCustomError:
    """Use only static, program-defined codes; never interpolate config values.

    The loader reports error types instead of validation messages/inputs, so
    semantic failures must carry their safe reason in the type as well.
    """
    return PydanticCustomError(code, code)


class Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, hide_input_in_errors=True
    )

    @field_validator("*", mode="before")
    @classmethod
    def arrays_to_tuples(cls, value, info):
        if get_origin(
            cls.model_fields[info.field_name].annotation
        ) is tuple and isinstance(value, list):
            return tuple(value)
        return value


class SecretSource(Model):
    value: SecretStr | None = Field(default=None, repr=False)
    env: str | None = Field(default=None, min_length=1)
    file: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def one_source(self):
        if sum(v is not None for v in (self.value, self.env, self.file)) != 1:
            raise _config_error("exactly_one_secret_source_required")
        return self


class Timeouts(Model):
    query_seconds: int = Field(default=30, ge=1)
    connect_seconds: int = Field(default=10, ge=1)


class ConnectionTimeouts(Model):
    query_seconds: int | None = Field(default=None, ge=1)
    connect_seconds: int | None = Field(default=None, ge=1)


class ConnectionLifecycle(Model):
    idle_reclaim_enabled: bool = False
    idle_timeout_seconds: int = Field(default=1200, ge=1)


class Defaults(Model):
    timeouts: Timeouts = Timeouts()


class Files(Model):
    connections: str = Field(min_length=1)
    skills: str | None = Field(default=None, min_length=1)


class Server(Model):
    default_connection: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    tool_timeout_seconds: float = Field(default=120, ge=0, allow_inf_nan=False)


class Tools(Model):
    schema_enabled: bool = Field(default=True, alias="schema")
    table_summary: bool = False
    large_table_threshold: int = Field(default=1000, ge=0)


class Limits(Model):
    result_rows: int = Field(default=100, ge=0)
    result_chars: int = Field(default=16000, ge=0)
    sql_chars: int = Field(default=20000, ge=0)
    schema_tables: int = Field(default=50, ge=0)
    overview_tables: int = Field(default=100, ge=0)

    @field_validator("result_chars")
    @classmethod
    def result_array_fits(cls, value: int) -> int:
        if value == 1:
            raise _config_error("result_chars_requires_zero_or_at_least_two")
        return value


class Telemetry(Model):
    enabled: bool = False
    path: str = "../logs/tool_calls.jsonl"
    sample_rate: float = Field(default=1.0, ge=0, le=1, allow_inf_nan=False)


class Logging(Model):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    path: str | None = None


class Observability(Model):
    telemetry: Telemetry = Telemetry()
    logging: Logging = Logging()


class Apps(Model):
    enabled: bool = False


class ServerFile(Model):
    schema_version: Literal[1]
    files: Files
    server: Server
    tools: Tools = Tools()
    limits: Limits = Limits()
    defaults: Defaults = Defaults()
    observability: Observability = Observability()
    apps: Apps = Apps()


class RelationGrant(Model):
    name: str = Field(min_length=1)
    schema_name: str | None = Field(default=None, min_length=1, alias="schema")

    @model_validator(mode="after")
    def components(self):
        if "\x00" in self.name or self.schema_name is not None and "\x00" in self.schema_name:
            raise _config_error("invalid_relation_component")
        return self


class ReadPolicy(Model):
    mode: Literal["deny", "allowlist", "all"] = "deny"
    tables: tuple[str, ...] = ()
    relations: tuple[RelationGrant, ...] = ()
    allow_union: bool = False

    @model_validator(mode="after")
    def table_scope(self):
        if (self.tables or self.relations) and self.mode != "allowlist":
            raise _config_error("tables_require_allowlist_mode")
        if any(not t.strip() or "*" in t for t in self.tables):
            raise _config_error("explicit_table_names_required")
        if self.allow_union and (
            self.mode == "deny" or self.mode == "allowlist" and not (self.tables or self.relations)
        ):
            raise _config_error("union_requires_explicit_table_scope")
        return self


class ConnectionMutation(Model):
    enabled: bool = False
    skills: tuple[str, ...] = ()

    @field_validator("skills")
    @classmethod
    def skill_names(cls, value):
        import re

        if any(
            v != "*" and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", v) for v in value
        ):
            raise _config_error("invalid_skill_name")
        return value


class SQLite(Model):
    path: str = Field(min_length=1)
    progress_handler_interval: int = Field(default=100, ge=1)


class MySQL(Model):
    host: str = Field(min_length=1)
    user: str = Field(min_length=1)
    database: str = Field(min_length=1)
    password: SecretSource
    sql_mode: tuple[str, ...] | None = None

    @field_validator("sql_mode", mode="before")
    @classmethod
    def mode_array(cls, value):
        return tuple(value) if isinstance(value, list) else value

    @field_validator("sql_mode")
    @classmethod
    def mode_names(cls, value):
        import re
        if value is not None and any(not re.fullmatch(r"[A-Za-z_]+", name) for name in value):
            raise _config_error("invalid_sql_mode")
        if value is not None and any(name.upper() in {"ANSI", "TRADITIONAL", "DB2", "MAXDB", "MSSQL", "MYSQL323", "MYSQL40", "ORACLE", "POSTGRESQL"} for name in value):
            raise _config_error("sql_mode_requires_expanded_individual_modes")
        return value


class Connection(Model):
    type: Literal["mysql", "sqlite"]
    mysql: MySQL | None = None
    sqlite: SQLite | None = None
    read: ReadPolicy = ReadPolicy()
    mutation: ConnectionMutation = ConnectionMutation()
    timeouts: ConnectionTimeouts = ConnectionTimeouts()
    lifecycle: ConnectionLifecycle = ConnectionLifecycle()

    @model_validator(mode="after")
    def backend(self):
        if self.type == "mysql" and (self.mysql is None or self.sqlite is not None):
            raise _config_error("mysql_settings_required_sqlite_forbidden")
        if self.type == "sqlite" and (self.sqlite is None or self.mysql is not None):
            raise _config_error("sqlite_settings_required_mysql_forbidden")
        if self.lifecycle.idle_reclaim_enabled and self.type != "mysql":
            raise _config_error("idle_reclaim_requires_mysql")
        return self


class MongoDB(Model):
    uri: SecretSource
    database: str = Field(pattern=MONGO_DATABASE_PATTERN)


class Redis(Model):
    host: str = Field(min_length=1)
    port: int = Field(default=6379, ge=1, le=65535)
    db: int = Field(default=0, ge=0)
    username: str | None = Field(default=None, min_length=1)
    password: SecretSource | None = None
    tls: bool = False


class NoSQLRead(Model):
    # Explicit allowlists; empty means every Skill read is denied.
    collections: tuple[str, ...] = ()
    key_prefixes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def names(self):
        import re

        if any(not re.fullmatch(MONGO_COLLECTION_PATTERN, v) or v.startswith("system")
               for v in self.collections):
            raise _config_error("invalid_collection_name")
        if any(not re.fullmatch(REDIS_PREFIX_PATTERN, v) for v in self.key_prefixes):
            raise _config_error("invalid_key_prefix")
        return self


class NoSQLLimits(Model):
    # Data budget for one fetched document (MongoDB) or one hash value (Redis).
    max_value_bytes: int = Field(default=16384, ge=1, le=16 * 1024 * 1024)


class NoSQLConnection(Model):
    type: Literal["mongodb", "redis"]
    mongodb: MongoDB | None = None
    redis: Redis | None = None
    read: NoSQLRead = NoSQLRead()
    limits: NoSQLLimits = NoSQLLimits()
    timeouts: ConnectionTimeouts = ConnectionTimeouts()

    @model_validator(mode="after")
    def backend(self):
        if self.type == "mongodb" and (self.mongodb is None or self.redis is not None):
            raise _config_error("mongodb_settings_required_redis_forbidden")
        if self.type == "redis" and (self.redis is None or self.mongodb is not None):
            raise _config_error("redis_settings_required_mongodb_forbidden")
        if self.type == "mongodb" and self.read.key_prefixes:
            raise _config_error("key_prefixes_require_redis")
        if self.type == "redis" and self.read.collections:
            raise _config_error("collections_require_mongodb")
        return self


def _canonical_aliases(value) -> bool:
    import re

    return all(re.fullmatch(r"[a-z][a-z0-9_]{0,63}", k) for k in value)


class ConnectionsFile(Model):
    schema_version: Literal[1]
    connections: dict[str, Connection]
    # Separate namespace: SQL tools never resolve these aliases.
    nosql_connections: dict[str, NoSQLConnection] = Field(default_factory=dict)

    @field_validator("connections")
    @classmethod
    def aliases(cls, value):
        if not value or not _canonical_aliases(value):
            raise _config_error("nonempty_canonical_connection_aliases_required")
        return value

    @field_validator("nosql_connections")
    @classmethod
    def nosql_aliases(cls, value):
        if not _canonical_aliases(value):
            raise _config_error("canonical_connection_aliases_required")
        return value

    @model_validator(mode="after")
    def distinct_aliases(self):
        if set(self.connections) & set(self.nosql_connections):
            raise _config_error("nosql_alias_conflicts_with_sql_connection")
        return self


class Discovery(Model):
    default_detail: Literal["compact", "summary", "full"] = "summary"
    available_only: bool = True


class Readiness(Model):
    check_schema: bool = True


class SkillPolicy(Model):
    exclude_profiles: tuple[str, ...] = ()

    @field_validator("exclude_profiles")
    @classmethod
    def normalize_profiles(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        # Run after strict string validation. Empty policy is allowed; empty
        # entries are configuration mistakes, not a silent exclusion bypass.
        normalized = tuple(profile.strip().lower() for profile in value)
        if any(not profile for profile in normalized):
            raise _config_error("nonempty_profile_name_required")
        return tuple(dict.fromkeys(normalized))


class Preview(Model):
    ttl_seconds: int = Field(default=300, ge=1, le=86400)
    max_entries: int = Field(default=10000, ge=1, le=100000)


class MRTR(Model):
    enabled: bool = False


class Mutation(Model):
    enabled: bool = False
    allowed_connections: tuple[str, ...] = ()
    preview: Preview = Preview()
    mrtr: MRTR = MRTR()


class Audit(Model):
    queries: bool = False
    path: str = "../logs/skill_audit.jsonl"
    agent_id: str = "unknown"


class Skills(Model):
    enabled: bool = False
    directory: str = "../skills"
    discovery: Discovery = Discovery()
    readiness: Readiness = Readiness()
    policy: SkillPolicy = SkillPolicy()
    mutation: Mutation = Mutation()
    audit: Audit = Audit()

    @model_validator(mode="after")
    def switches(self):
        if self.mutation.mrtr.enabled and not (self.enabled and self.mutation.enabled):
            raise _config_error("mrtr_requires_skills_and_mutations")
        return self


class SkillsFile(Model):
    schema_version: Literal[1]
    skills: Skills = Skills()
