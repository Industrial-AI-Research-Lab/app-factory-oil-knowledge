
from test_support.s3 import S3PublicationContract


class TestPublication(S3PublicationContract):
    worker_module = "mcp_transport.s3_operations_worker"
