"""Read and write use the configured endpoint, with the bucket in the path."""

from urllib.parse import urlsplit

import pytest
from test_support.s3 import StopBeforeNetwork
from works_csv_adapter import storage
from mcp_transport import s3_worker
from works_csv_adapter.config import S3_RESULT_BUCKET, WORKS_CSV_ALLOWED_S3_BUCKETS


def test_download_keeps_the_bucket_in_the_request_path(s3_requests, wait_seconds):
    bucket, key = "test-input", "table.csv"
    client = s3_worker.create_client(wait_seconds)

    with pytest.raises(StopBeforeNetwork):
        client.get_object(Bucket=bucket, Key=key)

    (request,) = s3_requests.requests
    assert urlsplit(request.url).netloc == urlsplit(s3_requests.endpoint).netloc
    assert urlsplit(request.url).path == f"/{bucket}/{key}"


def test_upload_keeps_the_bucket_in_the_request_path(s3_requests):
    bucket = "test-results"
    environment = {S3_RESULT_BUCKET: bucket, WORKS_CSV_ALLOWED_S3_BUCKETS: bucket}

    with pytest.raises(RuntimeError, match="^E_UPLOAD_FAILED$"):
        storage.upload_normalized_csv("id;name\nwork;test\n", environ=environment)

    (request,) = s3_requests.requests
    assert urlsplit(request.url).netloc == urlsplit(s3_requests.endpoint).netloc
    assert urlsplit(request.url).path.startswith(f"/{bucket}/")
