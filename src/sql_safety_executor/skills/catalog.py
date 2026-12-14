"""
Skill Loader Module — Discovery, Loading, and Validation for SQL Skills

Provides the core infrastructure for the Skills extension layer:
- discover(): Scans skills/ directory, parses skill_def.md YAML frontmatter,
  validates query SQL safety at startup (defense-in-depth), caches
  SQL templates, and pre-loads mutation module classes to eliminate
  TOCTOU risks and runtime disk I/O.
- load_query() / load_mutation(): Runtime loaders that return cached data.
- validate_name() / validate_params(): Input validation functions.
- generate_skills_md(): Generates a static SKILLS.md overview file.

Explicit Source Declaration:
  Each skill_def.md must include a mandatory 'source' field that explicitly
  declares the execution file (e.g. source: query.sql, source: mutation.py).
  This follows the Explicit Configuration principle — the same approach used
  by GitHub Actions (action.yml 'main'), npm (package.json 'main'), and
  Python (pyproject.toml entry points). The source filename is validated for:
  - Path traversal prevention (no / or \\, no leading .)
  - Suffix enforcement (query → .sql, mutation → .py)
  - Safe character set (^[a-zA-Z0-9][a-zA-Z0-9._-]*$)

Design References:
- Inspired by Anthropic Agent Skills: project-specific skill_def.md with YAML frontmatter
- Anthropic best practices: Progressive disclosure, error accountability
- MCP Spec §7: Validate all tool inputs, implement proper access controls
- Google Gemini: Strong schema principle, structured parameters

Security:
- Skill names validated via ^[a-z0-9][a-z0-9-]*$ regex (path traversal prevention)
- Frontmatter skill names must match their directory names (identity integrity)
- Source filenames validated via _validate_source_filename() (traversal, suffix, charset)
- Resolved path containment: symlinks cannot escape skill directory (_is_path_within)
- Query SQL templates pre-validated at startup and explicit Query reload
- Mutation source modules must export a concrete MutationBase subclass
- Mutation classes cannot replace the framework-owned run_execute() wrapper
- Managed mutation plans are validated and cached before execution is enabled
- Mutation source modules are not imported when mutation execution is disabled
- Execution uses cached SQL/classes; only explicit discovery reads Skill files
- validate_params() rejects extra parameters not defined in schema
- validate_params() fails closed on unsupported schema types
- Optional connection_ids are syntax-validated and cached as a restrictive
  deployment scope; runtime authorization remains the server's responsibility
- Explicit trusted Skill directories may be outside the project root; resolved
  source paths must remain within each Skill directory. This is not a sandbox.
"""

from __future__ import annotations

import re
import logging
import importlib.util
import inspect
import hashlib
import json
import stat
from dataclasses import asdict, dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, Callable, Literal, TYPE_CHECKING
from uuid import uuid4

import yaml
from yaml.constructor import ConstructorError

if TYPE_CHECKING:
    from sql_safety_executor.core.analysis import SQLAnalysis
    from sql_safety_executor.nosql.specs import NoSQLReadSpec
    from sql_safety_executor.skills.mutation import ManagedMutationPlan, MutationBase

from sql_safety_executor.core.sql import classify_sql_statement
from sql_safety_executor.core.decisions import PolicyDecision
from sql_safety_executor.database.relations import RelationReference
from sql_safety_executor.skills.ui import validate_ui
from sql_safety_executor.nosql import NOSQL_DB_TYPES

logger = logging.getLogger(__name__)

# Regex for valid skill names: lowercase alphanumeric + hyphens, must start with alnum
# Aligned with Anthropic Agent Skills spec name constraints
_SKILL_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_SKILL_NAME_MAX_LENGTH = 64  # Skill naming is independent of SQL object names.

# Keep this syntax aligned with database.registry.CONNECTION_ID_PATTERN without
# adding a loader dependency on runtime connection registration.
_CONNECTION_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

# Regex for valid source filenames: alnum start, allows alnum + dot + hyphen + underscore
# No path separators, no leading dot (prevents traversal and hidden files)
_SOURCE_FILENAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
_SOURCE_FILENAME_MAX_LENGTH = 128

# Enforced suffix mapping: skill type -> required file extension
# query skills must use .sql files; mutation skills must use .py files
_SOURCE_SUFFIX_MAP: dict[str, str] = {
    "query": ".sql",
    "mutation": ".py",
    # Internal kind: Query Skills whose databases is exactly [mongodb] or [redis].
    "nosql_query": ".yaml",
}
_SUPPORTED_PARAM_TYPES = {"int", "float", "str", "bool"}
_SUPPORTED_PARAM_CONSTRAINTS = {
    "type",
    "required",
    "min",
    "max",
    "enum",
    "description",
}
_JSON_BOOL_STRING_MAP = {"true": True, "false": False}
_SUPPORTED_FRONTMATTER_FIELDS = {
    "name",
    "type",
    "source",
    "risk",
    "description",
    "params",
    "triggers",
    "version",
    "enabled",
    "idempotent",
    "requires_confirmation",
    "category",
    "related_skills",
    "databases",
    "connection_ids",
    "profiles",
    "tables",
    "relations",
    "ui",
}


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        self.flatten_mapping(node)
        mapping: dict[Any, Any] = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError as exc:
                raise ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    "found an unhashable mapping key",
                    key_node.start_mark,
                ) from exc
            if duplicate:
                raise ConstructorError(
                    "while constructing a mapping",
                    node.start_mark,
                    f"found duplicate key {key!r}",
                    key_node.start_mark,
                )
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def _is_path_within(target: Path, parent: Path) -> bool:
    """Check that resolved target path is inside resolved parent directory."""
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


# =============================================================================
# Data Classes
# =============================================================================


