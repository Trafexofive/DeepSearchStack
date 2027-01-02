"""LLM gateway: one OpenAI-compatible address in front of several providers.

It is the only container that holds API keys. A request names a model as
"provider/model", "provider/auto" for the best one of a short list that the
provider serves today, or "auto" to walk the chain in LLM_CHAIN. Each route has its
own request budget and cooldown; when one is out of budget or failing, the next
one answers. A stream only falls over before its first token, because two
models writing one answer is worse than an error.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

log = logging.getLogger("gateway")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

MAX_WAIT_S = float(os.getenv("LLM_MAX_WAIT_S", "4"))  # longest a request queues for one route's budget
FIRST_TOKEN_S = float(os.getenv("LLM_FIRST_TOKEN_S", "20"))
STALL_S = float(os.getenv("LLM_STALL_S", "30"))


@dataclass
class Provider:
    name: str
    base_url: str
    key_env: str = ""
    rpm: int = 0  # requests per minute, 0 = no limit
    prefer: tuple[str, ...] = ()  # what provider/auto looks for in the live catalog, best first
    extra: dict = field(default_factory=dict)

    @property
    def key(self) -> str:
        return os.getenv(self.key_env, "") if self.key_env else ""

    @property
    def ready(self) -> bool:
        return bool(self.base_url) and (not self.key_env or bool(self.key))

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}


PROVIDERS = {
    p.name: p
    for p in (
        Provider("nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", rpm=36,
                 prefer=("openai/gpt-oss-120b", "meta/llama-3.3-70b-instruct", "qwen/qwen3", "gpt-oss", "llama-3", "instruct")),
        # Free tier with a daily quota, so it sits behind NVIDIA in the default chain.
        Provider("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", rpm=9,
                 prefer=("gemini-flash-latest", "gemini-flash-lite-latest", "flash")),
        Provider("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", rpm=27,
                 prefer=("qwen/qwen3.8-27b", "qwen/", "gpt-oss", "llama-3.3-70b", "llama")),
        Provider("deepseek", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", prefer=("deepseek-chat", "flash", "deepseek")),
        # Any OpenAI-compatible server: llama.cpp, Ollama, vLLM, LM Studio.
        Provider("local", os.getenv("LOCAL_LLM_URL", "").rstrip("/"), prefer=("",)),
    )
}
for _p in PROVIDERS.values():  # NVIDIA_BASE_URL and friends: a self-hosted NIM, or a test double
    _p.base_url = os.getenv(f"{_p.name.upper()}_BASE_URL", _p.base_url).rstrip("/")


class Budget:
    """Sliding one-minute window. `take` returns the seconds to wait, 0 when a slot was taken."""

    def __init__(self, rpm: int):
        self.rpm = rpm
        self.sent: deque[float] = deque()

    def take(self, now: float) -> float:
        if not self.rpm:
            return 0.0
        while self.sent and now - self.sent[0] >= 60:
            self.sent.popleft()
        if len(self.sent) < self.rpm:
            self.sent.append(now)
            return 0.0
        return 60 - (now - self.sent[0])


@dataclass
class Route:
    provider: Provider
    model: str
    cool_until: float = 0.0
    ok: int = 0
    failed: int = 0
    last_error: str = ""
    strikes: int = 0
    picked: str = ""  # the model behind provider/auto
    gone: set[str] = field(default_factory=set)  # listed, but refused when asked

    @property
    def id(self) -> str:
        return f"{self.provider.name}/{self.picked or self.model}"

    def cool(self, seconds: float, why: str) -> None:
        self.failed += 1
        self.last_error = why
        self.cool_until = time.monotonic() + seconds
        log.warning("route %s rests %.0fs: %s", self.id, seconds, why)


budgets = {name: Budget(p.rpm) for name, p in PROVIDERS.items()}
routes: dict[str, Route] = {}


def route(name: str) -> Route:
    provider, _, model = name.partition("/")
    if provider not in PROVIDERS or not model:
        raise HTTPException(400, f"unknown model {name!r}: use provider/model with one of {sorted(PROVIDERS)}")
    return routes.setdefault(name, Route(PROVIDERS[provider], model))


def chain(model: str) -> list[Route]:
    if model and model != "auto":
        return [route(model)]
    names = [n.strip() for n in (os.getenv("LLM_CHAIN") or DEFAULT_CHAIN).split(",") if n.strip()]
    ready = [r for r in map(route, names) if r.provider.ready]
    if not ready:
        raise HTTPException(503, "no model is configured: put the key of one provider in .env")
    return ready


DEFAULT_CHAIN = "nvidia/auto,gemini/auto,groq/auto"
NOT_CHAT = ("embed", "rerank", "guard", "safety", "reward", "vision", "-vl", "image", "tts", "audio", "live", "whisper", "parse", "detector")


async def pick(http: httpx.AsyncClient, r: Route) -> str:
    """The model to ask. Free catalogs change every few weeks, so `auto` reads the live one."""
    if r.model != "auto":
        return r.model
    if not r.picked:
        try:
            resp = await http.get(f"{r.provider.base_url}/models", headers=r.provider.headers(), timeout=10)
            if resp.status_code != 200:
                raise _judge(r, resp.status_code, resp.text, _retry_after(resp))
            served = [m["id"].removeprefix("models/") for m in resp.json()["data"]]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            r.cool(20, "no model list")
            raise RouteFailed(f"{r.id}: no model list ({type(e).__name__})") from e
        except BadRequest as e:
            r.cool(60, e.detail)
            raise RouteFailed(e.detail) from e
        chat = sorted(m for m in served if m not in r.gone and not any(w in m.lower() for w in NOT_CHAT))
        r.picked = next((m for want in r.provider.prefer for m in chat if want in m), "")
        if not r.picked:
            r.cool(600, "none of its models is on the list")
            raise RouteFailed(f"{r.id}: serves none of the models this stack knows, name one in LLM_CHAIN")
        log.info("%s/auto is %s", r.provider.name, r.picked)
    return r.picked


class RouteFailed(Exception):
    """This route can't answer now; the next one may."""


