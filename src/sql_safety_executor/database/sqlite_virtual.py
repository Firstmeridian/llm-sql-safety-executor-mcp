"""Small, catalog-backed contracts for supported SQLite virtual tables."""
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .errors import DatabaseQueryError
from .identifiers import ascii_identifier_lower as fold

if TYPE_CHECKING:
    from sqlglot.tokenizer_core import Token

# fts5ConfigParseSpecial tries option names in this order. For example,
# "co" selects content and "contentless" selects contentless_delete.
_FTS5_OPTION_ORDER = (
    "prefix", "tokenize", "content", "contentless_delete", "contentless_unindexed",
    "content_rowid", "columnsize", "locale", "detail", "tokendata",
)
_FTS5_FLAGS = {"columnsize", "locale", "tokendata", "contentless_delete", "contentless_unindexed"}
# fts5ConfigSetEnum accepts non-empty, ASCII case-insensitive prefixes.
_FTS5_DETAIL_PREFIXES = {
    choice[:i]: choice for choice in ("none", "full", "columns") for i in range(1, len(choice) + 1)
}

# SQLite passes each module argument as SQL source text. At its boundaries the
# SQL lexer skips trivia, while the FTS5 argument grammar uses only ASCII space
# between words. The bareword branch preserves all non-ASCII characters.
_SQL_TRIVIA = r"(?:[ \t\r\n\f\ufeff]++|--[^\n]*+|/\*(?:[^*]++|\*(?!/))*+\*/)*+"
# sqlite_schema stores CREATE VIRTUAL TABLE followed by the unqualified
# table name. A BOM starts whitespace only at a token boundary. Inside a
# bare or quoted name it is data, as are non-ASCII space characters.
_SQL_NAME = (
    r"""(?:[A-Za-z_\x80-\U0010ffff][A-Za-z0-9_$\x80-\U0010ffff]*+|"""
    r"""'(?:[^']|'')*+'|"(?:[^"]|"")*+"|\[[^]]*+\]|`(?:[^`]|``)*+`)"""
)
_VIRTUAL_HEADER = re.compile(
    rf"{_SQL_TRIVIA}{_SQL_NAME}{_SQL_TRIVIA}(?ai:using)(?![A-Za-z0-9_$\x80-\U0010ffff])"
    rf"{_SQL_TRIVIA}(?P<module>{_SQL_NAME}){_SQL_TRIVIA}(?=\(|;|\Z)"
)
_FTS5_WORD = (
    r"""(?:[A-Za-z0-9_\x1a\x80-\U0010ffff]++|'(?:[^']|'')*+'|"(?:[^"]|"")*+"|"""
    r"\[(?:[^]]|\]\])*+\]|`(?:[^`]|``)*+`)"
)
_FTS5_ARGUMENT = re.compile(
    rf"{_SQL_TRIVIA}(?:(?P<word>{_FTS5_WORD})"
    rf"(?: *+(?:(?P<assignment>=) *+(?P<value>{_FTS5_WORD})?|(?P<modifier>{_FTS5_WORD})))?"
    rf"{_SQL_TRIVIA})?"
)


def _fts5_word(spelling: str) -> str:
    # A standalone BOM at the argument boundary is SQL whitespace.
    if not spelling.strip("\ufeff"):
        return ""
    closing_quote = {"'": "'", '"': '"', "[": "]", "`": "`"}.get(spelling[:1])
    if closing_quote is None:
        return spelling
    return spelling[1:-1].replace(closing_quote * 2, closing_quote)


def _fts5_option_value(name: str, assignments: list[tuple[str, str]]) -> str:
    """Resolve one option, retaining the original spellings for conflict checks."""
    if len(assignments) == 1:
        return assignments[0][1]

    # Only scalar directives may repeat with the same meaning.
    values = {value for _, value in assignments}
    if name == "detail":
        try:
            values = {_FTS5_DETAIL_PREFIXES[fold(value)] for value in values}
        except KeyError:
            raise DatabaseQueryError("virtual_relation_unsupported") from None
    elif name not in _FTS5_FLAGS or not values.issubset({"0", "1"}):
        raise DatabaseQueryError("virtual_relation_unsupported")

    # Distinct abbreviations have always followed SQLite's assignment order.
    # If a spelling recurs, compare the whole group, including intervening aliases.
    if len(values) > 1 and len({key for key, _ in assignments}) < len(assignments):
        raise DatabaseQueryError("virtual_relation_unsupported")
    return assignments[-1][1]


type ShadowLayout = tuple[tuple[str, tuple[str, ...]], ...]  # suffix, complete DDL alternatives


@dataclass(frozen=True)
class FTS5Definition:
    columns: tuple[str, ...]
    content: str | None
    content_rowid: str
    shadow_layout: ShadowLayout