@dataclass
class SkillMetadata:
    """
    Metadata for a single skill, parsed from skill_def.md YAML frontmatter.

    Fields marked with underscore prefix are internal (populated by discover(),
    not sourced from YAML frontmatter).
    """

    name: str
    type: Literal["query", "mutation"]
    source: str  # Explicit execution file reference (e.g. "query.sql", "mutation.py")
    risk: Literal["low", "medium", "high"]
    description: str
    params: dict[str, dict] = field(default_factory=dict)
    triggers: list[str] = field(default_factory=list)
    version: str = "1.0"
    enabled: bool = True
    idempotent: bool = False
    requires_confirmation: bool = False
    category: str | None = None
    related_skills: list[str] = field(default_factory=list)
    # Optional supported DB types (for example ["mysql", "sqlite"]); None = all.
    databases: list[str] | None = None
    # Optional operational profile tags (for example ["demo"]).
    profiles: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    # Optional valid-alias scope; only configured members can execute.
    # None = unrestricted by Skill metadata. Kept after the pre-v3.7 public
    # fields so existing positional construction does not silently change.
    connection_ids: list[str] | None = None
    relations: list[RelationReference] = field(default_factory=list)
    ui: dict[str, Any] | None = None
    # -- Internal fields (populated by discover(), not from YAML) --
    _sql_template: str | None = field(default=None, repr=False)
    _inferred_analysis: dict[tuple, SQLAnalysis] = field(default_factory=dict, repr=False)
    _mutation_class: type | None = field(default=None, repr=False)
    _managed_mutation_plan: "ManagedMutationPlan | None" = field(
        default=None,
        repr=False,
    )
    _mutation_source_digest: str | None = field(default=None, repr=False)
    _mutation_generation: str | None = field(default=None, repr=False)
    _nosql_spec: "NoSQLReadSpec | None" = field(default=None, repr=False)

    @property
    def nosql_db_type(self) -> str | None:
        """The single MongoDB/Redis backend of a NoSQL Query Skill, else None."""
        if self.type == "query" and self.databases and len(self.databases) == 1 \
                and self.databases[0] in NOSQL_DB_TYPES:
            return self.databases[0]
        return None

    @property
    def declared_relations(self) -> list[RelationReference]:
        return list(dict.fromkeys([*(RelationReference.from_declaration(name) for name in self.tables), *self.relations]))


def skill_signature(meta: SkillMetadata) -> str:
    """Hash declared metadata and cached source, excluding execution/cache state.

    Both Query and Mutation candidates use this comparison. A generation marks
    an activation rather than content, so it deliberately does not participate.
    """
    payload = {
        item.name: getattr(meta, item.name)
        for item in fields(meta)
        if not item.name.startswith("_")
    }
    payload["_sql_template"] = meta._sql_template
    payload["_mutation_source_digest"] = meta._mutation_source_digest
    if meta._nosql_spec is not None:
        payload["_nosql_spec"] = meta._nosql_spec.model_dump(mode="json")

    def encode(value: Any) -> Any:
        if is_dataclass(value) and not isinstance(value, type):
            return asdict(value)
        raise TypeError("Unsupported Skill metadata")

    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=encode)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


# =============================================================================
# Module-level cache (populated by discover())
# =============================================================================


QueryValidator = Callable[[str], PolicyDecision]


def _default_query_validator(sql: str) -> PolicyDecision:
    """Statement-only validator for a standalone catalog without deployment policy."""
    return classify_sql_statement(sql)


# =============================================================================
# Public API — Startup
# =============================================================================


def generate_skills_md(skills: dict[str, SkillMetadata], output_path: Path) -> None:
    """
    Generate a static skills/SKILLS.md overview file for human review.

    Lists all enabled skills with name, type, source, risk, description, and tables.
    Disabled skills are excluded.

    Args:
        skills: Dict of skill_name -> SkillMetadata (from discover())
        output_path: Path to write SKILLS.md
    """
    lines = [
        "# Skills Overview",
        "",
        "> Auto-generated by skill_loader.py — do not edit manually.",
        "",
        "Tables lists declared dependencies. Query dependencies are also inferred for the selected connection at runtime.",
        "",
        "| Name | Type | Source | Risk | Databases | Connection IDs | Profiles | Tables | Description |",
        "|------|------|--------|------|-----------|----------------|----------|--------|-------------|",
    ]

    for name in sorted(skills.keys()):
        meta = skills[name]
        tables_str = ", ".join(ref.display_name for ref in meta.declared_relations) or "—"
        databases_str = ", ".join(meta.databases) if meta.databases else "all"
        connection_ids_str = (
            ", ".join(meta.connection_ids)
            if meta.connection_ids is not None
            else "no Skill restriction"
        )
        profiles_str = ", ".join(meta.profiles) if meta.profiles else "—"
        desc = meta.description.replace("\n", " ").strip()
        if len(desc) > 100:
            desc = desc[:97] + "..."
        lines.append(
            f"| {name} | {meta.type} | {meta.source} | {meta.risk} | "
            f"{databases_str} | {connection_ids_str} | {profiles_str} | "
            f"{tables_str} | {desc} |"
        )

    lines.append("")
    lines.append(f"Total: {len(skills)} skill(s)")
    lines.append("")

    output_path.write_text("\n".join(lines), encoding="utf-8")
    logger.info(f"Generated {output_path} with {len(skills)} skill(s)")


# =============================================================================
# Public API — Runtime
# =============================================================================


def validate_name(skill_name: str) -> None:
    """
    Validate skill_name format. Must match ^[a-z0-9][a-z0-9-]*$ and be
    at most 64 characters. Prevents path traversal attacks.

    Must be called before any file I/O operations.

    Args:
        skill_name: The skill name to validate

    Raises:
        ValueError: If name is invalid
    """
    if not skill_name or len(skill_name) > _SKILL_NAME_MAX_LENGTH:
        raise ValueError(
            f"Invalid skill name: must be 1-{_SKILL_NAME_MAX_LENGTH} characters"
        )
    if not _SKILL_NAME_PATTERN.match(skill_name):
        raise ValueError(
            f"Invalid skill name '{skill_name}': must match pattern "
            f"^[a-z0-9][a-z0-9-]*$ (lowercase alphanumeric and hyphens only)"
        )


def _validate_skill_identity(raw_name: Any, dir_name: str, path: Path) -> str:
    """Validate that frontmatter name is a valid skill name matching the directory."""
    try:
        validate_name(dir_name)
    except ValueError as e:
        raise ValueError(
            f"Invalid skill directory name '{dir_name}' for {path}: {e}"
        ) from e

    if not isinstance(raw_name, str):
        raise ValueError(f"Invalid field 'name' in {path}: must be a string")

    try:
        validate_name(raw_name)
    except ValueError as e:
        raise ValueError(f"Invalid frontmatter field 'name' in {path}: {e}") from e

    if raw_name != dir_name:
        raise ValueError(
            f"Skill name mismatch in {path}: frontmatter name '{raw_name}' "
            f"must match directory name '{dir_name}'"
        )

    return raw_name


