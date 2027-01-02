"""The HTTP API. Everything a client needs is under /api."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import time
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, config, models, rank, sources
from .answer import Ask
from .store import Store
from .text import clip

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("dss")

Kind = Literal["auto", "all", "web", "reference", "paper", "code", "talk", "security"]


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = await asyncio.to_thread(Store)
    app.state.http = httpx.AsyncClient(headers={"User-Agent": config.AGENT}, timeout=httpx.Timeout(15, connect=5),
                                       follow_redirects=True, limits=httpx.Limits(max_connections=100))
    app.state.wake = asyncio.Event()
    with app.state.store.write() as db:  # a job that was running when the power went is continued
        db.execute("UPDATE jobs SET state='waiting' WHERE state='running'")
    work = [asyncio.create_task(_indexer(app)), asyncio.create_task(_jobs(app))]
    log.info("ready: %s, %s", app.state.store.counts(), models.state())
    yield
    for t in work:
        t.cancel()
    await asyncio.gather(*work, return_exceptions=True)
    await app.state.http.aclose()


app = FastAPI(title="DeepSearchStack", version=__version__, lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.HOSTS)


@app.middleware("http")
async def token(request: Request, call_next):
    if config.TOKEN and request.url.path != "/health":
        given = request.headers.get("authorization", "").removeprefix("Bearer ")
        if not secrets.compare_digest(given.encode(), config.TOKEN.encode()):
            return JSONResponse({"detail": "wrong or missing token"}, 401)
    return await call_next(request)


def store(request: Request) -> Store:
    return request.app.state.store


# ── ask ───────────────────────────────────────────────────────────────────

class AskRequest(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    mode: Literal["fast", "deep"] = "fast"
    kind: Kind = "auto"
    library: bool = True
    model: str = "auto"
    parent: int | None = Field(None, description="id of the answer this follows up on")
    country: str | None = Field(None, pattern="^[A-Za-z]{2}$", description="read pages through a proxy there")
    stream: bool = True


@app.post("/api/ask")
async def ask(req: AskRequest, request: Request):
    """Answer a question. Streams events (see answer.py), or returns the saved answer with stream=false."""
    a = Ask(request.app.state.http, store(request), req.query, req.mode, req.kind, req.library, req.model, req.parent, req.country)
    if not req.stream:
        end = [e async for e in a.run()][-1]
        return await asyncio.to_thread(store(request).answer, end["id"]) | end

    async def events():
        async for e in a.run():
            yield f"data: {json.dumps(e, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.get("/api/answers")
async def answers(request: Request, limit: int = 50, q: str = ""):
    return await asyncio.to_thread(store(request).answers, min(limit, 500), q)


@app.get("/api/answers/{aid}")
async def answer(aid: int, request: Request):
    return await asyncio.to_thread(store(request).answer, aid) or _missing("answer", aid)


@app.delete("/api/answers/{aid}")
async def forget_answer(aid: int, request: Request):
    with store(request).write() as db:
        gone = db.execute("DELETE FROM answers WHERE id=?", (aid,)).rowcount
    return {"deleted": gone} if gone else _missing("answer", aid)


def _missing(what: str, which):
    raise HTTPException(404, f"no {what} {which}")


# ── search and read ───────────────────────────────────────────────────────

@app.get("/api/search")
async def search(q: str, request: Request, kind: Kind = "auto", limit: int = 20, timeout: float = 6):
    """Ranked results without opening a page or using a model."""
    t0 = time.monotonic()
    picked = sources.pick(q, kind)
    got = await asyncio.gather(*(sources.ask(s, request.app.state.http, q, timeout) for s in picked))
    found = await asyncio.to_thread(lambda: rank.order(q, rank.fuse([hits for hits, _ in got])))
    return {
        "query": q, "ms": round((time.monotonic() - t0) * 1000),
        "sources": [{"name": s.name, "results": len(h), "error": e} for s, (h, e) in zip(picked, got, strict=True)],
        "results": [{"url": r.url, "title": r.title, "site": r.site, "snippet": clip(r.snippet, 400), "published": r.published,
                     "found_by": r.found_by, "score": r.score} for r in found[: min(limit, 60)]],
    }


class ReadRequest(BaseModel):
    url: str
    fresh: bool = Field(False, description="fetch again even when a recent copy is saved")
    save: bool = True
    country: str | None = Field(None, pattern="^[A-Za-z]{2}$")


@app.post("/api/read")
async def read(req: ReadRequest, request: Request):
    """One page as clean markdown, from the library or the web."""
    db = store(request)
    saved = await asyncio.to_thread(db.by_url, req.url)
    if saved and not req.fresh and not req.country:
        return saved | {"status": "ok", "via": "library"}
    page = await _fetch(request.app.state.http, req.url, req.country)
    if page["status"] == "ok" and req.save:
        page["id"] = await asyncio.to_thread(db.save, page)
    return page


async def _fetch(http: httpx.AsyncClient, url: str, country: str | None = None, timeout: float = 30) -> dict:
    try:
        r = await http.post(f"{config.CRAWLER}/read", json={"url": url, "timeout": timeout, "country": country}, timeout=timeout + 5)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPError as e:
        raise HTTPException(502, f"the crawler did not answer ({type(e).__name__})") from e


# ── library ───────────────────────────────────────────────────────────────

@app.get("/api/library")
async def library(request: Request, q: str = "", site: str = "", limit: int = 50, offset: int = 0):
    """Saved pages, newest first, or the best passages for q."""
    db, limit = store(request), min(limit, 200)
    if q:
        return {"passages": await asyncio.to_thread(db.search, q, limit), "counts": db.counts()}
    return {"pages": await asyncio.to_thread(db.list, limit, offset, site), "counts": db.counts()}


@app.get("/api/library/{pid}")
async def page(pid: int, request: Request):
    return await asyncio.to_thread(store(request).page, pid) or _missing("page", pid)


@app.delete("/api/library/{pid}")
async def forget(pid: int, request: Request):
    return {"deleted": 1} if await asyncio.to_thread(store(request).delete, pid) else _missing("page", pid)


# ── jobs: read many pages in the background ───────────────────────────────

class JobRequest(BaseModel):
    url: str | None = Field(None, description="read this page and the pages below it")
    urls: list[str] | None = Field(None, description="read exactly these", max_length=500)
    limit: int = Field(50, ge=1, le=500)


@app.post("/api/jobs", status_code=201)
async def new_job(req: JobRequest, request: Request):
    if bool(req.url) == bool(req.urls):
        raise HTTPException(422, "give url or urls")
    label, urls = (req.url, []) if req.url else (f"{len(req.urls)} pages", list(dict.fromkeys(req.urls)))
    now = time.time()
    with store(request).write() as db:
        jid = db.execute("INSERT INTO jobs(label, state, urls, created_at, updated_at) VALUES(?,?,?,?,?)",
                         (label, "waiting", json.dumps({"find": req.url, "limit": req.limit, "urls": urls}), now, now)).lastrowid
    request.app.state.wake.set()
    return _job(store(request), jid)


def _job(db: Store, jid: int) -> dict:
    j = db.row("SELECT * FROM jobs WHERE id=?", jid) or _missing("job", jid)
    j["done"], j["urls"] = json.loads(j["done"]), json.loads(j["urls"])["urls"]
    j["ok"] = sum(d["status"] == "ok" for d in j["done"])
    return j


@app.get("/api/jobs")
async def jobs(request: Request, limit: int = 30):
    db = store(request)
    out = [_job(db, r["id"]) for r in db.rows("SELECT id FROM jobs ORDER BY id DESC LIMIT ?", min(limit, 200))]
    for j in out:
        j["total"], j["read"] = len(j.pop("urls")), len(j["done"])
        j["last"] = j.pop("done")[-5:]
    return out


@app.get("/api/jobs/{jid}")
async def job(jid: int, request: Request):
    return _job(store(request), jid)


@app.post("/api/jobs/{jid}/stop")
async def stop_job(jid: int, request: Request):
    with store(request).write() as db:
        db.execute("UPDATE jobs SET state='stopped', updated_at=? WHERE id=? AND state IN ('waiting','running')", (time.time(), jid))
    return _job(store(request), jid)


async def _run_job(app: FastAPI, jid: int) -> None:
    db, http = app.state.store, app.state.http
    row = db.row("SELECT urls, done FROM jobs WHERE id=?", jid)
    plan, done = json.loads(row["urls"]), json.loads(row["done"])

    def note(**values) -> bool:
        """Save progress. False when the job was stopped meanwhile."""
        with db.write() as c:
            sets = ", ".join(f"{k}=?" for k in values)
            return c.execute(f"UPDATE jobs SET {sets}, updated_at=? WHERE id=? AND state!='stopped'",
                             (*values.values(), time.time(), jid)).rowcount > 0

    note(state="running")
    if plan["find"] and not plan["urls"]:
        r = (await http.post(f"{config.CRAWLER}/links", json={"url": plan["find"], "limit": plan["limit"]}, timeout=70)).json()
        plan["urls"] = r["urls"]
        if not plan["urls"]:
            note(state="failed", error=r.get("reason") or "no pages found")
            return
        note(urls=json.dumps(plan))
    seen = {d["url"] for d in done}
    slots = asyncio.Semaphore(4)
    stopped = False

    async def one(url: str) -> None:
        nonlocal stopped
        async with slots:
            if stopped:
                return
            try:
                p = await _fetch(http, url)
            except HTTPException as e:
                p = {"status": "error", "reason": e.detail, "words": 0}
            if p["status"] == "ok":
                await asyncio.to_thread(db.save, p)
            done.append({"url": url, "status": p["status"], "reason": p.get("reason", ""), "words": p.get("words", 0)})
            stopped = not note(done=json.dumps(done))
            if not stopped and len(done) >= 5 and all(d["status"] == "blocked" for d in done[-5:]):
                stopped = True  # it doesn't want us there
                note(state="failed", error=f"stopped after five refusals in a row: {done[-1]['reason']}")

    await asyncio.gather(*(one(u) for u in plan["urls"] if u not in seen))
    if not stopped:
        note(state="done")


async def _jobs(app: FastAPI) -> None:
    while True:
        app.state.wake.clear()
        while nxt := app.state.store.row("SELECT id FROM jobs WHERE state='waiting' ORDER BY id LIMIT 1"):
            try:
                await _run_job(app, nxt["id"])
            except Exception as e:  # noqa: BLE001  one broken job must not stop the queue
                log.exception("job %s", nxt["id"])
                with app.state.store.write() as db:
                    db.execute("UPDATE jobs SET state='failed', error=? WHERE id=?", (f"{type(e).__name__}: {e}"[:300], nxt["id"]))
        await app.state.wake.wait()


async def _indexer(app: FastAPI) -> None:
    """Vectors for new passages, a few at a time so questions keep their CPU."""
    while True:
        try:
            n = await asyncio.to_thread(app.state.store.embed_pending, 16)
        except Exception:  # noqa: BLE001
            log.exception("indexing")
            n = 0
        await asyncio.sleep(0.05 if n else 2)


# ── state ─────────────────────────────────────────────────────────────────

@app.get("/health")
async def alive():
    return {"status": "ok", "version": __version__}


@app.get("/api/health")
async def health(request: Request):
    """Is each part working, and how well has each source been doing?"""
    async def probe(name: str, url: str) -> tuple[str, dict]:
        t0 = time.monotonic()
        try:
            r = await request.app.state.http.get(url, timeout=3)
            body = r.json() if "json" in r.headers.get("content-type", "") else {}
            return name, {"up": r.status_code == 200, "ms": round((time.monotonic() - t0) * 1000), **body}
        except (httpx.HTTPError, ValueError) as e:
            return name, {"up": False, "ms": 0, "error": type(e).__name__}

    parts = dict(await asyncio.gather(probe("crawler", f"{config.CRAWLER}/health"), probe("gateway", f"{config.GATEWAY}/health"),
                                      probe("searxng", f"{config.SEARXNG}/healthz")))
    return {"version": __version__, "parts": parts, "models": models.state(), "library": store(request).counts(),
            "sources": [s.state() for s in sources.ALL]}


@app.get("/api/models")
async def model_list(request: Request):
    try:
        r = await request.app.state.http.get(f"{config.GATEWAY}/v1/models", timeout=15)
        return {"models": [m["id"] for m in r.json()["data"]]}
    except (httpx.HTTPError, ValueError, KeyError) as e:
        raise HTTPException(502, "the model gateway did not answer") from e


# ── version 1 ─────────────────────────────────────────────────────────────

class OldAggregate(BaseModel):
    query: str
    max_results: int = 10
    include_warehouse: bool = True
    reconcile: bool = True


@app.post("/api/aggregate")
async def aggregate(req: OldAggregate, request: Request):
    """The version 1 route, kept for callers that still use it. `consensus` now holds sentences that passed the check."""
    if not req.reconcile:
        r = await search(req.query, request, limit=req.max_results)
        return {"query": req.query, "total_sources": len(r["results"]), "consensus": None, "synthesis": None, "answer": None,
                "sources": [{"title": x["title"], "url": x["url"], "description": x["snippet"], "source": x["site"],
                             "confidence": x["score"]} for x in r["results"]]}
    a = await ask(AskRequest(query=req.query, library=req.include_warehouse, stream=False), request)
    raw = a["answer"].encode()
    told = a["status"] == "answered"
    return {"query": req.query, "total_sources": len(a["sources"]), "synthesis": a["answer"] if told else None,
            "answer": a["answer"] if told else None, "execution_time_ms": a["ms"],
            "sources": [{"title": s["title"], "url": s["url"], "description": s["passages"][0]["text"], "source": s["site"],
                         "confidence": s["passages"][0]["score"]} for s in a["sources"]],
            "consensus": [{"claim": raw[c["at"] : c["at"] + c["len"]].decode(), "confidence": c.get("score", 0), "quality": "supported",
                           "supporting_sources": [f"[{n}]" for n in c["cites"]], "conflicting_sources": []}
                          for c in a["check"] if c["status"] == "supported"]}
