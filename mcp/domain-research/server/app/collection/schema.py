"""The collection's tables, declared once: the builder creates them from this
and ``inspect_collection`` lists them from this, so the two cannot drift."""

from __future__ import annotations

from dataclasses import dataclass

from . import CollectionTable


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    ddl: str


@dataclass(frozen=True)
class TableSpec:
    name: str
    columns: tuple[ColumnSpec, ...]

    def create_statement(self) -> str:
        return f"CREATE TABLE {self.name} ({', '.join(column.ddl for column in self.columns)})"

    def listing(self) -> CollectionTable:
        return CollectionTable(self.name, [column.name for column in self.columns])


def _column(name: str, constraints: str) -> ColumnSpec:
    return ColumnSpec(name, f"{name} {constraints}")


# Creation order: every REFERENCES target precedes the table that names it.
TABLES = (
    TableSpec(
        "metadata",
        (_column("key", "TEXT PRIMARY KEY"), _column("value_json", "TEXT NOT NULL")),
    ),
    TableSpec(
        "source_status",
        (
            _column("source_id", "TEXT PRIMARY KEY"),
            _column("filename", "TEXT NOT NULL"),
            _column("content_type", "TEXT NOT NULL"),
            _column("status", "TEXT NOT NULL"),
        ),
    ),
    TableSpec(
        "fragments",
        (
            _column("fragment_id", "TEXT PRIMARY KEY"),
            _column("source_id", "TEXT NOT NULL REFERENCES source_status(source_id)"),
            _column("locator", "TEXT NOT NULL"),
            _column("text", "TEXT NOT NULL"),
        ),
    ),
    TableSpec(
        "nodes",
        (
            _column("node_id", "TEXT PRIMARY KEY"),
            _column("type_id", "TEXT NOT NULL"),
            _column("properties_json", "TEXT NOT NULL"),
            _column("source_id", "TEXT NOT NULL REFERENCES source_status(source_id)"),
            _column("fragment_id", "TEXT NOT NULL REFERENCES fragments(fragment_id)"),
        ),
    ),
    TableSpec(
        "relations",
        (
            _column("relation_id", "TEXT PRIMARY KEY"),
            _column("type_id", "TEXT NOT NULL"),
            _column("source_node_id", "TEXT NOT NULL REFERENCES nodes(node_id)"),
            _column("source_type_id", "TEXT NOT NULL"),
            _column("target_node_id", "TEXT NOT NULL REFERENCES nodes(node_id)"),
            _column("target_type_id", "TEXT NOT NULL"),
            _column("source_id", "TEXT NOT NULL REFERENCES source_status(source_id)"),
            _column("fragment_id", "TEXT NOT NULL REFERENCES fragments(fragment_id)"),
        ),
    ),
    TableSpec(
        "observations",
        (
            _column("observation_id", "TEXT PRIMARY KEY"),
            _column("type_id", "TEXT NOT NULL"),
            _column("subject_node_id", "TEXT NOT NULL REFERENCES nodes(node_id)"),
            _column("subject_type_id", "TEXT NOT NULL"),
            _column("value_json", "TEXT NOT NULL"),
            _column("unit", "TEXT"),
            _column("conditions_json", "TEXT NOT NULL"),
            _column("source_id", "TEXT NOT NULL REFERENCES source_status(source_id)"),
            _column("fragment_id", "TEXT NOT NULL REFERENCES fragments(fragment_id)"),
        ),
    ),
)
# The order analysts see: facts first, then the evidence tables. ``metadata``
# is the builder's own record and is read through inspect's dedicated fields.
INSPECT_ORDER = ("nodes", "relations", "observations", "fragments", "source_status")
_BY_NAME = {table.name: table for table in TABLES}


def create_statements() -> tuple[str, ...]:
    return tuple(table.create_statement() for table in TABLES)


def inspect_tables() -> list[CollectionTable]:
    return [_BY_NAME[name].listing() for name in INSPECT_ORDER]
