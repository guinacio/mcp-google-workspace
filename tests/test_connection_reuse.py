"""Reads reuse open connections; writes never do and are never resent (auth/connections.py)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
import socket
import threading
from types import SimpleNamespace
from typing import Any

from google.auth.exceptions import RefreshError
import httplib2
import pytest
from urllib3.util import wait_for_read

from mcp_google_workspace.auth import connections, google_auth
from mcp_google_workspace.auth.connections import ReusingHttp

OK = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}"
UNAUTHORIZED = b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 2\r\n\r\n{}"


class Server:
    """A keep-alive HTTP server that records which connection each request came in on.

    ``reply(connection_number, request_number_on_it, request)`` returns the raw
    answer; ``b""`` hangs up without one.
    """

    def __init__(self) -> None:
        self.requests: list[tuple[int, str]] = []
        self.sockets: list[socket.socket] = []
        self.reply: Callable[[int, int, str], bytes] = lambda _c, _n, _r: OK
        self.close_after_reply = False
        self.closed = threading.Event()
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._listener.getsockname()[1]}/x"
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        number = 0
        while True:
            try:
                sock, _ = self._listener.accept()
            except OSError:
                return
            number += 1
            self.sockets.append(sock)
            threading.Thread(target=self._serve, args=(sock, number), daemon=True).start()

    def _serve(self, sock: socket.socket, number: int) -> None:
        count = 0
        with sock, sock.makefile("rb") as stream:
            while True:
                lines = []
                try:
                    while (line := stream.readline()) not in (b"\r\n", b""):
                        lines.append(line.decode())
                except OSError:
                    return
                if not lines:
                    return
                head = "".join(lines)
                length = next((int(v.split(":")[1]) for v in lines if v.lower().startswith("content-length")), 0)
                stream.read(length)
                count += 1
                self.requests.append((number, head))
                answer = self.reply(number, count, head)
                if not answer:
                    return
                sock.sendall(answer)
                if self.close_after_reply:
                    break
        self.closed.set()

    @property
    def used(self) -> list[int]:
        return [number for number, _ in self.requests]

    def stop(self) -> None:
        self._listener.close()


@pytest.fixture
def server() -> Iterator[Server]:
    connections._POOL.clear()
    running = Server()
    yield running
    connections._POOL.clear()
    running.stop()


def get(server: Server, **kwargs: Any) -> Any:
    # A new transport each time, as every Google request builds one.
    return ReusingHttp(timeout=5, **kwargs).request(server.url)


def test_reads_from_separate_transports_share_a_connection(server) -> None:
    for _ in range(3):
        assert get(server)[1] == b"{}"
    assert server.used == [1, 1, 1]


def test_threads_never_share_a_connection_even_through_one_transport(server) -> None:
    transport = ReusingHttp(timeout=5)
    transport.request(server.url)
    other = threading.Thread(target=transport.request, args=(server.url,))
    other.start()
    other.join()
    transport.request(server.url)
    assert server.used == [1, 2, 1]


@pytest.mark.parametrize("method", ["POST", "PATCH", "PUT", "DELETE"])
def test_a_write_does_not_use_the_open_connection(server, method) -> None:
    get(server)
    ReusingHttp(timeout=5).request(server.url, method, body="{}")
    get(server)
    assert server.used == [1, 2, 1]


@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_a_write_without_an_answer_is_sent_once(server, method) -> None:
    server.reply = lambda _c, _n, _r: b""
    with pytest.raises(ConnectionResetError):
        ReusingHttp(timeout=5).request(server.url, method, body="{}")
    assert len(server.requests) == 1


def test_plain_httplib2_would_have_sent_that_write_twice(server) -> None:
    """Why ``_AnsweredOnce`` exists; when this fails, httplib2 changed and it can go."""
    server.reply = lambda _c, _n, _r: b""
    with pytest.raises(Exception):
        httplib2.Http(timeout=5).request(server.url, "POST", body="{}")
    assert len(server.requests) > 1


def test_the_gmail_send_method_is_sent_once_through_the_real_client(server, monkeypatch) -> None:
    monkeypatch.setattr(google_auth, "get_runtime_settings", lambda: SimpleNamespace(http_retries=3))
    server.reply = lambda _c, _n, _r: b""
    request = google_auth.RetryingHttpRequest(
        authorized("a"), lambda _r, content: content, server.url, method="POST", body="{}",
        methodId="gmail.users.messages.send",
    )
    with pytest.raises(ConnectionResetError):
        request.execute()
    assert len(server.requests) == 1


def test_a_connection_the_server_closed_is_replaced(server) -> None:
    server.close_after_reply = True
    get(server)
    assert server.closed.wait(5)
    get(server)
    assert server.used == [1, 2]


@pytest.mark.parametrize(
    "broken", [b"", b"HTTP/1.1 200 OK\r\nContent-Length: 99\r\n\r\ncut"], ids=["no answer", "cut answer"]
)
def test_a_read_that_fails_on_an_open_connection_starts_over_on_a_new_one(server, broken) -> None:
    def reply(connection: int, count: int, _request: str) -> bytes:
        if (connection, count) != (1, 2):
            return OK
        server.close_after_reply = True
        return broken

    server.reply = reply
    get(server)
    assert get(server)[1] == b"{}"
    assert server.used == [1, 1, 2]


def test_a_reset_on_an_open_connection_starts_over(server, monkeypatch) -> None:
    get(server)
    (connection, _, _), = connections._POOL._idle.values()

    def reset(*_args: Any, **_kwargs: Any) -> None:
        raise ConnectionResetError

    monkeypatch.setattr(connection, "request", reset)
    assert get(server)[1] == b"{}"
    assert server.used == [1, 2]


def test_a_timeout_is_not_repeated_and_drops_the_connection(server) -> None:
    release = threading.Event()

    def slow(connection: int, count: int, _request: str) -> bytes:
        if (connection, count) == (1, 2):
            release.wait(10)
        return OK

    server.reply = slow
    transport = ReusingHttp(timeout=0.3)
    transport.request(server.url)
    with pytest.raises(TimeoutError):
        transport.request(server.url)
    assert server.used == [1, 1]
    transport.request(server.url)
    release.set()
    assert server.used == [1, 1, 2]


def test_stray_bytes_are_never_taken_for_the_next_answer(server) -> None:
    get(server)
    (connection, _, _), = connections._POOL._idle.values()
    server.sockets[0].sendall(OK.replace(b"{}", b"no"))
    assert wait_for_read(connection.sock, timeout=5)
    assert get(server)[1] == b"{}"
    assert server.used == [1, 2]


@pytest.mark.parametrize("shift", [connections.MAX_IDLE_SECONDS, -5])
def test_an_idle_connection_expires(server, monkeypatch, shift) -> None:
    now = [1_000_000.0]
    monkeypatch.setattr(connections.time, "time", lambda: now[0])
    get(server)
    now[0] += shift
    get(server)
    assert server.used == [1, 2]


def test_another_timeout_setting_gets_its_own_connection(server) -> None:
    get(server)
    ReusingHttp(timeout=6).request(server.url)
    assert server.used == [1, 2]


def test_a_thread_keeps_a_bounded_number_of_connections(server) -> None:
    others = [Server() for _ in range(connections.MAX_CONNECTIONS_PER_THREAD)]
    try:
        for one in (server, *others):
            get(one)
        assert len(connections._POOL._idle) == connections.MAX_CONNECTIONS_PER_THREAD
        get(server)  # the oldest one was closed
        assert server.used == [1, 2]
    finally:
        for one in others:
            one.stop()


def test_a_redirected_read_keeps_working(server) -> None:
    location = server.url.replace("/x", "/y").encode()
    moved = b"HTTP/1.1 302 Found\r\nContent-Length: 0\r\nLocation: " + location + b"\r\n\r\n"
    server.reply = lambda _c, _n, request: moved if " /x " in request else OK
    assert get(server)[1] == b"{}"
    assert get(server)[1] == b"{}"


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


class Credentials:
    def __init__(self, token: str, refreshed: str | None = None) -> None:
        self.token = token
        self.refreshed = refreshed

    def before_request(self, _request: Any, _method: str, _url: str, headers: dict[str, str]) -> None:
        headers["authorization"] = f"Bearer {self.token}"

    def refresh(self, _request: Any) -> None:
        if self.refreshed is None:
            raise RefreshError("invalid_grant")
        self.token = self.refreshed


def authorized(token: str, refreshed: str | None = None) -> Any:
    settings = SimpleNamespace(http_timeout_seconds=5)
    return google_auth._build_authorized_http(Credentials(token, refreshed), settings, "gmail")  # type: ignore[arg-type]


def tokens(server: Server) -> list[str]:
    return [line.split()[-1] for _, head in server.requests for line in head.splitlines() if "earer" in line]


def test_accounts_share_a_connection_but_never_a_token(server) -> None:
    for token in ("ana", "bob", "ana"):
        authorized(token).request(server.url)
    assert server.used == [1, 1, 1]
    assert tokens(server) == ["ana", "bob", "ana"]


def test_a_refreshed_token_is_used_on_the_open_connection(server) -> None:
    server.reply = lambda _c, _n, request: UNAUTHORIZED if "Bearer old" in request else OK
    response, _ = authorized("old", "new").request(server.url)
    assert response.status == 200
    assert tokens(server) == ["old", "new"]


def test_a_revoked_account_fails_alone(server) -> None:
    server.reply = lambda _c, _n, request: UNAUTHORIZED if "Bearer revoked" in request else OK
    authorized("ana").request(server.url)
    with pytest.raises(RefreshError):
        authorized("revoked").request(server.url)
    assert authorized("ana").request(server.url)[0].status == 200
    assert tokens(server) == ["ana", "revoked", "ana"]
