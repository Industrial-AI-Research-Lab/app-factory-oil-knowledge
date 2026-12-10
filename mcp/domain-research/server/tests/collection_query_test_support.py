import sqlite3

from app.collection.schema import create_statements


def collection_payload(tmp_path):
    path = tmp_path / "collection.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        for statement in create_statements():
            connection.execute(statement)
        connection.execute("PRAGMA user_version = 1")
        connection.executemany(
            "INSERT INTO metadata VALUES (?, ?)",
            [
                ("schema_version", "1"),
                ("ontology_id", '"demo"'),
                ("ontology_version", '"1.0.0"'),
                ("index_sha256", '"a"'),
                ("ontology_sha256", '"b"'),
                ("fact_batch_sha256s", "[]"),
                ("input_fingerprint", '"c"'),
            ],
        )
        connection.executemany(
            "INSERT INTO source_status VALUES (?, ?, ?, 'indexed')",
            [("source-a", "a.txt", "text/plain"), ("source-b", "b.txt", "text/plain")],
        )
        connection.executemany(
            "INSERT INTO fragments VALUES (?, ?, ?, ?)",
            [
                ("fragment-a", "source-a", "document", "alpha"),
                ("fragment-b", "source-b", "document", "beta"),
            ],
        )
        connection.executemany(
            "INSERT INTO nodes VALUES (?, ?, ?, ?, ?)",
            [
                ("node:one", "recipe", '{"name":"one"}', "source-a", "fragment-a"),
                ("node:two", "component", '{"name":"two"}', "source-b", "fragment-b"),
            ],
        )
        connection.execute(
            "INSERT INTO relations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "relation:one",
                "contains",
                "node:one",
                "recipe",
                "node:two",
                "component",
                "source-a",
                "fragment-a",
            ),
        )
        connection.commit()
    finally:
        connection.close()
    return path.read_bytes()


def recursive_metadata_payload(tmp_path):
    path = tmp_path / "recursive.sqlite3"
    connection = sqlite3.connect(path)
    try:
        connection.executescript("""
            PRAGMA user_version = 1;
            CREATE VIEW metadata AS
                WITH RECURSIVE counter(value) AS (
                    SELECT 1 UNION ALL SELECT value + 1 FROM counter
                )
                SELECT 'schema_version' AS key, '1' AS value_json FROM counter;
            """)
        connection.commit()
    finally:
        connection.close()
    return path.read_bytes()