def validate_params(params: dict, schema: dict) -> dict:
    """
    Validate parameters against the frontmatter schema definition.

    Checks:
    - Required fields are present
    - Type coercion/validation (int, float, str, bool)
    - Range constraints (min, max)
    - Enum constraints

    Args:
        params: User-provided parameters
        schema: Schema dict from skill_def.md frontmatter params section

    Returns:
        Validated (and possibly coerced) parameters

    Raises:
        TypeError: If a parameter has wrong type
        ValueError: If a parameter is missing, out of range, or not in enum
    """
    validated = {}

    # Defense-in-depth: reject parameters not defined in schema
    unexpected = set(params.keys()) - set(schema.keys())
    if unexpected:
        raise ValueError(
            f"Unexpected parameter(s): {sorted(unexpected)}. "
            f"Allowed: {sorted(schema.keys())}"
        )

    for param_name, constraints in schema.items():
        required = constraints.get("required", False)

        if param_name not in params:
            if required:
                raise ValueError(f"Missing required parameter: '{param_name}'")
            continue  # Optional param not provided, skip

        value = params[param_name]

        # Type validation/coercion
        expected_type = constraints.get("type", "str")
        value = _coerce_type(param_name, value, expected_type)

        # Range validation
        if "min" in constraints and value < constraints["min"]:
            raise ValueError(
                f"Parameter '{param_name}' value {value} is below "
                f"minimum {constraints['min']}"
            )
        if "max" in constraints and value > constraints["max"]:
            raise ValueError(
                f"Parameter '{param_name}' value {value} exceeds "
                f"maximum {constraints['max']}"
            )

        # Enum validation
        if "enum" in constraints and value not in constraints["enum"]:
            raise ValueError(
                f"Parameter '{param_name}' value '{value}' is not one of: "
                f"{constraints['enum']}"
            )

        validated[param_name] = value

    return validated


# =============================================================================
# Internal Helpers
# =============================================================================


def _validate_source_filename(source: str, skill_type: str, path: Path) -> None:
    """
    Validate the 'source' field from skill_def.md YAML frontmatter.

    Security checks:
    - Must not contain path separators (/ or \\) — prevents directory traversal
    - Must not start with '.' — prevents hidden files and '..' traversal
    - Must match safe filename regex: ^[a-zA-Z0-9][a-zA-Z0-9._-]*$
    - Must not exceed 128 characters
    - Must have the correct suffix for the skill type (.sql for query, .py for mutation)

    Design decision: Explicit source declaration follows industry best practices:
    - GitHub Actions action.yml: explicit 'main' field
    - npm package.json: explicit 'main' field
    - Python pyproject.toml: explicit entry points
    - Google Gemini: "strong schema" principle
    - MCP Specification: explicit schema declarations

    Args:
        source: The source filename to validate
        skill_type: The skill type ('query' or 'mutation')
        path: Path to skill_def.md (for error messages)

    Raises:
        ValueError: If source filename is invalid or suffix mismatches type
    """
    if not source or not isinstance(source, str):
        raise ValueError(
            f"Missing or empty 'source' field in {path}. "
            f"Each skill_def.md must explicitly declare its execution file "
            f"(e.g. source: query.sql)"
        )

    if len(source) > _SOURCE_FILENAME_MAX_LENGTH:
        raise ValueError(
            f"'source' filename too long in {path}: "
            f"max {_SOURCE_FILENAME_MAX_LENGTH} characters"
        )

    # Path traversal and hidden file prevention
    if "/" in source or "\\" in source:
        raise ValueError(
            f"'source' must be a filename, not a path (no / or \\) in {path}: "
            f"got '{source}'"
        )

    if source.startswith("."):
        raise ValueError(
            f"'source' must not start with '.' (no hidden files) in {path}: "
            f"got '{source}'"
        )

    if not _SOURCE_FILENAME_PATTERN.match(source):
        raise ValueError(
            f"'source' filename contains invalid characters in {path}: "
            f"'{source}' — must match {_SOURCE_FILENAME_PATTERN.pattern}"
        )

    # Enforce suffix matching based on skill type
    expected_suffix = _SOURCE_SUFFIX_MAP.get(skill_type)
    if expected_suffix and not source.endswith(expected_suffix):
        raise ValueError(
            f"'source' suffix mismatch in {path}: type '{skill_type}' "
            f"requires '{expected_suffix}' suffix, got '{source}'"
        )


# Allowed database type values (normalized to lowercase)
_VALID_DB_TYPES = {"mysql", "sqlite", *NOSQL_DB_TYPES}


def _merge_unique(*items: list[str]) -> list[str]:
    """Merge lists while preserving first-seen order."""
    merged: list[str] = []
    seen: set[str] = set()
    for values in items:
        for value in values:
            if value not in seen:
                merged.append(value)
                seen.add(value)
    return merged


def _parse_string_list_field(
    raw: Any,
    field_name: str,
    path: Path,
    *,
    normalize_lower: bool = False,
    preserve_whitespace: bool = False,
) -> list[str]:
    """
    Parse optional YAML scalar/list fields into a normalized string list.

    Empty or omitted fields return an empty list. A scalar string is accepted as
    a one-item list to keep skill_def.md authoring concise.
    """
    if raw is None:
        return []

    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list) and raw:
        values = raw
    else:
        raise ValueError(f"'{field_name}' must be a non-empty string or list in {path}")

    parsed: list[str] = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"'{field_name}' entries must be non-empty strings in {path}"
            )
        normalized = value if preserve_whitespace else value.strip()
        parsed.append(normalized.lower() if normalize_lower else normalized)

    return _merge_unique(parsed)


def _parse_exact_bool(
    front: dict[str, Any],
    field_name: str,
    path: Path,
    *,
    default: bool,
) -> bool:
    """Parse a policy-relevant frontmatter boolean without truthy coercion."""
    value = front.get(field_name, default)
    if type(value) is not bool:
        raise ValueError(f"'{field_name}' must be a YAML boolean in {path}")
    return value


def _parse_string_list(
    raw: Any,
    field_name: str,
    path: Path,
) -> list[str]:
    """Parse an optional catalog list while rejecting scalar/string drift."""
    if not isinstance(raw, list):
        raise ValueError(f"'{field_name}' must be a list in {path}")

    parsed: list[str] = []
    for value in raw:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"'{field_name}' entries must be non-empty strings in {path}"
            )
        parsed.append(value.strip())
    return _merge_unique(parsed)


def _parse_category(raw: Any, path: Path) -> str:
    """Parse a declared catalog category as one non-empty string."""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"'category' must be a non-empty string in {path}")
    return raw.strip()


