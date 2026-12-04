"""A saved report's settings, independent of the language (DATA_MODEL_REPORTS.md
§30). Perspective names a column by the label it shows, which depends on the
administrator's language, and so do filter values such as an engagement
stage. So a report is stored with stable references instead: a column as
`col:<key>`, a translated value as `val:<key>`. `to_stored` turns what the
viewer's `save()` gave (in the current language) into that; `to_viewer`
turns it back for the current language, and drops what refers to a column
the dataset doesn't have any more (a report never breaks on a changed
dataset; the page says what was dropped)."""

import json
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .datasets.base import COMMON_VALUES, DIMENSION, Dataset

if TYPE_CHECKING:
    from dojos.models import Dojo

COLUMN = "col:"
VALUE = "val:"
MAX_BYTES = 64 * 1024

# Settings the site decides itself, never stored with a report: the theme
# follows the site's, the title is the report's name, the table is the
# page's one table of figures.
NOT_STORED = ("theme", "title", "settings", "table")

# The keys whose value is a list of column names.
COLUMN_LISTS = ("columns", "group_by", "split_by")
# The keys whose value is a dict keyed by column name.
COLUMN_DICTS = ("aggregates", "columns_config", "plugin_config")


class ConfigError(ValueError):
    pass


def parse(raw: str) -> dict[str, Any]:
    """The viewer's JSON from a form, checked for size and shape."""
    if len(raw.encode()) > MAX_BYTES:
        raise ConfigError("too large")
    try:
        config = json.loads(raw)
    except ValueError as error:
        raise ConfigError("not JSON") from error
    if not isinstance(config, dict):
        raise ConfigError("not an object")
    return config


class _Names:
    def __init__(self, dataset: Dataset, dropped: frozenset[str] = frozenset()):
        self.dataset = dataset
        self.key_of = {str(column.label): column.key for column in dataset.columns}
        self.label_of = {column.key: str(column.label) for column in dataset.columns if column.key not in dropped}

    def value_key(self, column_key: str, label: Any) -> Any:
        if not isinstance(label, str):
            return label
        column = next((c for c in self.dataset.columns if c.key == column_key), None)
        if column is None or column.kind != DIMENSION:
            return label
        for key, value_label in {**COMMON_VALUES, **column.values}.items():
            if str(value_label) == label:
                return VALUE + key
        return label

    def value_label(self, column_key: str, stored: Any) -> Any:
        if not isinstance(stored, str) or not stored.startswith(VALUE):
            return stored
        return self.dataset.column(column_key).value_label(stored[len(VALUE) :])


def to_stored(config: dict[str, Any], dataset: Dataset) -> dict[str, Any]:
    names = _Names(dataset)

    def ref(name: Any) -> Any:
        return COLUMN + names.key_of[name] if isinstance(name, str) and name in names.key_of else name

    stored = _map_columns({key: value for key, value in config.items() if key not in NOT_STORED}, ref)
    if isinstance(stored.get("filter"), list):
        stored["filter"] = [_stored_filter(item, names) for item in stored["filter"]]
    if isinstance(stored.get("expressions"), dict):
        stored["expressions"] = {
            name: _replace_quoted(expression, {label: COLUMN + key for label, key in names.key_of.items()})
            for name, expression in stored["expressions"].items()
            if isinstance(expression, str)
        }
    return stored


def _stored_filter(item: Any, names: _Names) -> Any:
    """A filter [column label, operator, value(s), ...] with the column and
    its values as references."""
    if not (isinstance(item, list) and len(item) >= 3 and item[0] in names.key_of):
        return item
    column_key = names.key_of[item[0]]
    value = item[2]
    value = (
        [names.value_key(column_key, v) for v in value]
        if isinstance(value, list)
        else names.value_key(column_key, value)
    )
    return [COLUMN + column_key, item[1], value, *item[3:]]


def to_viewer(
    stored: dict[str, Any], dataset: Dataset, dojo: "Dojo | None" = None
) -> tuple[dict[str, Any], list[str]]:
    """The config for `viewer.restore()` in the current language, and the
    column keys it referred to that the dataset doesn't have any more."""
    # On one dojo's figures the dojo column isn't there (Dataset.columns_for):
    # what refers to it is left out without a notice.
    dropped = frozenset({dataset.dojo_column}) if dojo is not None else frozenset()
    names = _Names(dataset, dropped)
    missing: list[str] = []

    def known(name: Any) -> bool:
        if isinstance(name, str) and name.startswith(COLUMN):
            if name[len(COLUMN) :] in names.label_of:
                return True
            missing.append(name[len(COLUMN) :])
            return False
        return True

    def label(name: Any) -> Any:
        return names.label_of[name[len(COLUMN) :]] if isinstance(name, str) and name.startswith(COLUMN) else name

    config = _map_columns(dict(stored), label, known)
    if isinstance(config.get("filter"), list):
        config["filter"] = [
            _viewer_filter(item, names, label) for item in config["filter"] if not _refers_to_unknown(item, known)
        ]
    if isinstance(config.get("expressions"), dict):
        expressions = {}
        for name, expression in config["expressions"].items():
            refs = _quoted_refs(expression)
            if all(known(ref) for ref in refs):
                expressions[name] = _replace_quoted(expression, {ref: label(ref) for ref in refs})
        config["expressions"] = expressions
    return config, sorted(set(missing) - dropped)


def _map_columns(
    config: dict[str, Any], rename: Callable[[Any], Any], keep: Callable[[Any], bool] = lambda name: True
) -> dict[str, Any]:
    """Every column named in the column lists, the column settings and the
    sort, renamed; those `keep` refuses left out."""
    for key in COLUMN_LISTS:
        if isinstance(config.get(key), list):
            config[key] = [rename(name) for name in config[key] if keep(name)]
    for key in COLUMN_DICTS:
        if isinstance(config.get(key), dict):
            config[key] = {rename(name): value for name, value in config[key].items() if keep(name)}
    if isinstance(config.get("sort"), list):
        config["sort"] = [
            [rename(item[0]), *item[1:]] if isinstance(item, list) and item else item
            for item in config["sort"]
            if not (isinstance(item, list) and item and not keep(item[0]))
        ]
    return config


def _is_column_filter(item: Any) -> bool:
    return isinstance(item, list) and len(item) >= 3 and isinstance(item[0], str) and item[0].startswith(COLUMN)


def _refers_to_unknown(item: Any, known: Callable[[Any], bool]) -> bool:
    return _is_column_filter(item) and not known(item[0])


def _viewer_filter(item: Any, names: _Names, label: Callable[[Any], Any]) -> Any:
    """A stored filter with its column's and values' labels in the current language."""
    if not _is_column_filter(item):
        return item
    column_key = item[0][len(COLUMN) :]
    value = item[2]
    value = (
        [names.value_label(column_key, v) for v in value]
        if isinstance(value, list)
        else names.value_label(column_key, value)
    )
    return [label(item[0]), item[1], value, *item[3:]]


def _replace_quoted(expression: str, mapping: dict[str, str]) -> str:
    """Replace "name" (a column reference inside a Perspective expression)."""
    for old, new in mapping.items():
        expression = expression.replace(f'"{old}"', f'"{new}"')
    return expression


def _quoted_refs(expression: str) -> list[str]:
    parts = expression.split('"')
    return [part for part in parts[1::2] if part.startswith(COLUMN)]
