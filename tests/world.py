"""A small internet for the tests: a search engine, web pages and a model.

The model is a stand-in with no brain. It copies sentences out of the sources
it is given, so a check that passes did compare real text with real text.
"""

import asyncio
import json
import os
import re
import sys

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse

app = FastAPI()
S = {"llm": {}, "calls": [], "hits": {}, "extra": "", "down": False}
PORT = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 0
PACE = float(os.getenv("PACE", "0.001"))  # seconds between two pieces of an answer
PAGE_HOST = os.getenv("PAGE_HOST", "127.0.0.{}")  # every page on a site of its own

RAFT = """<html lang=en><head><title>Raft consensus explained</title><meta name=author content="Ada Example"></head><body>
<nav><a href=/>Home</a><a href=/about>About</a></nav><article><h1>Raft consensus explained</h1>
<p>Raft is a consensus algorithm that keeps a replicated log in agreement across a group of servers. It was designed to be easy to
understand, and it splits the problem into leader election, log replication and safety.</p>
<h2>Leader election</h2><p>A follower that hears nothing from a leader for a while starts an election. Election timeouts are chosen
at random from a fixed interval such as 150 to 300 milliseconds. Random timeouts make split votes rare, because one server usually
times out first and wins before the others start.</p>
<h2>Log replication</h2><p>The leader accepts commands from clients and appends them to its own log. An entry is committed once the
leader has stored it on a majority of the servers. Committed entries are never lost as long as a majority survives.</p>
<pre><code>func (rf *Raft) startElection() { rf.term++ }</code></pre></article><footer>Cookie policy</footer></body></html>"""

PAXOS = """<html lang=en><head><title>Paxos in practice</title></head><body><article><h1>Paxos in practice</h1>
<p>Paxos was described by Leslie Lamport in 1989 and published in 1998. Engineers find it hard to implement, because the paper
leaves multi-decree operation mostly to the reader. Many systems therefore use a variant of their own.</p>
<p>Compared with Raft, Paxos allows gaps in the log, so a new leader has to fill them before it can continue. Raft forbids gaps,
which makes its leader change simpler to reason about and to test in a real system under load.</p></article></body></html>"""

BREAD = """<html><head><title>Sourdough for beginners</title></head><body><article><p>Mix 500 grams of flour with 350 grams of water and
let it rest for one hour. Add the starter and the salt, then fold the dough four times over two hours. Bake it in a closed pot at 240
degrees for thirty minutes, then open the lid and bake it for another fifteen minutes until the crust is dark brown.</p></article></body></html>"""

PAGES = {"/raft": RAFT, "/paxos": PAXOS, "/bread": BREAD,
         "/raft-notes": RAFT.replace("Raft consensus explained", "Notes on Raft").replace("150 to 300", "150 to 300 (or so)")}


def _words(n: int) -> str:
    return " ".join(f"filler{i}" for i in range(n))


@app.middleware("http")
async def count(request: Request, call_next):
    S["hits"][request.url.path] = S["hits"].get(request.url.path, 0) + 1
    return await call_next(request)


@app.get("/search")
async def search(q: str):
    if S["down"]:
        return JSONResponse({}, 500)
    rows = [("/raft", "Raft consensus explained", "How Raft elects a leader with random election timeouts"),
            ("/blocked", "Raft members only", "Raft election, for members"),
            ("/paxos", "Paxos in practice", "Paxos compared with the Raft consensus algorithm"),
            ("/raft-notes?utm_source=x", "Notes on Raft", "Leader election and log replication in Raft"),
            ("/gone", "Old Raft page", "Raft election timeouts, archived"),
            ("/challenge", "Raft timeouts", "Raft election timeout values"),
            ("/bread", "Sourdough for beginners", "Flour, water and salt")]
    return {"results": [{"url": f"http://{PAGE_HOST.format(i)}:{PORT}{u}", "title": t, "content": c,
                         "engines": ["one", "two"] if u == "/raft" else ["one"]} for i, (u, t, c) in enumerate(rows, 2)]}


@app.get("/blocked")
async def blocked():
    return HTMLResponse("no", 403)


@app.get("/gone")
async def gone():
    return HTMLResponse("not here", 404)


@app.get("/challenge")
async def challenge():
    return HTMLResponse("<html><head><title>Just a moment...</title></head><body>Checking your browser before you continue</body></html>")


@app.get("/slow")
async def slow():
    await asyncio.sleep(30)


@app.get("/to-private")
async def to_private():
    return RedirectResponse("http://169.254.169.254/latest/meta-data")


@app.get("/loop")
async def loop():
    return RedirectResponse("/loop")


@app.get("/big")
async def big():
    async def body():
        for _ in range(60):
            yield b"x" * 1_000_000
    return StreamingResponse(body(), media_type="text/html")


@app.get("/picture")
async def picture():
    return Response(b"\x89PNG....", media_type="image/png")