def _parse_databases(raw: str | list | None, path: Path) -> list[str] | None:
    """
    Parse and validate the optional 'databases' field from YAML frontmatter.

    Accepts a list of database type strings (e.g. [mysql, sqlite]).
    Returns None if field is omitted (meaning "all databases supported").
    """
    if raw is None:
        return None

    normalized = _parse_string_list_field(
        raw,
        "databases",
        path,
        normalize_lower=True,
    )
    invalid = set(normalized) - _VALID_DB_TYPES
    if invalid:
        raise ValueError(
            f"Invalid database type(s) in {path}: {sorted(invalid)}. "
            f"Valid: {sorted(_VALID_DB_TYPES)}"
        )

    return sorted(normalized)


def _parse_connection_ids(raw: Any, path: Path) -> list[str]:
    """Parse the optional deployment-specific connection alias scope.

    The field intentionally accepts only a YAML list. A one-item list is an
    exact binding; multiple items allow deliberate Skill reuse. Omission means
    the Skill adds no connection restriction. Runtime code still resolves one
    target connection and re-applies all server-side policies.
    """
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"'connection_ids' must be a non-empty list in {path}")

    normalized: list[str] = []
    seen: set[str] = set()
    for value in raw:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(
                f"'connection_ids' entries must be non-empty strings in {path}"
            )
        connection_id = value.strip().lower()
        if not _CONNECTION_ID_PATTERN.fullmatch(connection_id):
            raise ValueError(
                f"Invalid connection_id {value!r} in {path}. Use 1-64 "
                "lowercase letters, digits, or underscores, starting with a letter."
            )
        if connection_id in seen:
            raise ValueError(f"Duplicate connection_id {connection_id!r} in {path}")
        seen.add(connection_id)
        normalized.append(connection_id)

    # Ordering has no routing meaning; sort for stable discovery output and to
    # make it explicit that runtime must never auto-select the first entry.
    return sorted(normalized)


def _parse_skill_md(path: Path, dir_name: str) -> SkillMetadata:
    """
    Parse a skill_def.md file and return SkillMetadata.

    Uses '---' delimiter to extract YAML frontmatter with a SafeLoader variant
    that rejects duplicate keys. No dependency on python-frontmatter library.

    Args:
        path: Path to skill_def.md file
        dir_name: Directory name (used as fallback skill name)

    Returns:
        SkillMetadata instance

    Raises:
        ValueError: If frontmatter is missing or malformed
    """
    content = path.read_text(encoding="utf-8")
    parts = content.split("---", 2)

    if len(parts) < 3:
        raise ValueError(
            f"Invalid skill_def.md format: expected YAML frontmatter between "
            f"'---' delimiters in {path}"
        )

    try:
        front = yaml.load(parts[1], Loader=_UniqueKeySafeLoader)
    except yaml.YAMLError as e:
        raise ValueError(f"Invalid YAML frontmatter in {path}: {e}") from e

    if not isinstance(front, dict):
        raise ValueError(f"YAML frontmatter must be a mapping in {path}")

    unknown_fields = set(front) - _SUPPORTED_FRONTMATTER_FIELDS
    if unknown_fields:
        unknown = ", ".join(sorted(repr(field) for field in unknown_fields))
        raise ValueError(
            f"Unsupported frontmatter field(s) {unknown} in {path}; "
            "unknown fields are rejected to prevent silent policy typos"
        )

    # Validate required fields
    for required_field in ("name", "type", "risk", "source"):
        if required_field not in front:
            raise ValueError(f"Missing required field '{required_field}' in {path}")

    skill_name = _validate_skill_identity(front["name"], dir_name, path)

    skill_type = front["type"]
    if skill_type not in ("query", "mutation"):
        raise ValueError(
            f"Invalid type '{skill_type}' in {path}: must be 'query' or 'mutation'"
        )

    risk = front["risk"]
    if risk not in ("low", "medium", "high"):
        raise ValueError(
            f"Invalid risk '{risk}' in {path}: must be 'low', 'medium', or 'high'"
        )

    databases = _parse_databases(front.get("databases"), path)
    nosql = bool(databases and set(databases) & NOSQL_DB_TYPES)
    if nosql:
        assert databases is not None
        if skill_type != "query" or len(databases) != 1:
            raise ValueError(
                f"MongoDB/Redis Skills must be read-only query Skills declaring "
                f"exactly one database type in {path}"
            )
        forbidden = sorted({"tables", "relations", "ui"} & set(front))
        if forbidden:
            raise ValueError(
                f"Field(s) {forbidden} are not supported for MongoDB/Redis Skills in {path}"
            )

    # Validate source filename (security: path traversal, hidden files, suffix)
    source = front["source"]
    _validate_source_filename(source, "nosql_query" if nosql else skill_type, path)

    from sql_safety_executor.config.models import RelationGrant
    declarations = front.get("relations", [])
    if not isinstance(declarations, list):
        raise ValueError(f"relations must be a list of schema/name mappings in {path}")
    relations = []
    for declaration in declarations:
        try:
            grant = RelationGrant.model_validate(declaration)
        except ValueError as exc:
            raise ValueError(f"Invalid structured relation declaration in {path}") from exc
        relations.append(RelationReference(grant.name, grant.schema_name))

    params = _validate_param_schema(front.get("params", {}), path)
    if "ui" in front and skill_type != "query":
        raise ValueError(f"'ui' is only supported for query Skills in {path}")

    return SkillMetadata(
        name=skill_name,
        type=skill_type,
        source=source,
        risk=risk,
        description=front.get("description", "").strip(),
        params=params,
        triggers=_parse_string_list(
            front["triggers"] if "triggers" in front else [],
            "triggers",
            path,
        ),
        version=str(front.get("version", "1.0")),
        enabled=_parse_exact_bool(front, "enabled", path, default=True),
        idempotent=_parse_exact_bool(front, "idempotent", path, default=False),
        requires_confirmation=_parse_exact_bool(
            front,
            "requires_confirmation",
            path,
            default=False,
        ),
        category=(
            _parse_category(front["category"], path) if "category" in front else None
        ),
        related_skills=_parse_string_list(
            front["related_skills"] if "related_skills" in front else [],
            "related_skills",
            path,
        ),
        databases=databases,
        connection_ids=(
            _parse_connection_ids(front["connection_ids"], path)
            if "connection_ids" in front
            else None
        ),
        profiles=_parse_string_list_field(
            front.get("profiles"),
            "profiles",
            path,
            normalize_lower=True,
        ),
        tables=_parse_string_list_field(
            front.get("tables"),
            "tables",
            path,
            preserve_whitespace=True,
        ),
        relations=relations,
        ui=validate_ui(front["ui"], params, path) if "ui" in front else None,
    )


