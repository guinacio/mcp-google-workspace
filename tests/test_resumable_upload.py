"""A resumable upload of several chunks finishes over the server's own Google transport."""

from __future__ import annotations

from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
from types import SimpleNamespace
from typing import Any

import anyio
from googleapiclient.http import MediaIoBaseUpload
import pytest

from mcp_google_workspace.auth import google_auth
from mcp_google_workspace.drive.tools import files as drive_files

CHUNK = 256 * 1024  # the smallest chunk Google accepts


class UploadServer(ThreadingHTTPServer):
    """Speaks Google's resumable protocol: 308 with a Range and no Location until the last byte."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_port}"
        self.ranges: list[str] = []
        self.received = b""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: UploadServer

    def _answer(self, status: int, headers: dict[str, str], body: bytes = b"") -> None:
        self.send_response(status)
        for name, value in {**headers, "Content-Length": str(len(body))}.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self._answer(200, {"Location": f"{self.server.url}/session"})

    def do_PUT(self) -> None:
        self.server.received += self.rfile.read(int(self.headers["Content-Length"]))
        self.server.ranges.append(self.headers["Content-Range"])
        total = int(self.headers["Content-Range"].rsplit("/", 1)[1])
        if len(self.server.received) < total:
            self._answer(308, {"Range": f"bytes=0-{len(self.server.received) - 1}"})
        else:
            self._answer(200, {"Content-Type": "application/json"}, b'{"id": "file-1"}')

    def log_message(self, *_args: Any) -> None:
        pass


@pytest.fixture
def server() -> Iterator[UploadServer]:
    running = UploadServer()
    threading.Thread(target=running.serve_forever, daemon=True).start()
    yield running
    running.shutdown()
    running.server_close()


class _Progress:
    def __init__(self) -> None:
        self.reported: list[int] = []

    async def report_progress(self, progress: int, _total: int, _message: str) -> None:
        self.reported.append(progress)


def test_an_upload_of_several_chunks_finishes(server: UploadServer) -> None:
    data = bytes(range(256)) * (CHUNK // 256) * 2 + b"the end"
    credentials = SimpleNamespace(before_request=lambda *_args: None)
    request = google_auth.RetryingHttpRequest(
        google_auth._build_authorized_http(
            credentials, SimpleNamespace(http_timeout_seconds=5), "drive"  # type: ignore[arg-type]
        ),
        lambda _response, content: json.loads(content),
        f"{server.url}/upload",
        method="POST",
        body="{}",
        methodId="drive.files.create",
        resumable=MediaIoBaseUpload(io.BytesIO(data), "application/octet-stream", chunksize=CHUNK, resumable=True),
    )
    progress = _Progress()

    result = anyio.run(
        drive_files._execute_resumable_upload_with_progress, request, progress, "Uploading"
    )

    assert result == {"id": "file-1"}
    assert server.received == data
    total = len(data)
    assert server.ranges == [
        f"bytes 0-{CHUNK - 1}/{total}",
        f"bytes {CHUNK}-{2 * CHUNK - 1}/{total}",
        f"bytes {2 * CHUNK}-{total - 1}/{total}",
    ]
    assert progress.reported == [49, 99, 100]