class NextModel(RouteFailed):
    """provider/auto picked a model that isn't there; the same route has another."""


class BadRequest(Exception):
    """The request itself is wrong; no other route will do better."""

    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail


def _retry_after(r: httpx.Response) -> float:
    for h in ("retry-after", "x-ratelimit-reset-requests"):
        v = r.headers.get(h, "").rstrip("s")
        try:
            return min(max(float(v), 1.0), 300.0)
        except ValueError:
            continue
    return 0.0


async def _admit(r: Route, last: bool) -> None:
    """Wait for the route's budget, or fail fast so the next route is tried."""
    limit = 65.0 if last else MAX_WAIT_S  # with nowhere else to go, waiting beats failing
    rest = r.cool_until - time.monotonic()
    if rest > 0:
        if rest > limit:
            raise RouteFailed(f"{r.id} is resting for {rest:.0f}s: {r.last_error}")
        await asyncio.sleep(rest)
    while (wait := budgets[r.provider.name].take(time.monotonic())) > 0:
        if wait > limit:
            raise RouteFailed(f"{r.provider.name} is out of requests for {wait:.0f}s")
        await asyncio.sleep(wait + 0.05)


def _judge(r: Route, status: int, body: str, retry_after: float) -> Exception:
    short = " ".join(body.split())[:200]
    if status == 429:
        r.strikes += 1
        if "PerDay" in body or "per day" in body:
            r.cool(3600, "daily quota used up")
            return RouteFailed(f"{r.id}: daily quota used up")
        r.cool(retry_after or min(5 * 2 ** r.strikes, 120), "rate limited")
        return RouteFailed(f"{r.id}: rate limited")
    if status in (401, 402, 403):
        r.cool(600, f"HTTP {status}, check the key or its credit")
        return RouteFailed(f"{r.id}: HTTP {status}")
    if status in (404, 410):
        if r.picked:  # listed but not served to this account: auto takes the next one
            r.gone.add(r.picked)
            r.picked = ""
            r.failed += 1
            return NextModel(f"{r.id}: model not found")
        r.cool(600, "model not served any more")
        return RouteFailed(f"{r.id}: model not found")
    if status >= 500 or status == 408:
        r.strikes += 1
        r.cool(min(3 * 2 ** r.strikes, 60), f"HTTP {status}")
        return RouteFailed(f"{r.id}: HTTP {status}")
    return BadRequest(status, f"{r.id}: {short}")


def _won(r: Route) -> None:
    r.ok += 1
    r.strikes = 0
    r.cool_until = 0


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(90, connect=8), limits=httpx.Limits(max_connections=32))
    ready = [p.name for p in PROVIDERS.values() if p.ready]
    log.info("providers ready: %s, chain: %s", ready or "none", os.getenv("LLM_CHAIN") or DEFAULT_CHAIN)
    yield
    await app.state.http.aclose()


app = FastAPI(title="DeepSearchStack LLM gateway", lifespan=lifespan)


