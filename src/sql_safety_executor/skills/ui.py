"""Small declarative Query Skill presentation vocabulary, independent of MCP.

The validated result is ordinary JSON-shaped data. It carries no executable
formatters, HTML, paths or extra parameter validation rules.
"""

from pathlib import Path
from typing import Any


_FORMATS = frozenset({"text", "integer", "decimal", "date", "datetime"})
_CHARTS = frozenset({"line", "bar", "scatter"})
_MAX_PRIORITY_COLUMNS = 100


def _mapping(value: Any, allowed: set[str], field: str, path: Path) -> dict:
    if not isinstance(value, dict):
        raise ValueError(f"'{field}' must be a mapping in {path}")
    if any(not isinstance(key, str) or key not in allowed for key in value):
        raise ValueError(f"Unsupported field in '{field}' in {path}")
    return value


def _text(value: Any, field: str, path: Path) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{field}' must be a non-empty string in {path}")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"'{field}' must be valid Unicode in {path}") from None
    return value


def validate_ui(raw: Any, params: dict[str, dict], path: Path) -> dict[str, Any]:
    """Validate the optional UI declaration; keep parameter rules in ``params``.

    Column names are literal result labels, including dots and special JS
    names. Their presence is checked only against an actual result by a viewer.
    """
    source = _mapping(raw, {"title", "columns", "table", "chart", "form", "metric_note", "empty_note"}, "ui", path)
    result: dict[str, Any] = {}
    if "title" in source:
        result["title"] = _text(source["title"], "ui.title", path)
    for key in ("metric_note", "empty_note"):
        if key in source:
            value = _text(source[key], f"ui.{key}", path)
            if len(value) > 512:
                raise ValueError(f"'ui.{key}' must be at most 512 characters in {path}")
            result[key] = value
    if "columns" in source:
        if not isinstance(source["columns"], dict):
            raise ValueError(f"'ui.columns' must be a mapping in {path}")
        columns = {}
        for name, raw_column in source["columns"].items():
            name = _text(name, "ui.columns key", path)
            column = _mapping(raw_column, {"label", "format", "unit"}, f"ui.columns.{name}", path)
            normalized = {key: _text(value, f"ui.columns.{name}.{key}", path)
                          for key, value in column.items()}
            if "format" in normalized and normalized["format"] not in _FORMATS:
                raise ValueError(f"Unsupported column format in 'ui.columns.{name}' in {path}")
            columns[name] = normalized
        result["columns"] = columns
    if "table" in source:
        table = _mapping(source["table"], {"priority_columns"}, "ui.table", path)
        normalized_table = {}
        if "priority_columns" in table:
            field = "ui.table.priority_columns"
            priority = table["priority_columns"]
            if not isinstance(priority, list) or not 1 <= len(priority) <= _MAX_PRIORITY_COLUMNS:
                raise ValueError(
                    f"'{field}' must contain 1 to {_MAX_PRIORITY_COLUMNS} column names in {path}"
                )
            names = [_text(name, field, path) for name in priority]
            if len(set(names)) != len(names):
                raise ValueError(f"'{field}' contains duplicate column names in {path}")
            normalized_table["priority_columns"] = names
        result["table"] = normalized_table
    if "chart" in source:
        fields = ("type", "x", "y")
        chart = _mapping(source["chart"], {*fields, "initially_open"}, "ui.chart", path)
        if any(key not in chart for key in fields):
            raise ValueError(f"'ui.chart' requires type, x and y in {path}")
        normalized_chart: dict[str, Any] = {
            key: _text(chart[key], f"ui.chart.{key}", path) for key in fields
        }
        if normalized_chart["type"] not in _CHARTS:
            raise ValueError(f"Unsupported chart type in 'ui.chart' in {path}")
        if "initially_open" in chart:
            if not isinstance(chart["initially_open"], bool):
                raise ValueError(f"'ui.chart.initially_open' must be a boolean in {path}")
            normalized_chart["initially_open"] = chart["initially_open"]
        result["chart"] = normalized_chart
    if "form" in source:
        form = _mapping(source["form"], {"order"}, "ui.form", path)
        normalized_form = {}
        if "order" in form:
            order = form["order"]
            if not isinstance(order, list) or any(not isinstance(name, str) for name in order):
                raise ValueError(f"'ui.form.order' must be a list of parameter names in {path}")
            if len(set(order)) != len(order) or any(name not in params for name in order):
                raise ValueError(f"'ui.form.order' contains duplicate or unknown parameters in {path}")
            normalized_form["order"] = list(order)
        result["form"] = normalized_form
    return result