def _load_mutation_class(
    skill_name: str,
    mutation_path: Path,
    source_bytes: bytes | None = None,
) -> type:
    """
    Dynamically import a mutation source module and return the Mutation class.

    Called by discover() at startup to pre-load and cache mutation classes.
    This eliminates per-invocation disk I/O and module compilation.

    Args:
        skill_name: Name of the mutation skill (for error messages)
        mutation_path: Path to the mutation source file
        source_bytes: Exact bytes already read and hashed by discover(), if any.

    Returns:
        The Mutation class (subclass of MutationBase)

    Raises:
        ImportError: If the source module cannot be imported
        AttributeError: If the source module doesn't export 'Mutation' class
        TypeError: If Mutation is not a concrete MutationBase subclass,
            replaces a framework-owned execution method, or uses the removed
            exact_transaction_outcome declaration
    """
    spec = importlib.util.spec_from_file_location(
        f"skills.{skill_name}.mutation_{uuid4().hex}",
        mutation_path,
    )
    if spec is None or spec.loader is None:
        raise ImportError(
            f"Skill '{skill_name}': cannot load module spec from {mutation_path}"
        )
    module = importlib.util.module_from_spec(spec)
    # Compile the snapshot directly: timestamp-based .pyc validation misses
    # same-length edits with a preserved mtime. Each candidate has its own
    # globals; neither reload() nor an active module namespace is used here.
    if source_bytes is None:
        source_bytes = mutation_path.read_bytes()
    code = compile(source_bytes, str(mutation_path), "exec", dont_inherit=True)
    exec(code, module.__dict__)

    mutation_class = getattr(module, "Mutation", None)
    if mutation_class is None:
        raise AttributeError(
            f"Skill '{skill_name}': source module must export a class named "
            "'Mutation' (subclass of MutationBase)"
        )

    if not inspect.isclass(mutation_class):
        raise TypeError(
            f"Skill '{skill_name}': source module export 'Mutation' must be a class"
        )

    from sql_safety_executor.skills.mutation import ManagedMutationBase, MutationBase

    if not issubclass(mutation_class, MutationBase):
        raise TypeError(f"Skill '{skill_name}': Mutation must subclass MutationBase")

    # run_execute() is the framework's transaction-outcome, sanitization, and
    # audit wrapper. inspect.getattr_static() follows the MRO without invoking
    # a custom descriptor, so this also rejects an override inherited from an
    # intermediate application base class. Assigning the unchanged framework
    # function is harmless and retains identity.
    if inspect.getattr_static(
        mutation_class,
        "run_execute",
    ) is not inspect.getattr_static(MutationBase, "run_execute"):
        raise TypeError(
            f"Skill '{skill_name}': Mutation must not override framework-owned "
            "MutationBase.run_execute(); move business logic to execute() or "
            "execute_with_binding()"
        )

    if any(
        "exact_transaction_outcome" in base.__dict__
        for base in mutation_class.__mro__
        if base not in {MutationBase, object}
    ):
        raise TypeError(
            f"Skill '{skill_name}': exact_transaction_outcome is no longer a "
            "supported declaration; use ManagedMutationBase for one "
            "framework-executed statement or MutationBase for an imperative "
            "Skill with outcome 'unknown'"
        )

    if issubclass(mutation_class, ManagedMutationBase):
        for method_name in ("execute", "execute_with_binding"):
            if inspect.getattr_static(
                mutation_class,
                method_name,
            ) is not inspect.getattr_static(ManagedMutationBase, method_name):
                raise TypeError(
                    f"Skill '{skill_name}': ManagedMutationBase.{method_name}() "
                    "is framework-owned and must not be overridden"
                )
    elif any(
        "managed_plan" in base.__dict__
        for base in mutation_class.__mro__
        if base not in {MutationBase, object}
    ):
        raise TypeError(
            f"Skill '{skill_name}': managed_plan requires ManagedMutationBase"
        )

    if inspect.isabstract(mutation_class):
        raise TypeError(
            f"Skill '{skill_name}': Mutation must implement all MutationBase "
            "abstract methods"
        )

    return mutation_class


def _managed_plan_for_class(
    metadata: SkillMetadata,
    mutation_class: type,
) -> "ManagedMutationPlan | None":
    """Validate and return a managed plan, including frontmatter references."""
    from sql_safety_executor.skills.mutation import (
        ManagedMutationBase,
        ManagedMutationPlan,
        validate_managed_mutation_plan,
    )

    if not issubclass(mutation_class, ManagedMutationBase):
        return None
    try:
        plan = inspect.getattr_static(mutation_class, "managed_plan")
    except AttributeError as exc:
        raise TypeError(
            f"Skill '{metadata.name}': ManagedMutationBase subclass must declare "
            "managed_plan"
        ) from exc
    if not isinstance(plan, ManagedMutationPlan):
        raise TypeError(
            f"Skill '{metadata.name}': managed_plan must be a ManagedMutationPlan"
        )
    validated_plan = validate_managed_mutation_plan(plan, databases=metadata.databases)
    missing_param_keys = sorted(
        {
            item.key
            for item in (*validated_plan.parameters, *validated_plan.result_fields)
            if item.source == "params"
            and item.key is not None
            and item.key not in metadata.params
        }
    )
    if missing_param_keys:
        raise TypeError(
            f"Skill '{metadata.name}': managed_plan references parameters not "
            f"declared in skill_def.md: {missing_param_keys}"
        )
    return validated_plan


