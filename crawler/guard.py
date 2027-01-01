"""Which addresses the crawler may open.

Pages and search results decide what gets fetched, so they are treated as
hostile: a link to http://169.254.169.254/ or http://gateway:8005/ must never
be followed, not even through a redirect. Every hop is checked, and the
connection is made to the address that was checked, so a name that resolves
differently the second time gains nothing.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from urllib.parse import urlsplit

import httpcore
import httpx

ALLOW_PRIVATE = os.getenv("CRAWLER_ALLOW_PRIVATE", "") == "1"  # tests only


class Refused(Exception):
    pass


def public(ip: str) -> bool:
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return a.is_global and not a.is_multicast


def check_url(url: str) -> None:
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise Refused("only http and https addresses are opened")
    if u.username or u.password:
        raise Refused("addresses with a login in them are not opened")
    if ALLOW_PRIVATE:
        return
    try:
        port = u.port
    except ValueError as e:
        raise Refused("bad port") from e
    if port not in (None, 80, 443, 8080, 8443):
        raise Refused(f"port {port} is not opened")
    host = u.hostname
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if "." not in host or host.endswith((".local", ".internal", ".localhost")):
            raise Refused(f"{host} is not a public name") from None
        return
    if not public(host):
        raise Refused(f"{host} is not a public address")


async def resolve(host: str, port: int) -> str:
    """First public address of host. Refuses when any answer is private."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise httpcore.ConnectError(f"{host} does not resolve") from e
    ips = list(dict.fromkeys(i[4][0] for i in infos))
    if not ALLOW_PRIVATE and not all(map(public, ips)):
        raise Refused(f"{host} points to a private address")
    return next((ip for ip in ips if ":" not in ip), ips[0])


class _PinnedBackend(httpcore.AsyncNetworkBackend):
    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        ip = await asyncio.wait_for(resolve(host, port), timeout or 10)
        return await self._inner.connect_tcp(ip, port, timeout, local_address, socket_options)

    async def connect_unix_socket(self, *a, **k):
        raise Refused("unix sockets are not opened")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class PinnedTransport(httpx.AsyncHTTPTransport):
    """httpx transport whose sockets only ever reach checked addresses."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self._pool._network_backend = _PinnedBackend()
