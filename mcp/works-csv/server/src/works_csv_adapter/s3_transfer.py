
from threading import BoundedSemaphore

from .config import MAX_S3_TRANSFERS
from mcp_transport.s3_transfer import S3TransferFailed, S3TransferTooLarge, download_s3 as _download

_SLOTS = BoundedSemaphore(MAX_S3_TRANSFERS)


def download_s3(bucket, key, deadline, limit):
    return _download(bucket, key, deadline, limit, slots=_SLOTS)
