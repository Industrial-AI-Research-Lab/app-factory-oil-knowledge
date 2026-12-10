import sqlite3

from app.collection.schema import create_statements, inspect_tables


def _created_columns():
    connection = sqlite3.connect(":memory:")
    try:
        for statement in create_statements():
            connection.execute(statement)
        return {
            table: [row[1] for row in connection.execute(f"PRAGMA table_info({table})")]
            for (table,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        }
    finally:
        connection.close()


def test_inspect_lists_exactly_the_columns_the_schema_creates():
    created = _created_columns()
    assert {table.name: table.columns for table in inspect_tables()} == {
        name: columns for name, columns in created.items() if name != "metadata"
    }


def test_metadata_table_is_created_but_not_listed_for_analysts():
    assert "metadata" in _created_columns()
    assert "metadata" not in {table.name for table in inspect_tables()}
