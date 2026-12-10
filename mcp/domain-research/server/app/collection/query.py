from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import asdict
from pathlib import Path

from ..artifact_cache import local_artifact
from ..config import Settings
from ..errors import ToolFailure
from ..http_io import upload_bytes
from ..json_codec import canonical_json_bytes
from . import (
    InspectCollectionResult,
    QueryCollectionResult,
    QueryRows,
    QueryUpload,
)
from .connection import QUERY_NOT_EXECUTED, opened_collection
from .query_inputs import sql_parameters, sql_statement
from .results import source_refs, typed_row
from .schema import inspect_tables

INPUT_CHECKSUM_KEYS = (
    "index_sha256",
    "ontology_sha256",
    "fact_batch_sha256s",
    "input_fingerprint",
)


async def inspect_collection_impl(
    collection_url: str, expected_collection_sha256: str | None = None
) -> InspectCollectionResult:
    settings = Settings.from_env()
    async with local_artifact(
        collection_url,
        max_bytes=settings.max_download_bytes,
        expected_sha256=expected_collection_sha256,
    ) as collection:
        return await asyncio.to_thread(
            inspect_rows,
            collection.path,
            collection.sha256,
            settings.sqlite_operation_budget,
            settings.sqlite_max_value_bytes,
        )


async def query_collection_impl(
    collection_url: str,
    sql: object,
    parameters: object = None,
    max_rows: int = 200,
    result_upload_url: str | None = None,
    expected_collection_sha256: str | None = None,
) -> QueryCollectionResult:
    settings = Settings.from_env()
    statement = sql_statement(sql)
    values = sql_parameters(parameters)
    if (
        isinstance(max_rows, bool)
        or not isinstance(max_rows, int)
        or not 1 <= max_rows <= settings.max_query_rows
    ):
        raise ToolFailure(
            "INPUT_INVALID", f"max_rows must be between 1 and {settings.max_query_rows}"
        )
    async with local_artifact(
        collection_url,
        max_bytes=settings.max_download_bytes,
        expected_sha256=expected_collection_sha256,
    ) as collection:
        rows = await asyncio.to_thread(
            query_rows,
            collection.path,
            statement,
            values,
            max_rows,
            settings.sqlite_operation_budget,
            settings.sqlite_max_value_bytes,
        )
    upload = QueryUpload(
        collection_sha256=collection.sha256,
        sql=statement,
        parameters=values,
        columns=rows.columns,
        rows=rows.rows,
        truncated=rows.truncated,
        source_refs=rows.source_refs,
    )
    sha256 = size_bytes = None
    if result_upload_url is not None:
        uploaded = await upload_bytes(
            result_upload_url,
            canonical_json_bytes(asdict(upload)),
            content_type="application/json",
        )
        sha256, size_bytes = uploaded.sha256, uploaded.size_bytes
    return QueryCollectionResult(
        **upload.__dict__, sha256=sha256, size_bytes=size_bytes
    )


def inspect_rows(
    path: Path, collection_sha256: str, operation_budget: int, max_value_bytes: int
) -> InspectCollectionResult:
    with opened_collection(path, operation_budget, max_value_bytes) as (connection, _):
        metadata = {
            key: json.loads(value)
            for key, value in connection.execute("SELECT key, value_json FROM metadata")
        }
        tables = inspect_tables()
        counts = {
            table.name: connection.execute(
                f"SELECT COUNT(*) FROM {table.name}"
            ).fetchone()[0]
            for table in tables
        }
        if "entity_merge" in metadata:
            counts["merged_entities"] = metadata["merged_entity_count"]
            counts["property_conflicts"] = len(metadata["entity_property_conflicts"])
        return InspectCollectionResult(
            schema_version=metadata["schema_version"],
            ontology_id=metadata["ontology_id"],
            ontology_version=metadata["ontology_version"],
            input_checksums={key: metadata[key] for key in INPUT_CHECKSUM_KEYS},
            counts=counts,
            tables=tables,
            collection_sha256=collection_sha256,
        )


def query_rows(
    path: Path,
    sql: str,
    parameters: list[str | int | float | None],
    max_rows: int,
    operation_budget: int,
    max_value_bytes: int,
) -> QueryRows:
    with opened_collection(
        path, operation_budget, max_value_bytes, failure=QUERY_NOT_EXECUTED
    ) as (connection, _):
        # Closing the connection alone leaves the file open until an unfinished
        # cursor is collected; a failure raised between execute and fetch kept it.
        with contextlib.closing(connection.execute(sql, parameters)) as cursor:
            columns = [description[0] for description in cursor.description or ()]
            if len(columns) != len(set(columns)):
                raise ToolFailure(
                    "SQLITE_QUERY_INVALID",
                    "SQLite query result has duplicate column labels",
                )
            fetched = cursor.fetchmany(max_rows + 1)
        truncated = len(fetched) > max_rows
        rows = [typed_row(columns, row) for row in fetched[:max_rows]]
        return QueryRows(columns, rows, truncated, source_refs(columns, rows))