def _validate_param_schema(raw_params: Any, path: Path) -> dict[str, dict]:
    """
    Validate the lightweight frontmatter params schema vocabulary.

    This is not JSON Schema, but malformed skill definitions should still fail
    closed instead of silently accepting unsupported type names.
    """
    if raw_params is None:
        return {}

    if not isinstance(raw_params, dict):
        raise ValueError(f"'params' must be a mapping in {path}")

    validated_params: dict[str, dict] = {}
    for param_name, constraints in raw_params.items():
        if not isinstance(param_name, str) or not param_name.strip():
            raise ValueError(f"'params' keys must be non-empty strings in {path}")

        if not isinstance(constraints, dict):
            raise ValueError(
                f"Parameter '{param_name}' schema must be a mapping in {path}"
            )

        unknown_constraints = set(constraints) - _SUPPORTED_PARAM_CONSTRAINTS
        if unknown_constraints:
            unknown = ", ".join(sorted(repr(field) for field in unknown_constraints))
            raise ValueError(
                f"Unsupported constraint(s) {unknown} for parameter "
                f"'{param_name}' in {path}"
            )

        expected_type = constraints.get("type", "str")
        if expected_type not in _SUPPORTED_PARAM_TYPES:
            raise ValueError(
                f"Unsupported param type '{expected_type}' for '{param_name}' in {path}. "
                f"Supported: {sorted(_SUPPORTED_PARAM_TYPES)}"
            )

        if "required" in constraints and type(constraints["required"]) is not bool:
            raise ValueError(
                f"Parameter '{param_name}' constraint 'required' must be a "
                f"YAML boolean in {path}"
            )

        if "description" in constraints and not isinstance(
            constraints["description"], str
        ):
            raise ValueError(
                f"Parameter '{param_name}' constraint 'description' must be a "
                f"string in {path}"
            )

        for bound_name in ("min", "max"):
            if bound_name not in constraints:
                continue
            if expected_type not in {"int", "float"}:
                raise ValueError(
                    f"Parameter '{param_name}' constraint '{bound_name}' is only "
                    f"valid for int or float parameters in {path}"
                )
            bound = constraints[bound_name]
            if expected_type == "int":
                valid_bound = type(bound) is int
            else:
                valid_bound = type(bound) in {int, float}
            if not valid_bound:
                raise ValueError(
                    f"Parameter '{param_name}' constraint '{bound_name}' must "
                    f"match numeric type '{expected_type}' in {path}"
                )

        if "min" in constraints and "max" in constraints:
            if constraints["min"] > constraints["max"]:
                raise ValueError(
                    f"Parameter '{param_name}' constraint 'min' must not exceed "
                    f"'max' in {path}"
                )

        if "enum" in constraints:
            enum_values = constraints["enum"]
            if not isinstance(enum_values, list) or not enum_values:
                raise ValueError(
                    f"Parameter '{param_name}' constraint 'enum' must be a "
                    f"non-empty list in {path}"
                )
            for enum_value in enum_values:
                if expected_type == "int":
                    compatible = type(enum_value) is int
                elif expected_type == "float":
                    compatible = type(enum_value) in {int, float}
                elif expected_type == "bool":
                    compatible = type(enum_value) is bool
                else:
                    compatible = isinstance(enum_value, str)
                if not compatible:
                    raise ValueError(
                        f"Parameter '{param_name}' constraint 'enum' contains "
                        f"a value incompatible with type '{expected_type}' in {path}"
                    )

        validated_params[param_name] = dict(constraints)

    return validated_params


def _extract_table_names(sql: str, *, cte_case_sensitive: bool = True) -> list[str]:
    """Display inferred dependencies without deciding relation identity."""
    return [relation.display_name for relation in _extract_table_references(
        sql, cte_case_sensitive=cte_case_sensitive,
    )]


def _extract_table_references(sql: str, *, cte_case_sensitive: bool = True) -> list[RelationReference]:
    """Infer dependencies with the same scoped relation walker as read policy.

    Preserve physical spelling; resolve CTE aliases using the target rules.
    Inferred dependencies never overwrite explicitly declared metadata.
    """
    from sql_safety_executor.core.policy import _extract_relation_references

    return _extract_relation_references(
        sql, strict=False, case_sensitive=True, cte_case_sensitive=cte_case_sensitive,
    )


def _coerce_type(param_name: str, value, expected_type: str):
    """
    Coerce/validate a parameter value to the expected type.

    Args:
        param_name: Name of the parameter (for error messages)
        value: The value to coerce
        expected_type: Expected type string ('int', 'float', 'str', 'bool')

    Returns:
        Coerced value

    Raises:
        TypeError: If coercion fails
        ValueError: If schema declares an unsupported type name
    """
    if expected_type not in _SUPPORTED_PARAM_TYPES:
        raise ValueError(
            f"Parameter '{param_name}': unsupported schema type '{expected_type}'. "
            f"Supported: {sorted(_SUPPORTED_PARAM_TYPES)}"
        )

    if expected_type == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value in _JSON_BOOL_STRING_MAP:
            return _JSON_BOOL_STRING_MAP[value]
        raise TypeError(
            f"Parameter '{param_name}': expected type 'bool', "
            f"got {type(value).__name__} ({value!r})"
        )

    type_map = {
        "int": int,
        "float": float,
        "str": str,
    }

    python_type = type_map[expected_type]

    if isinstance(value, python_type):
        return value

    try:
        return python_type(value)
    except (ValueError, TypeError) as e:
        raise TypeError(
            f"Parameter '{param_name}': expected type '{expected_type}', "
            f"got {type(value).__name__} ({value!r})"
        ) from e


def _load_nosql_spec(metadata: SkillMetadata, spec_path: Path) -> "NoSQLReadSpec":
    """Parse the reviewed YAML source once; execution uses only this cache."""
    from sql_safety_executor.nosql.specs import parse_read_spec

    raw = yaml.load(spec_path.read_text(encoding="utf-8"), Loader=_UniqueKeySafeLoader)
    assert metadata.nosql_db_type is not None
    return parse_read_spec(metadata.nosql_db_type, raw, metadata.params)


class SkillReloadError(ValueError):
    """A candidate failed; its diagnostics never include SQL or filesystem paths."""

    def __init__(self, name: str, reason: str):
        self.skill_name = name if _SKILL_NAME_PATTERN.fullmatch(name) and len(name) <= 64 else None
        self.reason = reason
        super().__init__(reason)