async def _whole(http: httpx.AsyncClient, r: Route, body: dict) -> dict:
    try:
        resp = await http.post(f"{r.provider.base_url}/chat/completions", json=body, headers=r.provider.headers())
    except httpx.HTTPError as e:
        r.cool(5, type(e).__name__)
        raise RouteFailed(f"{r.id}: {type(e).__name__}") from e
    if resp.status_code != 200:
        raise _judge(r, resp.status_code, resp.text, _retry_after(resp))
    try:
        out = resp.json()
        out["choices"][0]["message"]
    except (ValueError, KeyError, IndexError, TypeError) as e:
        r.cool(5, "unreadable answer")
        raise RouteFailed(f"{r.id}: unreadable answer") from e
    _won(r)
    out["model"] = r.id
    return out


async def _stream(http: httpx.AsyncClient, r: Route, body: dict):
    """Yield SSE lines. Raises RouteFailed only before the first yield."""
    started = whole = False
    try:
        async with http.stream(
            "POST", f"{r.provider.base_url}/chat/completions", json=body, headers=r.provider.headers(),
            timeout=httpx.Timeout(FIRST_TOKEN_S, connect=8),
        ) as resp:
            if resp.status_code != 200:
                raise _judge(r, resp.status_code, (await resp.aread()).decode("utf-8", "replace"), _retry_after(resp))
            lines = resp.aiter_lines()
            while True:
                try:
                    line = await asyncio.wait_for(anext(lines), STALL_S if started else FIRST_TOKEN_S)
                except StopAsyncIteration:
                    break
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    whole = True
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if "error" in chunk and not chunk.get("choices"):
                    raise RouteFailed(f"{r.id}: {str(chunk['error'])[:200]}")
                chunk["model"] = r.id
                started = True
                whole = whole or any(c.get("finish_reason") for c in chunk.get("choices") or [])
                yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
    except (TimeoutError, httpx.HTTPError) as e:
        why = "no token in time" if isinstance(e, (asyncio.TimeoutError, httpx.ReadTimeout)) else type(e).__name__
        if not started:
            r.cool(20, why)
            raise RouteFailed(f"{r.id}: {why}") from e
        whole = False
    if started and not whole:
        r.failed += 1
        r.last_error = "stopped mid-answer"
        yield f"data: {json.dumps({'error': {'message': f'{r.id} stopped mid-answer'}})}\n\n"
        return
    if not started:
        r.cool(5, "empty answer")
        raise RouteFailed(f"{r.id}: empty answer")
    _won(r)
    yield "data: [DONE]\n\n"


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    http: httpx.AsyncClient = request.app.state.http
    todo = chain(body.get("model", "auto"))
    tried: list[str] = []
    for i, r in enumerate(todo):  # may grow by one retry
        if not r.provider.ready:
            raise HTTPException(400, f"{r.provider.name} has no key or address configured")
        try:
            await _admit(r, last=i == len(todo) - 1)
            payload = {**body, "model": await pick(http, r), **r.provider.extra}
            if not body.get("stream"):
                return JSONResponse(await _whole(http, r, payload))
            gen = _stream(http, r, payload)
            first = await anext(gen)  # a failure here still has somewhere to go

            async def relay(first=first, gen=gen):
                yield first
                async for line in gen:
                    yield line

            return StreamingResponse(relay(), media_type="text/event-stream", headers={"x-route": r.id})
        except NextModel as e:
            tried.append(str(e))
            if len(r.gone) < 4:
                todo.insert(i + 1, r)
        except RouteFailed as e:
            tried.append(str(e))
        except BadRequest as e:
            if "stream_options" in e.detail and "stream_options" in body:  # not every server knows it
                body.pop("stream_options")
                todo.insert(i + 1, r)
                continue
            raise HTTPException(e.status, e.detail) from e
    raise HTTPException(503, "no model could answer. " + "; ".join(tried))


@app.get("/v1/models")
async def models(request: Request):
    """What each configured provider serves right now."""

    async def one(p: Provider) -> list[dict]:
        try:
            r = await request.app.state.http.get(f"{p.base_url}/models", headers=p.headers(), timeout=10)
            r.raise_for_status()
            return [{"id": f"{p.name}/{m['id'].removeprefix('models/')}", "object": "model", "owned_by": p.name} for m in r.json()["data"]]
        except (httpx.HTTPError, ValueError, KeyError) as e:
            log.warning("model list of %s failed: %s", p.name, type(e).__name__)
            return []

    lists = await asyncio.gather(*(one(p) for p in PROVIDERS.values() if p.ready))
    return {"object": "list", "data": [m for models in lists for m in models]}


@app.get("/health")
async def health():
    now = time.monotonic()
    try:
        todo = chain("auto")
    except HTTPException:
        todo = []
    return {
        "status": "ok" if todo else "no_model",
        "providers": {n: p.ready for n, p in PROVIDERS.items()},
        "chain": [
            {"model": r.id, "ok": r.ok, "failed": r.failed, "last_error": r.last_error,
             "resting_s": max(0, round(r.cool_until - now))}
            for r in todo
        ],
    }
