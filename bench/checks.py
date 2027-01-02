"""How often is the checker right? Labelled sentences in, a table out.

    make checks        runs it inside the app container, needs no key

bench/checks.jsonl has sentences about twelve short passages, each marked by hand:
yes (the passage says it), no (it doesn't say), opposite (it says otherwise).
What matters most is the first number: a sentence that isn't backed must not turn green.
"""

import json
import sys
from collections import Counter

from dss import models, verify

rows = [json.loads(line) for line in sys.stdin if line.strip()]
table, wrong = Counter(), []
for r in rows:
    got = verify.check(r["sentence"].rstrip(".") + " [1].", {1: [(1, r["passage"], r["title"])]}, 1)
    table[r["want"], got.status] += 1
    if "-v" in sys.argv:
        (yes_, no_), = models.entail([(r["passage"], r["sentence"])])
        print(f"{r['want']:9} {got.status:11} {got.score:.3f}  whole passage: yes {yes_:.3f} no {no_:.3f}  {r['sentence']}")
    if (got.status == "supported") != (r["want"] == "yes"):
        wrong.append((r["want"], got.status, got.score, r["sentence"]))

kinds = ("supported", "partial", "unsupported", "conflict")
print(f"{'':10}" + "".join(f"{k:>13}" for k in kinds))
for want in ("yes", "no", "opposite"):
    print(f"{want:10}" + "".join(f"{table[want, k]:13}" for k in kinds))
for w in wrong:
    print("  want {:9} got {:11} {:.3f}  {}".format(*w))
yes = sum(n for (w, _), n in table.items() if w == "yes")
green = sum(n for (_, k), n in table.items() if k == "supported")
false = green - table["yes", "supported"]
print(f"models: {models.state()['entail']}")
print(f"{false} of {len(rows) - yes} sentences without backing turned green, {table['yes', 'supported']} of {yes} backed ones did")