class SkillCatalog:
    """One published catalog snapshot; execution never re-reads definitions."""

    def __init__(self):
        self._skills_cache: dict[str, SkillMetadata] = {}
        self._skills_dir: Path | None = None
        self.ignored_mutations: set[str] = set()
        self.ignored_queries: set[str] = set()

    def discover(
        self,
        skills_dir: Path,
        query_validator: QueryValidator | None = None,
        *,
        load_mutations: bool = True,
        query_only: bool = False,
        mutation_only: bool = False,
        strict: bool = False,
        skip_names: frozenset[str] = frozenset(),
        required_definitions: frozenset[str] = frozenset(),
        reuse_mutations: dict[str, SkillMetadata] | None = None,
    ) -> dict[str, SkillMetadata]:
        """
        Scan skills/ directory, parse all skill_def.md frontmatter, and return
        metadata for enabled skills.

        Each skill_def.md must declare a 'source' field pointing to the execution
        file (e.g. source: query.sql). The source filename is validated for
        security (no path traversal, suffix must match type).

        For type: query skills, reads the source SQL file and runs query_validator
        at discovery (defense-in-depth). MCP passes the same policy used by query(sql);
        direct catalog callers fall back to classify_sql_statement(). Unsafe SQL causes
        the skill to be skipped with an error log.

        Validated SQL templates are cached in SkillMetadata._sql_template.
        SkillMetadata.tables retains only declared dependencies. Inference is
        cached separately for exact and ASCII-insensitive CTE rules; each target
        chooses its dependencies for authorization, readiness and projection.

        Args:
            skills_dir: Path to the skills/ directory
            query_validator: Optional SQL safety policy callback.
            load_mutations: Import and validate mutation Python modules. Set false
                when mutation execution is disabled so application mutation code is
                not imported merely to list its metadata.
            query_only: Skip Mutation sources entirely; used for staged reload.
            mutation_only: Skip Query sources entirely; used for staged reload.
            strict: Reject the whole candidate on invalid or changing files.
            skip_names: Skip callers' preserved names without reading definitions.
            required_definitions: Active selected names. A surviving entry must
                be a stable directory containing a definition; only absence
                from the scan is a removal, not an abnormal or disappearing entry.
            reuse_mutations: Prior Mutation snapshot. Identical metadata and entry
                bytes reuse the exact object without importing Python again.
                Changed/new candidates get a fresh random activation generation.
                Imported Python dependencies are not reloaded.

        Returns:
            Dict mapping skill_name -> SkillMetadata for enabled skills
        """
        if query_only and mutation_only:
            raise ValueError("query_only and mutation_only are mutually exclusive")
        self._skills_dir = skills_dir
        self.ignored_mutations = set()
        self.ignored_queries = set()
        discovered: dict[str, SkillMetadata] = {}
        validate_query = query_validator or _default_query_validator
        observed: dict[Path, tuple[int, int, int, int, int]] = {}
        active_directories: dict[Path, tuple[int, int]] = {}
        mutation_sources: dict[Path, str] = {}

        def reject(name: str, reason: str) -> None:
            if strict:
                raise SkillReloadError(name, reason)

        def identity(path: Path) -> tuple[int, int, int, int, int]:
            info = path.stat()
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

        def observe(path: Path) -> None:
            if strict:
                observed[path] = identity(path)

        if not skills_dir.is_dir():
            reject("", "skills_directory_unavailable")
            logger.warning(f"Skills directory not found: {skills_dir}")
            self._skills_cache = discovered
            return discovered

        try:
            entries = sorted(skills_dir.iterdir())
        except OSError:
            reject("", "skills_directory_unavailable")
            raise
        for entry in entries:
            # Preserved kinds and internal directories are outside this scan,
            # including symlinks whose targets currently cannot be inspected.
            if entry.name in skip_names or entry.name.startswith("_"):
                continue
            if strict and entry.name in required_definitions:
                try:
                    info = entry.stat()
                except OSError:
                    raise SkillReloadError(entry.name, "skill_directory_unavailable") from None
                if not stat.S_ISDIR(info.st_mode):
                    raise SkillReloadError(entry.name, "skill_directory_unavailable")
                active_directories[entry] = info.st_dev, info.st_ino
            elif not entry.is_dir():
                continue

            if not _is_path_within(entry, skills_dir):
                reject(entry.name, "skill_directory_outside_root")
                logger.warning(
                    "Skipping Skill directory outside configured trust root: %s",
                    entry.name,
                )
                continue
            skill_md_path = entry / "skill_def.md"
            if not _is_path_within(skill_md_path, entry):
                reject(entry.name, "definition_outside_skill")
                logger.warning(
                    "Skipping Skill definition outside its directory: %s", entry.name
                )
                continue
            if not skill_md_path.is_file():
                if entry.name in required_definitions:
                    kind = "mutation" if mutation_only else "query"
                    reject(entry.name, f"{kind}_definition_unavailable")
                continue

            try:
                observe(skill_md_path)
                metadata = _parse_skill_md(skill_md_path, entry.name)
            except Exception as e:
                reject(entry.name, "invalid_skill_definition")
                logger.error(f"Failed to parse {skill_md_path}: {e}")
                continue

            # Never import or replace Python mutations during Query-only reload.
            if query_only and metadata.type == "mutation":
                self.ignored_mutations.add(metadata.name)
                continue
            if mutation_only and metadata.type == "query":
                self.ignored_queries.add(metadata.name)
                continue

            # Skip disabled skills
            if not metadata.enabled:
                logger.info(f"Skill '{metadata.name}' is disabled, skipping")
                continue

            if metadata.nosql_db_type is not None:
                spec_path = entry / metadata.source
                if not spec_path.is_file() or not _is_path_within(spec_path, entry):
                    reject(metadata.name, "query_source_unavailable")
                    logger.error(
                        f"Skill '{metadata.name}': source file '{metadata.source}' "
                        "is missing or resolves outside the skill directory"
                    )
                    continue
                try:
                    observe(spec_path)
                    metadata._nosql_spec = _load_nosql_spec(metadata, spec_path)
                except (OSError, ValueError, yaml.YAMLError) as e:
                    reject(metadata.name, "invalid_nosql_read_spec")
                    logger.error(f"Skill '{metadata.name}': invalid '{metadata.source}': {e}")
                    continue

            # For query skills: read and validate source SQL file at startup
            elif metadata.type == "query":
                query_sql_path = entry / metadata.source
                if not query_sql_path.is_file():
                    reject(metadata.name, "query_source_unavailable")
                    logger.error(
                        f"Skill '{metadata.name}': source file '{metadata.source}' not found"
                    )
                    continue

                # Symlink escape prevention: resolved path must stay within skill dir
                if not _is_path_within(query_sql_path, entry):
                    reject(metadata.name, "query_source_outside_skill")
                    logger.error(
                        f"Skill '{metadata.name}': source file '{metadata.source}' "
                        "resolves outside skill directory (symlink escape blocked)"
                    )
                    continue

                observe(query_sql_path)
                sql_template = query_sql_path.read_text(encoding="utf-8").strip()
                if not sql_template:
                    reject(metadata.name, "empty_query_source")
                    logger.error(
                        f"Skill '{metadata.name}': source file '{metadata.source}' is empty"
                    )
                    continue

                # Defense-in-depth: validate SQL safety at startup (fail-fast)
                decision = validate_query(sql_template)
                if not decision.allowed:
                    reject(metadata.name, decision.error_code or "query_policy_failed")
                    logger.error(
                        f"Skill '{metadata.name}': '{metadata.source}' failed SQL safety policy, "
                        f"skipping ({decision.error_code}: {decision.message})"
                    )
                    continue

                # Cache the SQL template (TOCTOU mitigation)
                metadata._sql_template = sql_template
                # Do not merge target-dependent inference into declared policy.
                metadata._inferred_analysis = {}

            elif metadata.type == "mutation":
                mutation_py_path = entry / metadata.source
                try:
                    if not mutation_py_path.is_file():
                        reject(metadata.name, "mutation_source_unavailable")
                        logger.error(
                            f"Skill '{metadata.name}': source file '{metadata.source}' not found"
                        )
                        continue

                    # Resolved sources must stay within their Skill directory.
                    if not _is_path_within(mutation_py_path, entry):
                        reject(metadata.name, "mutation_source_outside_skill")
                        logger.error(
                            f"Skill '{metadata.name}': source file '{metadata.source}' "
                            "resolves outside skill directory (symlink escape blocked)"
                        )
                        continue

                    observe(mutation_py_path)
                    source_bytes = mutation_py_path.read_bytes()
                except (OSError, RuntimeError) as e:
                    reject(metadata.name, "mutation_source_unavailable")
                    logger.error("Skill '%s': cannot read mutation source: %s", metadata.name, e)
                    continue
                metadata._mutation_source_digest = hashlib.sha256(source_bytes).hexdigest()
                if strict:
                    mutation_sources[mutation_py_path] = metadata._mutation_source_digest

                previous = (reuse_mutations or {}).get(metadata.name)
                if (
                    previous is not None
                    and previous.type == "mutation"
                    and (previous._mutation_class is not None) == load_mutations
                    and skill_signature(metadata) == skill_signature(previous)
                ):
                    discovered[metadata.name] = previous
                    continue

                if load_mutations:
                    # Pre-load mutation module class at startup (TOCTOU + performance).
                    # When writes are disabled, deliberately stop before importing
                    # application Python from mutation.py.
                    try:
                        mutation_class = _load_mutation_class(
                            metadata.name, mutation_py_path, source_bytes
                        )
                        metadata._mutation_class = mutation_class
                    except (Exception, SystemExit) as e:
                        reject(metadata.name, "invalid_mutation_module")
                        logger.error(
                            f"Skill '{metadata.name}': failed to load '{metadata.source}': {e}"
                        )
                        continue
                    try:
                        metadata._managed_mutation_plan = _managed_plan_for_class(
                            metadata,
                            mutation_class,
                        )
                    except Exception as e:
                        reject(metadata.name, "invalid_managed_mutation_plan")
                        logger.error(
                            f"Skill '{metadata.name}': failed to load '{metadata.source}': {e}"
                        )
                        continue
                metadata._mutation_generation = uuid4().hex

            discovered[metadata.name] = metadata

        # Validate related_skills references (warning-only)
        for name, meta in discovered.items():
            for ref in meta.related_skills:
                if ref not in discovered:
                    logger.warning(
                        f"Skill '{name}': related_skills references '{ref}' "
                        "which does not exist or is disabled"
                    )

        if strict:
            try:
                directory_changed = sorted(skills_dir.iterdir()) != entries
            except OSError:
                directory_changed = True
            if directory_changed:
                raise SkillReloadError("", "directory_changed_during_reload")
            for path, before in active_directories.items():
                try:
                    info = path.stat()
                    changed = not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != before
                except OSError:
                    changed = True
                if changed:
                    raise SkillReloadError(path.name, "files_changed_during_reload")
            for path, before in observed.items():
                try:
                    changed = identity(path) != before
                    if path in mutation_sources:
                        changed = changed or (
                            hashlib.sha256(path.read_bytes()).hexdigest()
                            != mutation_sources[path]
                        )
                except OSError:
                    changed = True
                if changed:
                    raise SkillReloadError(path.parent.name, "files_changed_during_reload")
        self._skills_cache = discovered
        logger.info(
            f"Discovered {len(discovered)} enabled skill(s): "
            f"{', '.join(sorted(discovered.keys()))}"
        )
        return discovered

    def load_query(self, skill_name: str) -> tuple[str, dict]:
        """
        Return (sql_template, param_schema) for a query skill.

        SQL template is read from the in-memory cache populated by discover(),
        NOT from disk — eliminates TOCTOU risk (post-startup file tampering
        does not affect runtime).

        Args:
            skill_name: Name of the query skill

        Returns:
            Tuple of (sql_template_string, params_schema_dict)

        Raises:
            FileNotFoundError: If skill not found in cache
            TypeError: If skill type is not 'query'
        """
        if skill_name not in self._skills_cache:
            raise FileNotFoundError(f"Skill '{skill_name}' not found")

        metadata = self._skills_cache[skill_name]
        if metadata.type != "query":
            raise TypeError(
                f"Skill '{skill_name}' is type '{metadata.type}', "
                "expected 'query'. Use execute_mutation_skill instead."
            )

        if metadata._sql_template is None:
            raise FileNotFoundError(
                f"Skill '{skill_name}': SQL template not cached (internal error)"
            )

        return metadata._sql_template, metadata.params

    def load_nosql_query(self, skill_name: str) -> tuple["NoSQLReadSpec", dict]:
        """Return the cached (spec, param_schema) of a MongoDB/Redis Query Skill."""
        metadata = self._skills_cache.get(skill_name)
        if metadata is None:
            raise FileNotFoundError(f"Skill '{skill_name}' not found")
        if metadata.nosql_db_type is None or metadata._nosql_spec is None:
            raise TypeError(f"Skill '{skill_name}' is not a MongoDB/Redis Query Skill")
        return metadata._nosql_spec, metadata.params

    def load_mutation(self, skill_name: str, adapter, audit_logger) -> "MutationBase":
        """
        Instantiate a cached Mutation class with the given adapter and logger.

        The Mutation class is pre-loaded and cached by discover() at startup.
        This method only performs instantiation — no disk I/O or module compilation.

        Args:
            skill_name: Name of the mutation skill
            adapter: DatabaseAdapter instance for write operations
            audit_logger: AuditLogger instance for operation logging

        Returns:
            Instantiated MutationBase subclass

        Raises:
            FileNotFoundError: If skill not found in cache
            TypeError: If skill type is not 'mutation'
            RuntimeError: If mutation class was not cached (discover() issue)
        """
        if skill_name not in self._skills_cache:
            raise FileNotFoundError(f"Skill '{skill_name}' not found")

        metadata = self._skills_cache[skill_name]
        if metadata.type != "mutation":
            raise TypeError(
                f"Skill '{skill_name}' is type '{metadata.type}', "
                "expected 'mutation'. Use execute_query_skill instead."
            )

        if metadata._mutation_class is None:
            raise RuntimeError(
                f"Skill '{skill_name}': mutation class not cached "
                "(discover() may have failed to load source module)"
            )

        return metadata._mutation_class(adapter, audit_logger)

    def get_skills_cache(self) -> dict[str, SkillMetadata]:
        """Return the current skills cache (read-only access for MCP tools)."""
        return self._skills_cache