def _fts5_shadow_layout(columns: list[str], unindexed: set[int], options: dict[str, str]) -> ShadowLayout:
    """Derive the engine DDL bodies for supported FTS5 storage options."""
    defaults = {"columnsize": "1", "contentless_delete": "0", "contentless_unindexed": "0", "locale": "0"}
    flags = {name: options.get(name, default) for name, default in defaults.items()}
    if any(value not in {"0", "1"} for value in flags.values()):
        return ()
    layout: list[tuple[str, tuple[str, ...]]] = [
        ("_data", ("(id INTEGER PRIMARY KEY, block BLOB)",)),
        ("_idx", ("(segid, term, pgno, PRIMARY KEY(segid, term)) WITHOUT ROWID",)),
        ("_config", ("(k PRIMARY KEY, v) WITHOUT ROWID",)),
    ]
    if flags["columnsize"] == "1":
        origin = ", origin INTEGER" if flags["contentless_delete"] == "1" else ""
        layout.append(("_docsize", (f"(id INTEGER PRIMARY KEY, sz BLOB{origin})",)))
    internal = "content" not in options
    stored_unindexed = options.get("content") == "" and flags["contentless_unindexed"] == "1" and unindexed
    if internal or stored_unindexed:
        fields = ["id INTEGER PRIMARY KEY"]
        fields.extend(f"c{i}" for i in range(len(columns)) if internal or i in unindexed)
        locales = [f"l{i}" for i in range(len(columns)) if i not in unindexed and flags["locale"] == "1"]
        # The creating engine determines the on-disk format. For stored
        # UNINDEXED content SQLite 3.55.0 stopped adding unused locale fields.
        # Normal content still requires the complete locale list.
        bodies = ["(" + ", ".join(fields + locales) + ")"]
        if stored_unindexed and locales:
            bodies.append("(" + ", ".join(fields) + ")")
        layout.append(("_content", tuple(bodies)))
    return tuple(layout)


def fts5_shadow_ddl_matches(name: str, bodies: tuple[str, ...], definition: str | None) -> bool:
    """Match the stored FTS5 definition, with either engine identifier quoting form."""
    single = "'" + name.replace("'", "''") + "'"
    double = '"' + name.replace('"', '""') + '"'
    return any(definition in (f"CREATE TABLE {single}{body}", f"CREATE TABLE {double}{body}") for body in bodies)


def _virtual_table_declaration(definition: str | None) -> tuple[str, list["Token"]] | None:
    if not definition:
        return None
    from sql_safety_executor.core.analysis import _SQLite

    tokens = _SQLite().tokenize(definition)
    if len(tokens) < 3 or [fold(token.text) for token in tokens[:3]] != ["create", "virtual", "table"]:
        return None
    if len(tokens) > 2048:
        raise DatabaseQueryError("virtual_relation_unsupported")
    header = _VIRTUAL_HEADER.match(definition, tokens[2].end + 1)
    if header is None:
        raise DatabaseQueryError("virtual_relation_unsupported")
    # Keep argument offsets in the original SQL for the FTS5 grammar.
    arguments = [token for token in tokens if token.start >= header.end()]
    return fold(_fts5_word(header["module"])), arguments


def sqlite_virtual_module(definition: str | None) -> str | None:
    """Identify a module from the engine-stored virtual table declaration."""
    declaration = _virtual_table_declaration(definition)
    return declaration[0] if declaration is not None else None


def fts5_definition(definition: str | None) -> FTS5Definition | None:
    """Inspect an engine-stored declaration, never execute or rewrite it.

    None denotes an ordinary table/view or a different module. Other modules
    never inherit FTS capabilities; their existing read checks still apply.
    Read module arguments from their original spans. SQL tokens can split
    FTS5 barewords or normalize their numeric-looking text.
    """
    from sqlglot.tokenizer_core import TokenType

    if definition is None:
        return None
    declaration = _virtual_table_declaration(definition)
    if declaration is None:
        return None
    module, arguments = declaration
    if module != "fts5":
        return None
    if not arguments or arguments[0].token_type != TokenType.L_PAREN:
        raise DatabaseQueryError("virtual_relation_unsupported")
    start = arguments[0].end + 1
    columns, unindexed = [], set()
    directives: dict[str, list[tuple[str, str]]] = {}
    for token in arguments[1:]:
        if token.token_type not in {TokenType.COMMA, TokenType.R_PAREN}:
            continue
        argument = _FTS5_ARGUMENT.fullmatch(definition, start, token.start)
        if argument is None:
            raise DatabaseQueryError("virtual_relation_unsupported")
        word = argument["word"]
        if word is not None:
            if argument["assignment"] is not None:
                spelling = fold(word)
                name = next((name for name in _FTS5_OPTION_ORDER if name.startswith(spelling)), spelling)
                if _fts5_word(word) != word:
                    raise DatabaseQueryError("virtual_relation_unsupported")
                # SQLite combines prefix declarations when building its index.
                # They do not affect storage layout or external content reads.
                if name != "prefix":
                    value = _fts5_word(argument["value"] or "")
                    directives.setdefault(name, []).append((spelling, value))
            else:
                modifier = argument["modifier"] or ""
                if modifier.strip("\ufeff"):
                    if fold(_fts5_word(modifier)) != "unindexed":
                        raise DatabaseQueryError("virtual_relation_unsupported")
                    unindexed.add(len(columns))
                columns.append(_fts5_word(word))
        if token.token_type == TokenType.R_PAREN:
            break
        start = token.end + 1
    else:
        raise DatabaseQueryError("virtual_relation_unsupported")
    if not columns:
        raise DatabaseQueryError("virtual_relation_unsupported")
    options = {name: _fts5_option_value(name, entries) for name, entries in directives.items()}
    return FTS5Definition(tuple(columns), options.get("content") or None, options.get("content_rowid", "rowid"),
                          _fts5_shadow_layout(columns, unindexed, options))
