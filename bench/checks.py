"""How often is the checker right? Labelled sentences in, two tables out.

    make checks            runs it inside the app container, needs no key
    make checks ARGS=-v    and shows every sentence

bench/checks.jsonl has sentences about short passages, each marked by hand: yes (the passage says it), no (it doesn't
say), opposite (it says otherwise). The thresholds were set while looking at the "tuned" ones. The "fresh" ones were
written and marked before they were first run, so they are the honest number.
What matters most is that a sentence without backing doesn't turn green.
"""

import json
import sys
from collections import Counter

from dss import models, verify

KINDS = ("supported", "partial", "unsupported", "conflict")
rows = [json.loads(line) for line in sys.stdin if line.strip()]
print("model:", models.state()["entail"])
for name in ("tuned", "fresh"):
    table, show = Counter(), []
    for r in (r for r in rows if r["set"] == name):
        got = verify.check(r["sentence"].rstrip(".") + " [1].", {1: [(1, r["passage"], r["title"])]}, 1)
        table[r["want"], got.status] += 1
        right = (got.status == "supported") == (r["want"] == "yes")
        if not right or "-v" in sys.argv:
            show.append(f"  {'     ' if right else 'WRONG'} {r['want']:9}{got.status:12}{got.score:.3f}  {r['sentence']}"
                        + ("" if right else f"\n{'':36}{got.quote}"))
    print(f"\n{name:12}" + "".join(f"{k:>13}" for k in KINDS))
    for want in ("yes", "no", "opposite"):
        print(f"  {want:10}" + "".join(f"{table[want, k]:13}" for k in KINDS))
    yes = sum(table["yes", k] for k in KINDS)
    false = table["no", "supported"] + table["opposite", "supported"]
    print(f"  {false} of {table.total() - yes} without backing turned green, {table['yes', 'supported']} of {yes} with backing did")
    print("\n".join(show))
