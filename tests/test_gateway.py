import httpx
import pytest


@pytest.fixture
def gw(world):
    def call(model="auto", stream=False):
        body = {"model": model, "messages": [{"role": "user", "content": "[1] T (s)\nHello there world.\n\nQuestion: hi"}], "stream": stream}
        return httpx.post(f"{world.gateway}/v1/chat/completions", json=body, timeout=30)
    return call


def test_first_in_chain_answers_and_key_stays_here(world, gw):
    r = gw()
    assert r.status_code == 200 and r.json()["model"] == "nvidia/small"
    assert world.state()["calls"][-1] == ["nvidia", "small", "Bearer key-n"]
    assert "key-n" not in httpx.get(f"{world.gateway}/health").text


def test_auto_reads_the_live_catalog_and_skips_what_is_listed_but_gone(world):
    import subprocess
    import sys

    from conftest import ROOT, _port

    world.set(llm={"nvidia": "listed but gone"})
    port = _port()
    env = {"NVIDIA_BASE_URL": f"{world.url}/nvidia/v1", "NVIDIA_API_KEY": "a", "GEMINI_BASE_URL": f"{world.url}/gemini/v1", "GEMINI_API_KEY": "b", "PATH": ""}
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT / "gateway", env=env)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", transport=httpx.HTTPTransport(retries=8), timeout=20) as c:
            ask = lambda m: c.post("/v1/chat/completions", json={"model": m, "messages": [{"role": "user", "content": "x"}]}).json()["model"]  # noqa: E731
            assert ask("auto") == "nvidia/meta/llama-3.3-70b-instruct"
            assert ask("auto") == "nvidia/meta/llama-3.3-70b-instruct"
            assert ask("gemini/auto") == "gemini/gemini-flash-latest"
            asked = [m for who, m, _ in world.state()["calls"] if who == "nvidia"]
            assert asked == ["openai/gpt-oss-120b"] + ["meta/llama-3.3-70b-instruct"] * 2
    finally:
        p.terminate()
        p.wait()


@pytest.mark.parametrize("how", ["429", "500", "stall", "empty"])
def test_falls_over_before_the_first_token(world, how):
    model = f"nvidia/{how}"  # a route of its own, so its rest doesn't leak into the next test
    import subprocess
    import sys

    from conftest import ROOT, _port

    world.set(llm={"nvidia": how})
    port = _port()
    env = {"NVIDIA_BASE_URL": f"{world.url}/nvidia/v1", "NVIDIA_API_KEY": "a", "GEMINI_BASE_URL": f"{world.url}/gemini/v1", "GEMINI_API_KEY": "b",
           "LLM_CHAIN": f"{model},gemini/small", "LLM_FIRST_TOKEN_S": "1", "PATH": ""}
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT / "gateway", env=env)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", transport=httpx.HTTPTransport(retries=8), timeout=20) as c:
            body = {"model": "auto", "stream": True, "messages": [{"role": "user", "content": "x"}]}
            for _ in range(2):
                r = c.post("/v1/chat/completions", json=body)
                assert r.status_code == 200 and r.headers["x-route"] == "gemini/small" and "[DONE]" in r.text
            chain = c.get("/health").json()["chain"]
            assert chain[0]["resting_s"] > 0 and chain[0]["last_error"] and chain[1]["ok"] == 2
            asked = [m for who, m, _ in world.state()["calls"] if who == "nvidia"]
            assert len(asked) == 1, "a resting route is not asked again"
            world.set(llm={"nvidia": "ok", "gemini": "daily"})
            r = c.post("/v1/chat/completions", json=body)
            if how == "429":  # rests 30 s, longer than a request may wait when there is another route, so nothing is left
                assert r.status_code == 503 and "daily quota" in r.text and "rate limited" in r.text
    finally:
        p.terminate()
        p.wait()


def test_cut_off_mid_answer_is_reported_not_restarted(world, gw):
    world.set(llm={"gemini": "cut"})
    r = gw("gemini/cut", stream=True)
    assert "stopped mid-answer" in r.text and "[DONE]" not in r.text


def test_wrong_request_is_not_sent_around(world, gw):
    world.set(llm={"nvidia": "400"})
    r = gw()
    assert r.status_code == 400 and [c[0] for c in world.state()["calls"]] == ["nvidia"]


def test_server_without_stream_options(world):
    world.set(llm={"nvidia": "picky"})
    r = httpx.post(f"{world.gateway}/v1/chat/completions", json={"model": "nvidia/picky", "stream": True, "stream_options": {"include_usage": True},
                                                                "messages": [{"role": "user", "content": "x"}]})
    assert r.status_code == 200 and "[DONE]" in r.text


def test_unknown_and_unconfigured(gw):
    assert gw("llama").status_code == 400
    assert gw("groq/x").status_code == 400


def test_models(world):
    ids = [m["id"] for m in httpx.get(f"{world.gateway}/v1/models").json()["data"]]
    assert "nvidia/small" in ids and "gemini/gemini-flash-latest" in ids


def test_budget():
    import importlib.util

    from conftest import ROOT
    spec = importlib.util.spec_from_file_location("gateway_main", ROOT / "gateway/main.py")
    g = importlib.util.module_from_spec(spec)
    import sys
    sys.modules["gateway_main"] = g
    spec.loader.exec_module(g)
    b = g.Budget(2)
    assert b.take(0) == 0 and b.take(1) == 0 and b.take(10) == 50 and b.take(60.5) == 0
