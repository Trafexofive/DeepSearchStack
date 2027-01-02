"""Chromium for the pages that are empty without JavaScript.

Started on first use, closed after five idle minutes. All of its traffic goes
through a small proxy in this process that applies the same address checks as
every other request.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from urllib.parse import urlsplit

from guard import Refused, check_url, resolve

log = logging.getLogger("crawler")
IDLE_S = 300
EXECUTABLE = os.getenv("CHROMIUM", "/usr/bin/chromium-headless-shell")


async def _pipe(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        w.close()


async def _gate(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
    """HTTP proxy that only connects to public addresses."""
    try:
        head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 20)
        line, rest = head.split(b"\r\n", 1)
        method, target, _ = line.decode("latin-1").split(" ", 2)
        url = f"https://{target}/" if method == "CONNECT" else target
        check_url(url)
        u = urlsplit(url)
        port = u.port or (443 if u.scheme == "https" else 80)
        r2, w2 = await asyncio.wait_for(asyncio.open_connection(await resolve(u.hostname, port), port), 10)
        if method == "CONNECT":
            w.write(b"HTTP/1.1 200 OK\r\n\r\n")
        else:
            # One request per connection: the next one may be for another host, and it has to pass the checks too.
            headers = [h for h in rest.split(b"\r\n") if h and not h.lower().startswith((b"connection:", b"proxy-connection:"))]
            path = u.path or "/"
            first = f"{method} {path}{'?' + u.query if u.query else ''} HTTP/1.1".encode("latin-1")
            w2.write(b"\r\n".join([first, *headers, b"Connection: close", b"", b""]))
        await asyncio.gather(_pipe(r, w2), _pipe(r2, w))
    except Exception as e:  # noqa: BLE001  one bad request must not take the gate down
        if not isinstance(e, (Refused, asyncio.IncompleteReadError)):
            log.debug("gate: %s", e)
        w.close()


class Broken(Exception):
    """Chromium is installed but doesn't start here."""


class Browser:
    def __init__(self, tabs: int = 2) -> None:
        self._lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(tabs)
        self._pw = self._browser = self._server = None
        self._used = 0.0
        self.available = os.path.exists(EXECUTABLE)

    async def _start(self):
        async with self._lock:
            if self._browser and self._browser.is_connected():
                return self._browser
            from playwright.async_api import async_playwright

            if not self._server:
                self._server = await asyncio.start_server(_gate, "127.0.0.1", 0)
            port = self._server.sockets[0].getsockname()[1]
            self._pw = self._pw or await async_playwright().start()
            try:
                self._browser = await self._launch(port)
            except Exception as e:
                self.available = False  # pages are read without it from now on, and /health says so
                log.error("the browser can't start: %s", str(e).split("\n")[0])
                raise Broken from e
            asyncio.create_task(self._reap())
            return self._browser

    async def _launch(self, port: int):
        return await self._pw.chromium.launch(
            executable_path=EXECUTABLE, proxy={"server": f"http://127.0.0.1:{port}", "bypass": "<-loopback>"},
            args=["--disable-dev-shm-usage", "--disable-gpu", "--disable-quic", "--no-sandbox",
                  "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"],
        )

    async def _reap(self) -> None:
        while self._browser:
            await asyncio.sleep(30)
            if time.monotonic() - self._used > IDLE_S:
                await self.close()

    async def html(self, url: str, agent: str, timeout: float = 15) -> tuple[bytes, str, int]:
        """Rendered HTML, final address, HTTP status."""
        async with self._slots:
            self._used = time.monotonic()
            browser = await self._start()
            ctx = await browser.new_context(user_agent=agent, java_script_enabled=True, service_workers="block",
                                            accept_downloads=False)
            try:
                tab = await ctx.new_page()
                trouble: list[str] = []
                tab.on("requestfailed", lambda r: trouble.append(f"{r.url[:120]}: {r.failure}"))
                tab.on("response", lambda r: r.status >= 400 and trouble.append(f"{r.url[:120]}: {r.status}"))
                tab.on("pageerror", lambda e: trouble.append(str(e).split("\n")[0][:200]))

                async def light(route):
                    if route.request.resource_type in ("image", "media", "font"):
                        await route.abort()
                    else:
                        await route.continue_()

                await tab.route("**/*", light)
                resp = await tab.goto(url, wait_until="domcontentloaded", timeout=timeout * 1000)
                # Done when the text stops growing, not when the trackers stop talking.
                last, still, deadline = -1, 0, time.monotonic() + 5
                while time.monotonic() < deadline and still < 3:
                    await asyncio.sleep(0.3)
                    n = await tab.evaluate("document.body ? document.body.innerText.length : 0")
                    still = still + (2 if n > 400 else 1) if n == last and n else 0
                    last = n
                if not last:
                    log.info("%s stayed empty in the browser: %s", url, "; ".join(trouble[:5]) or "nothing failed")
                return (await tab.content()).encode(), tab.url, resp.status if resp else 0
            finally:
                await ctx.close()
                self._used = time.monotonic()

    async def close(self) -> None:
        b, self._browser = self._browser, None
        if b:
            await b.close()
