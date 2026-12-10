import sqlite3

from app.documents.index import index_documents_impl


async def build_single_document(
    httpx_mock,
    payload: bytes,
    *,
    content_type: str,
    filename: str,
) -> bytes:
    httpx_mock.add_response(url="https://objects.test/source", content=payload)
    httpx_mock.add_response(method="PUT", url="https://objects.test/index-upload")
    await index_documents_impl(
        [
            {
                "source_id": "source",
                "filename": filename,
                "content_type": content_type,
                "url": "https://objects.test/source",
            }
        ],
        "https://objects.test/index-upload",
    )
    return next(
        request.content
        for request in reversed(httpx_mock.get_requests())
        if request.method == "PUT"
    )


def invalid_index_bytes(
    tmp_path, *, text, metadata_json: str = "{}", with_fts: bool = False
) -> bytes:
    """An index whose one fragment row breaks the column contract the readers
    rely on (non-text ``text``, non-object metadata), for the DOCUMENT_INDEX_INVALID paths.
    """
    index_path = tmp_path / "invalid.sqlite3"
    connection = sqlite3.connect(index_path)
    try:
        connection.executescript(
            "CREATE TABLE index_metadata(schema_version INTEGER);"
            "INSERT INTO index_metadata VALUES(1);"
            "CREATE TABLE sources(source_id, filename, content_type, metadata_json);"
            "CREATE TABLE fragments("
            "fragment_id, source_id, locator, text, text_sha256, metadata_json);"
            "PRAGMA user_version=1;"
        )
        connection.execute(
            "INSERT INTO sources VALUES (?, ?, ?, ?)",
            ("source", "source.txt", "text/plain", "{}"),
        )
        connection.execute(
            "INSERT INTO fragments VALUES (?, ?, ?, ?, ?, ?)",
            ("a" * 64, "source", "document", text, "0" * 64, metadata_json),
        )
        if with_fts:
            connection.execute(
                "CREATE VIRTUAL TABLE fragment_search USING fts5("
                "fragment_id UNINDEXED, text, tokenize='unicode61')"
            )
            connection.execute(
                "INSERT INTO fragment_search VALUES (?, ?)", ("a" * 64, "searchable")
            )
        connection.commit()
    finally:
        connection.close()
    return index_path.read_bytes()
