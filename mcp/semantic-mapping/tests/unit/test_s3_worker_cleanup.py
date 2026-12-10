"""Semantic SDK worker preserves outcomes when closing its client fails."""

from test_support.workers import S3CleanupContract


class TestS3Cleanup(S3CleanupContract):
    worker_module = "mcp_transport.s3_operations_worker"