@app.get("/notes.txt")
async def notes():
    return PlainTextResponse("Notes on timeouts\n\n" + "The default timeout is five seconds and it can be changed. " * 12)


@app.get("/shell")
async def shell():
    return HTMLResponse("<html><head><script defer src=/app.js></script></head><body><div id=root></div></body></html>")


@app.get("/app.js")
async def app_js():
    return Response("document.getElementById('root').innerHTML = '<article><h1>Drawn by a script</h1><p>' + "
                    "'The harbour light turns once every twelve seconds and can be seen for twenty miles. '.repeat(12) + '</p></article>'",
                    media_type="text/javascript")


@app.get("/robots.txt")
async def robots():
    return PlainTextResponse(f"User-agent: *\nDisallow: /private/\nSitemap: http://127.0.0.1:{PORT}/sitemap.xml\n")


@app.get("/sitemap.xml")
async def sitemap():
    base = f"http://127.0.0.1:{PORT}"
    urls = [f"{base}/docs/{i}" for i in range(1, 8)] + [f"{base}/private/x", f"{base}/raft", f"{base}/docs/pic.png"]
    return Response("<urlset>" + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>", media_type="application/xml")


@app.get("/docs/{n}")
async def docs(n: str):
    if n == "5":
        return HTMLResponse("gone", 410)
    return HTMLResponse(f"<html><head><title>Chapter {n}</title></head><body><article><p>Chapter {n} explains widget number {n}. " +
                        f"Widget {n} turns clockwise and weighs {n}0 grams. " * 12 + "</p></article></body></html>")


# ── the model ─────────────────────────────────────────────────────────────

def _write(messages: list[dict]) -> str:
    ask = messages[-1]["content"]
    if "web searches" in ask:
        return "1. raft leader election timeout\n2. raft log replication\n"
    if "Rewrite the follow-up" in ask:
        return "How does Raft replicate its log?"
    found = re.findall(r"^\[(\d+)\] .*\n((?:(?!^\[\d+\] |^Question:).*\n?)+)", ask, re.M)
    out = []
    for n, text in found[:3]:
        line = re.sub(r"^\(.*?\) ", "", " ".join(text.split("\n…\n")[0].split()))
        first = re.split(r"(?<=[.])\s", line)[0]
        out.append(f"{first.rstrip('.')} [{n}].")
    return " ".join(out) + S["extra"]


@app.post("/{provider}/v1/chat/completions")
async def chat(provider: str, request: Request):
    body = await request.json()
    S["calls"].append((provider, body["model"], request.headers.get("authorization", "")))
    how = S["llm"].get(provider, "ok")
    if how == "listed but gone" and body["model"] == "openai/gpt-oss-120b":
        return JSONResponse({"detail": "Function not found for account"}, 404)
    if isinstance(how, list):
        how = how.pop(0) if how else "ok"
    if how == "429":
        return JSONResponse({"error": "slow down"}, 429, {"retry-after": "30"})
    if how == "daily":
        return JSONResponse({"error": {"message": "Quota exceeded: GenerateRequestsPerDayPerProject"}}, 429)
    if how == "500":
        return JSONResponse({"error": "oops"}, 500)
    if how == "400":
        return JSONResponse({"error": "messages: bad"}, 400)
    if how == "picky" and "stream_options" in body:
        return JSONResponse({"error": "unknown field stream_options"}, 400)
    text = how[5:] if how.startswith("text:") else _write(body["messages"])
    if not body.get("stream"):
        return {"id": "x", "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}], "usage": {"total_tokens": 9}}

    async def body_():
        if how == "stall":
            await asyncio.sleep(30)
        if how == "empty":
            yield "data: [DONE]\n\n"
            return
        for i, piece in enumerate(re.findall(r"(?s).{1,7}", text)):
            if how == "cut" and i == 1:
                raise RuntimeError("the line went dead")
            yield f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n"
            await asyncio.sleep(PACE)
        yield f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 700, 'completion_tokens': 60}})}\n\ndata: [DONE]\n\n"
    return StreamingResponse(body_(), media_type="text/event-stream")


@app.get("/{provider}/v1/models")
async def models(provider: str):
    return {"data": [{"id": m} for m in ("small", "models/flash-embedding", "models/gemini-flash-latest", "nvidia/llama-3-embed",
                                         "openai/gpt-oss-120b", "meta/llama-3.3-70b-instruct")]}


@app.post("/_set")
async def set_(request: Request):
    S.update({"llm": {}, "calls": [], "hits": {}, "extra": "", "down": False} | await request.json())


@app.get("/healthz")
async def healthz():
    return PlainTextResponse("OK")


@app.get("/_state")
async def state():
    return S


@app.get("/{path:path}")
async def page(path: str):
    html = PAGES.get("/" + path)
    return HTMLResponse(html) if html else HTMLResponse("nothing here", 404)
