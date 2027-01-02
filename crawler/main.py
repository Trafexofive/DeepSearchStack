"""Crawler: one address in, one clean page out.

This container parses bytes from strangers, so it holds no model key and no
library, and shares no network with the gateway. It keeps nothing but the
month's proxy usage.

A site that says no (401, 403, 429, 451, a bot check, a paywall) is reported as
"blocked" and left alone. There is no second try from another address.
"""

from __future__ import annotations

import asyncio
import concurrent.futures as cf
import logging
import multiprocessing as mp
import os
import re
import time
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from fastapi import FastAPI
from pydantic import BaseModel, Field

import extract
import shortcuts
from browser import Broken, Browser
from guard import PinnedTransport, Refused, check_url
from proxy import Pool

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("crawler")

AGENT = os.getenv("CRAWLER_AGENT", "DeepSearchStack/2.0 (+https://github.com/Trafexofive/DeepSearchStack)")
ROBOTS = os.getenv("CRAWLER_ROBOTS", "1") == "1"
MAX_BYTES = int(os.getenv("CRAWLER_MAX_MB", "25")) * 1_000_000
PER_HOST = 2  # open requests per site
GAP_S = 0.5  # between two requests to one site
WORKERS = int(os.getenv("CRAWLER_WORKERS", str(min(4, os.cpu_count() or 2))))
HEADERS = {"User-Agent": AGENT, "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
           "Accept-Language": "en,*;q=0.5"}


# Pages every repository or account has, and nobody wants in a library.
FURNITURE = re.compile(
    r"^/[^/]+/[^/]+/(pulls|projects|security|pulse|activity|actions|stargazers|watchers|forks|branches|tags|graphs|network|commits?|labels|milestones|"
    r"deployments|custom-properties|issues/new|find|search|archive)(/|$)|/(login|signup|sign-in|signin|register|cart|account)(/|$)", re.I)


class ReadRequest(BaseModel):
    url: str
    render: Literal["auto", "never", "always"] = "auto"
    timeout: float = Field(15, ge=1, le=90)
    country: str | None = Field(None, pattern="^[A-Za-z]{2}$", description="read through a proxy in this country")


class Page(BaseModel):
    url: str
    status: Literal["ok", "thin", "blocked", "gone", "refused", "timeout", "error"]
    final_url: str = ""
    reason: str = ""
    http: int = 0
    title: str | None = None
    author: str | None = None
    published: str | None = None
    language: str | None = None
    markdown: str = ""
    words: int = 0
    via: str = ""
    proxy: str = ""
    bytes: int = 0
    ms: int = 0


class Host:
    """Manners towards one site: few requests at once, a gap between them, its robots.txt."""

    def __init__(self) -> None:
        self.slots = asyncio.Semaphore(PER_HOST)
        self.next = 0.0
        self.lock = asyncio.Lock()
        self.robots: RobotFileParser | None = None
        self.robots_at = -1e9

    async def turn(self) -> None:
        now = time.monotonic()
        at = max(now, self.next)
        self.next = at + GAP_S
        await asyncio.sleep(at - now)


class Failed(Exception):
    def __init__(self, status: str, reason: str, http: int = 0):
        self.status, self.reason, self.http = status, reason, http


