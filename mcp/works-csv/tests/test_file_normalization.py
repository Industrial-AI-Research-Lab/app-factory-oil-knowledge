"""File uploads have an independent byte cap and share strict row validation."""
import csv
import io
import time

import pytest

from works_csv_adapter import file_normalization, storage
from works_csv_adapter.parser import parse_csv_content

HEADER = "activity_id;activity_name;volume;measurement\n"


def upload_to_memory(target):
    return target.read()


def test_large_file_keeps_rows_and_inline_limit():
    content = HEADER + "".join(f"A{i};{'Работа' * 40};1;m2\n" for i in range(960))
    assert len(content) > 200_000
    with pytest.raises(ValueError, match="E_LIMIT_CONTENT"):
        parse_csv_content(content)
    payload, count, dialect = file_normalization.normalize_upload(
        content, deadline=time.monotonic() + 30, upload=upload_to_memory,
    )
    rows = list(csv.DictReader(io.StringIO(payload.decode()), delimiter=dialect))
    assert count == len(rows) == 960
    assert rows[-1]["activity_id"] == "A959"
    assert rows[0]["activity_name"] == "Работа" * 40


def test_duplicate_near_end_never_uploads():
    content = HEADER + "A1;one;1;m\nA2;two;2;m\nA1;duplicate;3;m\n"
    calls = []
    with pytest.raises(ValueError, match="E_DUPLICATE_ID"):
        file_normalization.normalize_upload(content, deadline=float("inf"), upload=lambda stream: calls.append(stream))
    assert calls == []


def test_output_byte_limit_is_independent_of_character_count(monkeypatch):
    monkeypatch.setattr(file_normalization, "MAX_DOWNLOAD_BYTES", 100)
    calls = []
    with pytest.raises(ValueError, match="E_LIMIT_DOWNLOAD"):
        file_normalization.normalize_upload(
            HEADER + f"A1;{'Ж' * 50};1;m\n", deadline=float("inf"), upload=lambda stream: calls.append(stream),
        )
    assert calls == []


def test_expired_budget_does_not_publish():
    with pytest.raises(ValueError, match="E_DOWNLOAD_FAILED"):
        file_normalization.normalize_upload(HEADER + "A1;one;1;m\n", deadline=0, upload=lambda _: pytest.fail("uploaded"))


def test_binary_file_is_uploaded_without_converting_to_whole_bytes():
    payload = io.BytesIO(b"activity_id;activity_name;volume;measurement\nA1;one;1;m\n")

    class Client:
        def put_object(self, **kwargs):
            assert kwargs["Body"] is payload
            assert kwargs["Body"].read().endswith(b"A1;one;1;m\n")

        def generate_presigned_url(self, *args, **kwargs):
            return "https://files.invalid/output.csv"

    result = storage.upload_normalized_csv(
        payload, environ={"S3_RESULT_BUCKET": "results", "WORKS_CSV_ALLOWED_S3_BUCKETS": "results"}, s3_client=Client(),
    )
    assert result == "https://files.invalid/output.csv"
