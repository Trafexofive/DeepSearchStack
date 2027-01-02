import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "crawler"), str(ROOT / "tests")]
os.environ.setdefault("DSS_MODELS", "/nonexistent")


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class World:
    def __init__(self, world: str, crawler: str, gateway: str, app: str):
        self.url, self.crawler, self.gateway = world, crawler, gateway
        self.api = httpx.Client(base_url=app, timeout=60)

    def set(self, **state) -> None:
        httpx.post(f"{self.url}/_set", json=state)

    def state(self) -> dict:
        return httpx.get(f"{self.url}/_state").json()

    def ask(self, query: str, **kw) -> list[dict]:
        import json

        with self.api.stream("POST", "/api/ask", json={"query": query, **kw}) as r:
            assert r.status_code == 200, r.read()
            return [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]

    def read(self, path: str, **kw) -> dict:
        url = path if "://" in path else self.url + path
        return httpx.post(f"{self.crawler}/read", json={"url": url, **kw}, timeout=40).json()


@pytest.fixture(scope="session")
def servers():
    """The real services on free ports, with world.py as the internet."""
    w, c, g, a = (_port() for _ in range(4))
    data = tempfile.mkdtemp(prefix="dss-test-")
    world = f"http://127.0.0.1:{w}"
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")} | {
        "CRAWLER_ALLOW_PRIVATE": "1", "CRAWLER_DATA": data, "DSS_DATA": data, "CRAWLER_URL": f"http://127.0.0.1:{c}",
        "GATEWAY_URL": f"http://127.0.0.1:{g}", "SEARXNG_URL": world, "CHROMIUM": "/no/browser/here",
        "NVIDIA_BASE_URL": f"{world}/nvidia/v1", "NVIDIA_API_KEY": "key-n", "GEMINI_BASE_URL": f"{world}/gemini/v1",
        "GEMINI_API_KEY": "key-g", "LLM_CHAIN": "nvidia/small,groq/none,gemini/small", "LLM_FIRST_TOKEN_S": "2",
        "SOURCES_OFF": "wikipedia,archwiki,mdn,rfc,stackoverflow,hackernews,github,npm,crates,arxiv,openalex,pubmed,nvd"}
    run = lambda app, port, cwd: subprocess.Popen(  # noqa: E731
        [sys.executable, "-m", "uvicorn", app, "--port", str(port), "--host", "0.0.0.0", "--log-level", "warning"], cwd=ROOT / cwd, env=env)
    (Path(data) / "port").write_text(str(w))
    procs = [run("world:app", w, "tests"), run("main:app", c, "crawler"), run("main:app", g, "gateway"), run("dss.main:app", a, "app")]
    for port in (w, c, g, a):
        for _ in range(150):
            try:
                httpx.get(f"http://127.0.0.1:{port}/health")
                break
            except httpx.HTTPError:
                time.sleep(0.1)
    yield World(world, f"http://127.0.0.1:{c}", f"http://127.0.0.1:{g}", f"http://127.0.0.1:{a}")
    for p in procs:
        p.kill()
        p.wait()


@pytest.fixture
def world(servers):
    servers.set()
    return servers