class Crawler:
    def __init__(self) -> None:
        self.hosts: dict[str, Host] = {}
        self.browser = Browser()
        self.proxies = Pool()
        self.http = self._client()
        self.pool = self._workers()

    @staticmethod
    def _client(proxy: str | None = None) -> httpx.AsyncClient:
        common = {"headers": HEADERS, "timeout": httpx.Timeout(12, connect=6), "follow_redirects": False}
        if proxy or os.getenv("HTTPS_PROXY"):  # the proxy resolves names, so names are all we can check
            return httpx.AsyncClient(proxy=proxy, **common)
        return httpx.AsyncClient(transport=PinnedTransport(limits=httpx.Limits(max_connections=60), retries=1), **common)

    @staticmethod
    def _workers() -> cf.ProcessPoolExecutor:
        return cf.ProcessPoolExecutor(WORKERS, mp_context=mp.get_context("forkserver"), max_tasks_per_child=400)

    def host(self, url: str) -> Host:
        return self.hosts.setdefault(urlsplit(url).netloc.lower(), Host())

    async def allowed(self, url: str) -> bool:
        if not ROBOTS:
            return True
        h = self.host(url)
        async with h.lock:
            if time.monotonic() - h.robots_at > 6 * 3600:
                h.robots_at, h.robots = time.monotonic(), None
                u = urlsplit(url)
                try:
                    r = await self.http.get(f"{u.scheme}://{u.netloc}/robots.txt", timeout=4, follow_redirects=True)
                    if r.status_code == 200 and "<html" not in r.text[:500].lower():
                        h.robots = RobotFileParser()
                        h.robots.parse(r.text[:200_000].splitlines())
                except (httpx.HTTPError, Refused, ValueError):
                    pass  # no answer is no rule
        return h.robots.can_fetch(AGENT, url) if h.robots else True

    async def get(self, http: httpx.AsyncClient, url: str) -> tuple[bytes, str, httpx.Response]:
        """Body, final address, response. Follows redirects one checked hop at a time."""
        for _ in range(6):
            check_url(url)
            h = self.host(url)
            async with h.slots:
                await h.turn()
                async with http.stream("GET", url) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code in (401, 402, 403, 407, 429, 451):
                        raise Failed("blocked", f"the site answered {r.status_code}", r.status_code)
                    if r.status_code in (404, 410):
                        raise Failed("gone", f"the site answered {r.status_code}", r.status_code)
                    if r.status_code >= 400:
                        raise Failed("error", f"the site answered {r.status_code}", r.status_code)
                    if int(r.headers.get("content-length") or 0) > MAX_BYTES:
                        raise Failed("error", f"larger than {MAX_BYTES // 10**6} MB", r.status_code)
                    body = bytearray()
                    async for chunk in r.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise Failed("error", f"larger than {MAX_BYTES // 10**6} MB", r.status_code)
                    return bytes(body), url, r
        raise Failed("error", "too many redirects")

    async def parse(self, fn, data: bytes, url: str, charset: str | None) -> dict:
        loop = asyncio.get_running_loop()
        try:
            return await asyncio.wait_for(loop.run_in_executor(self.pool, extract.run, fn.__name__, data, url, charset), 20)
        except (TimeoutError, cf.process.BrokenProcessPool) as e:
            self.pool.shutdown(wait=False, cancel_futures=True)  # a document hung or crashed a worker: start clean
            self.pool = self._workers()
            raise Failed("error", "the document could not be parsed") from e

    async def fetch(self, req: ReadRequest) -> dict:
        if not await self.allowed(req.url):
            raise Failed("refused", "the site's robots.txt asks crawlers to stay out")
        if (hit := shortcuts.match(req.url)) and not req.country:
            try:
                return await hit[0](self.http, hit[1]) | {"final_url": req.url, "http": 200}
            except Exception as e:  # noqa: BLE001  the plain page is still there
                log.info("shortcut failed for %s: %s", req.url, type(e).__name__)

        out: dict = {}
        if req.render != "always":
            data, final, resp = await self._direct_or_proxied(req, out)
            fn = extract.kind(resp.headers.get("content-type", ""), final, data[:512])
            if fn is None:
                raise Failed("error", f"not a text page ({resp.headers.get('content-type', '?')})", resp.status_code)
            charset = re.search(r"charset=[\"']?([\w-]+)", resp.headers.get("content-type", ""))
            page = await self.parse(fn, data, final, charset[1] if charset else None)
            out |= page | {"final_url": final, "http": resp.status_code, "bytes": len(data)}
            if not out.get("shell") or req.render == "never" or out.get("wall"):
                return out
        if self.browser.available and not req.country:
            try:
                data, final, status = await self.browser.html(req.url, AGENT, req.timeout)
            except Broken:
                return out
            if status in (401, 403, 429, 451):
                raise Failed("blocked", f"the site answered {status}", status)
            page = await self.parse(extract.html, data, final, "utf-8")
            if page["words"] > out.get("words", 0):
                out |= page | {"via": "browser", "final_url": final, "http": status, "bytes": len(data)}
        return out

    async def _direct_or_proxied(self, req: ReadRequest, out: dict):
        if not req.country:
            return await self.get(self.http, req.url)
        try:
            providers = self.proxies.pick()
        except LookupError as e:
            raise Failed("error", str(e)) from e
        for p in providers:
            async with self._client(p.address(req.country)) as http:
                try:
                    data, final, resp = await self.get(http, req.url)
                except httpx.ProxyError as e:  # the proxy's own failure, so the next provider may try
                    self.proxies.failed(p, str(e)[:120] or "not reachable")
                    continue
                self.proxies.spent(p, len(data) + 2000)
                out["proxy"] = f"{p.name}, {req.country.upper()}"
                return data, final, resp
        raise Failed("error", "no proxy provider is working")

    async def read(self, req: ReadRequest) -> Page:
        t0 = time.monotonic()
        try:
            check_url(req.url)
            out = await asyncio.wait_for(self.fetch(req), req.timeout)
            wall = out.pop("wall", "")
            out.pop("shell", None)
            status = "blocked" if wall in ("bot check", "paywall") else "ok" if out.get("words", 0) >= 50 else "thin"
            p = Page(url=req.url, status=status, reason=wall, **out)
            if status == "blocked":
                p.markdown, p.words = "", 0
        except Failed as e:
            p = Page(url=req.url, status=e.status, reason=e.reason, http=e.http)
        except Refused as e:
            p = Page(url=req.url, status="refused", reason=str(e))
        except (TimeoutError, httpx.TimeoutException):
            p = Page(url=req.url, status="timeout", reason=f"no answer within {req.timeout:.0f}s")
        except Exception as e:  # noqa: BLE001  a page must never fail the whole question
            log.info("read %s: %s: %s", req.url, type(e).__name__, e)
            p = Page(url=req.url, status="error", reason=type(e).__name__)
        p.final_url = p.final_url or p.url
        p.ms = round((time.monotonic() - t0) * 1000)
        log.info("%s %s %d words %d ms %s", p.status, req.url[:140], p.words, p.ms, p.reason)
        return p

    async def links(self, url: str, limit: int) -> list[str]:
        """Pages of the same site at or below this address: from its sitemap, else from the page itself."""
        check_url(url)
        u = urlsplit(url)
        root, prefix = f"{u.scheme}://{u.netloc}", u.path.rsplit("/", 1)[0] + "/"
        found: dict[str, None] = {url: None}

        def add(link: str) -> None:
            link = urljoin(url, link).split("#")[0]
            v = urlsplit(link)
            if v.netloc == u.netloc and v.path.startswith(prefix) and len(found) < limit and not FURNITURE.search(v.path) \
                    and not re.search(r"\.(png|jpe?g|gif|svg|css|js|zip|gz|mp4|webp|ico)$", v.path, re.I):
                found[link] = None

        h = self.host(url)
        await self.allowed(url)
        queue = list((h.robots.site_maps() if h.robots else None) or [f"{root}/sitemap.xml"])
        seen = 0
        while queue and seen < 12 and len(found) < limit:
            seen += 1
            try:
                data, _, _ = await self.get(self.http, queue.pop(0))
            except (Failed, Refused, httpx.HTTPError):
                continue
            locs = re.findall(rb"<loc>\s*(?:<!\[CDATA\[)?\s*([^<\]\s]+)", data)
            text = [x.decode("utf-8", "ignore").replace("&amp;", "&") for x in locs]
            if b"<sitemapindex" in data[:2000]:
                queue += sorted(text, key=lambda s: prefix.strip("/") not in s)[:12]
            else:
                for link in text:
                    add(link)
        if len(found) < 2:
            data, final, _ = await self.get(self.http, url)
            for link in re.findall(rb"href=[\"']([^\"'#\s]+)", data):
                add(link.decode("utf-8", "ignore").replace("&amp;", "&"))
        return [x for x in found if await self.allowed(x)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.c = Crawler()
    yield
    await app.state.c.browser.close()
    await app.state.c.http.aclose()
    app.state.c.pool.shutdown(wait=False)


app = FastAPI(title="DeepSearchStack crawler", lifespan=lifespan)


@app.post("/read")
async def read(req: ReadRequest) -> Page:
    return await app.state.c.read(req)


class LinksRequest(BaseModel):
    url: str
    limit: int = Field(50, ge=1, le=500)


@app.post("/links")
async def links(req: LinksRequest) -> dict:
    try:
        return {"urls": await asyncio.wait_for(app.state.c.links(req.url, req.limit), 60)}
    except (TimeoutError, Failed, Refused, httpx.HTTPError) as e:
        return {"urls": [], "reason": getattr(e, "reason", "") or str(e) or type(e).__name__}


@app.get("/health")
async def health() -> dict:
    c: Crawler = app.state.c
    return {"status": "ok", "browser": c.browser.available, "robots": ROBOTS, "proxy": c.proxies.state()}


class OldCrawl(BaseModel):
    url: str
    timeout: float = 30


@app.post("/crawl")
async def crawl(req: OldCrawl) -> dict:
    """The version 1 route, for callers that still use it."""
    p = await app.state.c.read(ReadRequest(url=req.url, timeout=min(req.timeout, 90)))
    return {"url": p.url, "success": p.status == "ok", "markdown": p.markdown, "content": p.markdown, "title": p.title,
            "author": p.author, "published": p.published, "language": p.language, "word_count": p.words,
            "source_domain": urlsplit(p.url).netloc, "extraction_method": p.via, "error_type": None if p.status == "ok" else p.status,
            "error_message": p.reason or None, "crawled_at": time.time()}
