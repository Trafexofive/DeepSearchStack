#!/usr/bin/env python3
"""Ask the running stack questions with known answers, and count.

    make bench                     all 40, fast mode
    make bench ARGS="--mode deep --only 10 --save"

For 34 questions it counts: was the known fact in the answer, was a fitting site among the first five results and among the
sources used, how many sentences were backed by their source. For 6 questions about things that don't exist, the right
answer is to say so. The library is left out, so an earlier run can't help a later one.
"""

import argparse
import json
import os
import re
import statistics
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent


def ask(url: str, q: str, mode: str) -> dict:
    head = {"content-type": "application/json"}
    if token := os.getenv("DSS_TOKEN"):
        head["authorization"] = f"Bearer {token}"
    req = urllib.request.Request(f"{url}/api/ask", json.dumps({"query": q, "mode": mode, "library": False}).encode(), head)
    out = {"text": "", "sources": [], "results": [], "checks": [], "searched": []}
    with urllib.request.urlopen(req, timeout=180) as r:
        for line in r:
            if not line.startswith(b"data:"):
                continue
            e = json.loads(line[5:])
            kind = e.pop("type")
            if kind == "delta":
                out["text"] += e["text"]
            elif kind in ("sources", "results"):
                out[kind] = e[kind]
            elif kind == "check":
                out["checks"].append(e["status"])
            elif kind == "source":
                out["searched"].append(e)
            elif kind == "done":
                out |= {k: e[k] for k in ("status", "note", "ms", "times", "model")}
    return out


def judge(case: dict, a: dict) -> dict:
    told = a["status"] == "answered"
    row = {"q": case["q"], "status": a["status"], "s": a["ms"] / 1000, "first": a["times"].get("first_word", a["ms"]) / 1000,
           "backed": a["checks"].count("supported"), "sentences": len(a["checks"]), "model": a["model"]}
    if case.get("none"):  # an answer that says it found nothing counts too
        shy = re.search(r"\b(no|not|n't|none|never|fiction\w*|unable|unknown)\b", a["text"][:400], re.I)
        return row | {"right": not told or bool(shy)}
    fits = lambda items: any(re.search(case["site"], x["url"], re.I) for x in items)  # noqa: E731
    return row | {"right": told and bool(re.search(case["fact"], a["text"], re.I)), "found": fits(a["results"][:5]), "used": fits(a["sources"])}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=os.getenv("DSS_URL", "http://127.0.0.1:8083"))
    p.add_argument("--mode", default="fast", choices=["fast", "deep"])
    p.add_argument("--only", type=int, help="ask only the first N")
    p.add_argument("--at-once", type=int, default=2)
    p.add_argument("--save", action="store_true", help="write bench/results/<date>-<mode>.json")
    o = p.parse_args()
    cases = [json.loads(x) for x in (HERE / "questions.jsonl").read_text().splitlines() if x.strip()][: o.only]

    def one(case: dict) -> dict:
        try:
            row = judge(case, ask(o.url, case["q"], o.mode))
        except (OSError, ValueError, KeyError) as e:
            row = {"q": case["q"], "status": type(e).__name__, "right": False, "s": 0, "first": 0, "backed": 0, "sentences": 0, "found": False, "used": False}
        print(f"{'ok  ' if row['right'] else 'MISS'} {row['s']:5.1f} s  {row['backed']:2}/{row['sentences']:<2} {row['status']:14} {case['q']}", flush=True)
        return row

    with ThreadPoolExecutor(o.at_once) as pool:
        rows = list(pool.map(one, cases))
    real = [r for c, r in zip(cases, rows, strict=True) if not c.get("none")]
    fake = [r for c, r in zip(cases, rows, strict=True) if c.get("none")]
    timed = [r for r in rows if r["s"]] or [{"s": 0, "first": 0}]
    share = lambda rs, k: f"{sum(r[k] for r in rs)} of {len(rs)}"  # noqa: E731
    total = {"mode": o.mode, "right answer": share(real, "right"), "fitting site in the first five": share(real, "found"),
             "fitting site used": share(real, "used"), "said so when there is no answer": share(fake, "right"),
             "sentences backed by their source": f"{sum(r['backed'] for r in rows)} of {sum(r['sentences'] for r in rows)}",
             "seconds to the first word, median": round(statistics.median(r["first"] for r in timed), 1),
             "seconds to the end, median": round(statistics.median(r["s"] for r in timed), 1),
             "seconds to the end, slowest": round(max(r["s"] for r in timed), 1),
             "models": ", ".join(sorted({r.get("model", "") for r in rows} - {""}))}
    print()
    for k, v in total.items():
        print(f"{k:38} {v}")
    if o.save:
        out = HERE / "results" / f"{time.strftime('%Y-%m-%d')}-{o.mode}.json"
        out.parent.mkdir(exist_ok=True)
        out.write_text(json.dumps({"total": total, "rows": rows}, indent=1, ensure_ascii=False) + "\n")
        print(f"\nsaved {out}")


if __name__ == "__main__":
    main()
