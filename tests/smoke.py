"""Runs inside the stack (see smoke.yml): is every container up, and does a question get a checked answer?"""

import json
import os
import sys
import time
import urllib.request

APP = "http://app:8014"


def get(url: str, body: dict | None = None, timeout: float = 60):
    req = urllib.request.Request(url, json.dumps(body).encode() if body else None, {"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode()


def check(what: str, good: bool, detail: object = "") -> None:
    print(("ok    " if good else "FAIL  ") + what + (f"  {detail}" if detail else ""))
    if not good:
        sys.exit(1)


for _ in range(60):
    try:
        check("searxng answers", get("http://searxng:8080/healthz") == "OK")
        break
    except OSError:
        time.sleep(1)
else:
    check("searxng answers", False)

health = json.loads(get(f"{APP}/api/health"))
check("app, crawler and gateway answer", health["parts"]["crawler"]["up"] and health["parts"]["gateway"]["up"], health["version"])
t = time.time()
a = json.loads(get(f"{APP}/api/ask", {"query": "How does Raft choose its election timeout?", "stream": False}))
checked = [c for c in a["check"] if c["status"] == "supported"]
check("a question gets an answer", bool(a["answer"]), f"{time.time() - t:.1f} s, {len(a['sources'])} sources")
for c in [] if checked else a["check"]:
    print("     ", json.dumps(c))
check("its sentences are checked against the pages", len(checked) >= 1, f"{len(checked)} of {len(a['check'])} supported")
check("pages it read are in the library", json.loads(get(f"{APP}/api/library"))["counts"]["pages"] >= 2)
if not os.getenv("SMOKE_BARE"):  # set where the models and the browser can't be downloaded
    health = json.loads(get(f"{APP}/api/health"))
    check("the three ranking and checking models load", set(health["models"].values()) == {"ready"}, health["models"])
    page = json.loads(get(f"{APP}/api/read", {"url": "http://page2.test:9000/shell"}))
    check("a page drawn by a script is read with the browser", "twelve seconds" in page["markdown"], f"{page['words']} words, {page['ms']} ms")
print("all good")
