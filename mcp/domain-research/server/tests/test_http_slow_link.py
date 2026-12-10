import asyncio
import socket

import pytest
from app.http_io import upload_bytes

BODY_BYTES = 12 * 1024 * 1024
READ_BYTES = 64 * 1024
READ_PAUSE_SECONDS = 0.02


class SlowStorage:
    def __init__(self) -> None:
        self.complete_bodies: list[int] = []

    async def handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        headers = dict(
            line.split(":", 1)
            for line in head.decode("latin-1").split("\r\n")[1:]
            if ":" in line
        )
        expected = int(
            headers.get("Content-Length", headers.get("content-length", "0"))
        )
        received = 0
        while received < expected:
            chunk = await reader.read(READ_BYTES)
            if not chunk:
                writer.close()
                return
            received += len(chunk)
            await asyncio.sleep(READ_PAUSE_SECONDS)
        self.complete_bodies.append(received)
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
        await writer.drain()
        writer.close()


@pytest.mark.asyncio
async def test_upload_keeps_going_on_a_link_slower_than_the_request_timeout(
    monkeypatch,
):
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, READ_BYTES)
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    storage = SlowStorage()
    server = await asyncio.start_server(storage.handle, sock=listener)
    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("ALLOW_INSECURE_LOOPBACK", "true")
    monkeypatch.setenv("OBJECT_STORAGE_ALLOWED_ORIGINS", f"http://127.0.0.1:{port}")

    async with server:
        result = await upload_bytes(
            f"http://127.0.0.1:{port}/index",
            b"x" * BODY_BYTES,
            content_type="application/vnd.sqlite3",
        )

    assert result.size_bytes == BODY_BYTES
    assert storage.complete_bodies == [BODY_BYTES]
