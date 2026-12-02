"""Put Beni's sockets on one particular network: the phone's away mode.

Away from home the Android app runs this gateway on the phone, and the phone reaches Beni over Beni's own
hotspot. Android joins that hotspot as an app-only network that is never the default (it has no internet), so
the phone's mobile data stays the default and the brain still reaches Claude. Only the sockets that talk to
Beni must go over the hotspot, and Android routes a socket that way only when it is bound to that network
(android.net.Network.bindSocket). The app installs a binder here (android/app/src/main/python/pocket.py); at
home nothing is installed and every function here is a no-op.

Bound today: the UDP link (beni/link.py) and the gallery's HTTPS to Beni's media server (beni/gallery.py,
through `transport()`).
"""
from __future__ import annotations

import asyncio
import select
import socket
import ssl
from typing import Any, Callable

import httpcore
import httpx

_binder: Callable[[socket.socket], None] | None = None


def set_binder(fn: Callable[[socket.socket], None] | None) -> None:
    """fn(sock) binds a fresh socket to Beni's network (raises OSError when that network is gone)."""
    global _binder
    _binder = fn


def active() -> bool:
    return _binder is not None


def bind(sock: socket.socket) -> None:
    if _binder is not None:
        _binder(sock)


def udp_socket(ip: str, port: int) -> socket.socket | None:
    """A connected UDP socket to Beni on the bound network, or None at home (asyncio makes its own then)."""
    if _binder is None:
        return None
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        _binder(sock)
        sock.setblocking(False)
        sock.connect((ip, port))
    except BaseException:
        sock.close()
        raise
    return sock


# ------------------------------------------------------------------ httpx over bound sockets
class _Stream(httpcore.AsyncNetworkStream):
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self._r, self._w = reader, writer

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        try:
            return await asyncio.wait_for(self._r.read(max_bytes), timeout)
        except TimeoutError as e:
            raise httpcore.ReadTimeout(str(e)) from e
        except OSError as e:
            raise httpcore.ReadError(str(e)) from e

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        if not buffer:
            return
        try:
            self._w.write(buffer)
            await asyncio.wait_for(self._w.drain(), timeout)
        except TimeoutError as e:
            raise httpcore.WriteTimeout(str(e)) from e
        except OSError as e:
            raise httpcore.WriteError(str(e)) from e

    async def aclose(self) -> None:
        self._w.close()
        try:
            await self._w.wait_closed()
        except (OSError, ssl.SSLError):
            pass

    async def start_tls(self, ssl_context: ssl.SSLContext, server_hostname: str | None = None,
                        timeout: float | None = None) -> "_Stream":
        try:
            await self._w.start_tls(ssl_context, server_hostname=server_hostname, ssl_handshake_timeout=timeout)
        except TimeoutError as e:
            raise httpcore.ConnectTimeout(str(e)) from e
        except (OSError, ssl.SSLError) as e:
            raise httpcore.ConnectError(str(e)) from e
        return self

    def get_extra_info(self, info: str) -> Any:
        if info == "is_readable":                  # httpcore: a pooled idle connection the peer has closed
            sock = self._w.get_extra_info("socket")
            if sock is None:
                return True
            try:
                return bool(select.select([sock], [], [], 0)[0])
            except (OSError, ValueError):
                return True
        if info in ("ssl_object", "socket"):
            return self._w.get_extra_info(info)
        if info == "client_addr":
            return self._w.get_extra_info("sockname")
        if info == "server_addr":
            return self._w.get_extra_info("peername")
        return None


class _Backend(httpcore.AsyncNetworkBackend):
    async def connect_tcp(self, host: str, port: int, timeout: float | None = None, local_address: str | None = None,
                          socket_options=None) -> _Stream:
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            bind(sock)
            sock.setblocking(False)
            await asyncio.wait_for(loop.sock_connect(sock, (host, port)), timeout)
            reader, writer = await asyncio.open_connection(sock=sock)
        except TimeoutError as e:
            sock.close()
            raise httpcore.ConnectTimeout(str(e)) from e
        except OSError as e:
            sock.close()
            raise httpcore.ConnectError(str(e)) from e
        return _Stream(reader, writer)

    async def connect_unix_socket(self, path: str, timeout: float | None = None, socket_options=None):
        raise httpcore.ConnectError("unix sockets are not bound to a network")

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class BoundTransport(httpx.AsyncHTTPTransport):
    """httpx's own transport with every connection opened by `bind`-ing a fresh socket first."""

    def __init__(self, verify: ssl.SSLContext, max_connections: int = 4):
        super().__init__(verify=verify, limits=httpx.Limits(max_connections=max_connections))
        self._pool = httpcore.AsyncConnectionPool(ssl_context=verify, max_connections=max_connections,
                                                  network_backend=_Backend())


def transport(verify: ssl.SSLContext, max_connections: int = 4) -> httpx.AsyncBaseTransport | None:
    """The transport for HTTPS to Beni: bound in away mode, None (httpx's default) at home."""
    return BoundTransport(verify, max_connections) if active() else None
