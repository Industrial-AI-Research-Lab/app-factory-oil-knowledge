"""Compensation deletes must not run on the budget a timed-out write has already spent."""

import time

from mcp_transport import s3_operations
from mcp_transport.s3_operations import S3WriteClient


def record_deadlines(monkeypatch):
    seen = []

    def fake_run_isolated(worker, payload, deadline, limit):
        seen.append((payload["operation"], deadline))
        return b'{"ok": true}'

    monkeypatch.setattr(s3_operations, "run_isolated", fake_run_isolated)
    return seen


def test_delete_gets_a_fresh_budget_after_the_write_budget_is_spent(monkeypatch):
    seen = record_deadlines(monkeypatch)
    client = S3WriteClient(timeout=15)
    client.deadline = time.monotonic() - 1

    client.delete_object(Bucket="b", Key="k")

    assert seen[0][1] > time.monotonic()


def test_writes_share_one_budget(monkeypatch):
    seen = record_deadlines(monkeypatch)
    client = S3WriteClient(timeout=15)

    client.put_object(Bucket="b", Key="k", Body=b"x")
    client.put_object(Bucket="b", Key="k2", Body=b"x")

    assert seen[0][1] == seen[1][1] == client.deadline


def test_cleanup_budget_never_exceeds_the_client_timeout(monkeypatch):
    seen = record_deadlines(monkeypatch)
    client = S3WriteClient(timeout=2)

    start = time.monotonic()
    client.delete_object(Bucket="b", Key="k")

    assert seen[0][1] <= start + 2 + 0.5
