"""HTTP transport for Google API calls that keeps connections open between reads.

A new transport is built for every Google request, and with plain ``httplib2``
that also meant a new TCP and TLS handshake each time. Here ``GET`` requests
take an open connection from a small pool instead:

* **Per thread.** ``httplib2`` connections are not thread-safe. The pool is
  looked up when a request runs, not when the transport is built, because the
  chunks of one download can run on different worker threads.
* **No identity.** The pool holds sockets only. Credentials stay on the
  request that uses them (``AuthorizedHttp`` adds the header), so accounts,
  refreshed tokens and revoked grants never meet here.
* **Only clean connections go back.** After any error the connection is
  closed. One that sat idle too long, was closed by the server or has unread
  bytes is dropped before use.
* **Writes never use it.** Every other method runs on a connection private to
  its transport, and a ``POST`` or ``PATCH`` is never resent by ``httplib2``,
  which would otherwise repeat it when the server hangs up without an answer:
  the message may already have been sent. Which calls may be retried is
  decided in one place, ``common/repeat_safety.py``.
"""

from __future__ import annotations

import http.client
import socket
import ssl
import threading
import time
from typing import Any, Final
from urllib.parse import urlsplit

import httplib2
from urllib3.util import wait_for_read

#: Longest pause after which a connection is still used. Routers and VPNs drop
#: idle connections silently, and a request on such a one hangs.
MAX_IDLE_SECONDS: Final[float] = 60.0
#: Connections (one per host) a thread keeps.
MAX_CONNECTIONS_PER_THREAD: Final[int] = 4

#: TCP keep-alive probes that expose a silently dropped connection while it is
#: idle. Names missing on a platform are skipped.
_KEEPALIVE_OPTIONS: Final = (("TCP_KEEPIDLE", 10), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3))
_NEVER_RESENT: Final = frozenset({"POST", "PATCH"})


class _AnsweredOnce:
    """Reports a missing answer as a connection error, which ``httplib2`` does not resend after."""

    def getresponse(self) -> http.client.HTTPResponse:
        try:
            return super().getresponse()  # type: ignore[misc]
        except http.client.BadStatusLine as exc:
            raise ConnectionResetError("The server closed the connection without an answer.") from exc


class _HTTPOnce(_AnsweredOnce, httplib2.HTTPConnectionWithTimeout):
    pass


class _HTTPSOnce(_AnsweredOnce, httplib2.HTTPSConnectionWithTimeout):
    pass


def _enable_keepalive(sock: socket.socket) -> None:
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in _KEEPALIVE_OPTIONS:
            option = getattr(socket, name, None)
            if option is not None:
                sock.setsockopt(socket.IPPROTO_TCP, option, value)
    except OSError:  # an optional protection; the idle limit still applies
        pass


def _is_clean(connection: http.client.HTTPConnection) -> bool:
    """Whether an idle connection is open and has nothing to read (a close is readable too)."""
    sock = connection.sock
    if sock is None:
        return False
    try:
        if isinstance(sock, ssl.SSLSocket) and sock.pending():
            return False
        return not wait_for_read(sock, timeout=0)
    except (OSError, ValueError):
        return False


class _ThreadPool(threading.local):
    """The idle connections of the current thread, least recently used first."""

    def __init__(self) -> None:
        self._idle: dict[str, tuple[http.client.HTTPConnection, float, float]] = {}

    def take(self, key: str, timeout: float) -> dict[str, http.client.HTTPConnection]:
        """Remove and return the connection to ``key``, or nothing when none is usable."""
        # Wall clock: a monotonic one may stand still while a laptop sleeps.
        now = time.time()
        for name, (connection, _, since) in list(self._idle.items()):
            if not 0 <= now - since < MAX_IDLE_SECONDS:
                del self._idle[name]
                connection.close()
        entry = self._idle.pop(key, None)
        if entry is None:
            return {}
        connection, connection_timeout, _ = entry
        if connection_timeout != timeout or not _is_clean(connection):
            connection.close()
            return {}
        return {key: connection}

    def give_back(self, connections: dict[str, http.client.HTTPConnection], timeout: float) -> None:
        for key, connection in connections.items():
            if connection.sock is None:  # the server asked to close it
                continue
            _enable_keepalive(connection.sock)
            replaced = self._idle.pop(key, None)
            if replaced is not None:
                replaced[0].close()
            self._idle[key] = (connection, timeout, time.time())
        while len(self._idle) > MAX_CONNECTIONS_PER_THREAD:
            self._idle.pop(next(iter(self._idle)))[0].close()

    def clear(self) -> None:
        while self._idle:
            self._idle.popitem()[1][0].close()


_POOL = _ThreadPool()


class ReusingHttp(httplib2.Http):
    """``httplib2.Http`` whose ``GET`` requests share the thread's open connections.

    Like ``httplib2.Http``, one instance must not run two requests at once.
    """

    connections: dict[str, Any]

    def request(
        self,
        uri: str,
        method: str = "GET",
        body: Any = None,
        headers: Any = None,
        redirections: int = httplib2.DEFAULT_MAX_REDIRECTS,
        connection_type: Any = None,
    ) -> Any:
        if method != "GET":
            if connection_type is None and method in _NEVER_RESENT:
                connection_type = _HTTPSOnce if urlsplit(uri).scheme.lower() == "https" else _HTTPOnce
            return super().request(uri, method, body, headers, redirections, connection_type)

        parts = urlsplit(uri)
        # The key httplib2 files the connection under.
        connections = _POOL.take(f"{parts.scheme}:{parts.netloc}".lower(), self.timeout)
        reused = bool(connections)
        try:
            return self._read(connections, uri, body, headers, redirections, connection_type)
        except (ConnectionError, ssl.SSLError, http.client.HTTPException):
            if not reused:
                raise
            # The open connection had gone stale; a read can simply start over.
            return self._read({}, uri, body, headers, redirections, connection_type)

    def _read(
        self,
        connections: dict[str, http.client.HTTPConnection],
        uri: str,
        body: Any,
        headers: Any,
        redirections: int,
        connection_type: Any,
    ) -> Any:
        private = self.connections
        self.connections = connections
        try:
            result = super().request(uri, "GET", body, headers, redirections, connection_type)
        except BaseException:
            for connection in connections.values():
                connection.close()
            raise
        finally:
            self.connections = private
        _POOL.give_back(connections, self.timeout)
        return result


__all__ = ["ReusingHttp"]
