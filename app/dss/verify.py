"""Does the source say what the answer says it says?

Every sentence of an answer is compared with the passages it cites. The result
is the best matching quote and one of:

    supported    the cited passage says this
    partial      some of it is there, or a figure is missing from the quote
    unsupported  the cited passages don't say this
    conflict     a cited passage says something else
    uncited      a claim without a source
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from . import models
from .text import sentences, terms, words

CITE = re.compile(r"\[(\d{1,2})\]")
SUPPORTED, PARTIAL, CONFLICT = 0.7, 0.2, 0.8


@dataclass
class Check:
    status: str
    cites: list[int]
    source: int = 0
    passage: int = -1
    quote: str = ""
    score: float = 0.0
    missing: list[str] | None = None  # figures in the sentence that the quote doesn't have

    def dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in (None, [], "")} | {"cites": self.cites}


def normal_cites(text: str) -> str:
    """Models write citations many ways. Make all of them [1][2]."""
    text = text.replace("【", "[").replace("】", "]")
    text = re.sub(r"\[(?:source|sources|passage|ref)?\s*(\d{1,2}(?:\s*[,;&]\s*(?:source\s*)?\d{1,2})+)\]",
                  lambda m: "".join(f"[{n}]" for n in re.findall(r"\d+", m[1])), text, flags=re.I)
    return re.sub(r"\[(?:source|passage|ref)\s*(\d{1,2})\]", r"[\1]", text, flags=re.I)


def is_claim(sentence: str) -> bool:
    bare = CITE.sub("", sentence).strip(" *-#>`|\n")
    return len(words(bare)) >= 4 and not sentence.lstrip().startswith(("#", "```", "|")) and not bare.endswith((":", "?"))


def _windows(text: str) -> list[str]:
    """Runs of one and two sentences, and of up to four short ones: long enough to carry a claim, short enough to show as a quote."""
    spans = []
    at = 0
    for line in text.split("\n"):
        spans += [(at + a, at + b) for a, b in sentences(line)]
        at += len(line) + 1
    out = []
    for i, (a, _) in enumerate(spans):
        for n in range(1, 5):
            if i + n <= len(spans):
                quote = text[a : spans[i + n - 1][1]]
                if len(quote) < (900 if n <= 2 else 260):
                    out.append(quote)
    return out or [text[:900]]


def _plain(text: str) -> str:
    return " ".join(words(text.lower()))


def check(sentence: str, cited: dict[int, list[tuple[int, str, str]]], known: int, before: str = "") -> Check:
    """cited: source number -> [(passage id, text, its title and heading)], for every source the model was shown."""
    cites = list(dict.fromkeys(int(n) for n in CITE.findall(sentence)))
    claim = CITE.sub("", sentence).replace("**", "").strip(" *-\n")
    valid = [n for n in cites if 1 <= n <= known]
    if not cites:
        return Check("uncited", [])
    if not valid:
        return Check("unsupported", cites)

    want = set(terms(claim))
    pool = [(n, pid, w, head) for n in valid for pid, text, head in cited.get(n, []) for w in _windows(text)]
    if not pool:
        return Check("unsupported", cites)
    pool.sort(key=lambda p: -len(want & set(terms(p[2]))) / (len(want) + 0.02 * len(p[2].split())))
    pool = pool[:10]
    # Once as it stands, once under its heading: a heading muddles a plain sentence, but names what "it" is.
    scores = models.entail([(w, claim) for _, _, w, _ in pool])
    if models.judges():
        headed = models.entail([(f"{head}. {w}", claim) for _, _, w, head in pool])
        scores = [x if x[1] >= CONFLICT else max(x, y) for x, y in zip(scores, headed, strict=True)]
    exact = _plain(claim)
    scores = [(1.0, 0.0) if f" {exact} " in f" {_plain(p[2])} " else s for p, s in zip(pool, scores, strict=True)]
    if before and re.match(r"(it|this|that|these|those|they|he|she|its|their|both)\b", claim, re.I):
        whole = f"{CITE.sub('', before).strip()} {claim}"  # a pronoun may need the sentence it points to
        joined = models.entail([(f"{head}. {w}", whole) for _, _, w, head in pool])
        scores = [max(x, y) for x, y in zip(scores, joined, strict=True)]

    figures = models.numbers(CITE.sub("", sentence))
    ranked = sorted(zip(scores, pool, strict=True),
                    key=lambda s: s[0][0] - 0.15 * len(figures - models.numbers(s[1][2])) - 0.002 * len(s[1][2].split()), reverse=True)
    (yes, _), (n, pid, quote, _) = ranked[0]
    missing = sorted(figures - models.numbers(quote))
    if missing:  # the figure may stand elsewhere in the same source
        whole = set().union(*(models.numbers(t) for k in valid for _, t, _ in cited.get(k, [])))
        missing = [f for f in missing if f not in whole]
    told = {f: t for t in re.findall(r"\d[\d,.]*\d|\d", sentence) for f in models.numbers(t)}
    missing = [told.get(f, f) for f in missing]  # as the sentence writes them
    no = max(s[1] for s in scores)
    if yes >= SUPPORTED and not missing:
        status = "supported"
    elif no >= CONFLICT and no > yes:
        status = "conflict"
        _, (n, pid, quote, _) = max(zip(scores, pool, strict=True), key=lambda s: s[0][1])
    elif yes >= PARTIAL or (len(want & set(terms(quote))) / max(1, len(want)) >= 0.6 and not missing):
        status = "partial"
    else:
        status = "unsupported"
    return Check(status, cites, n, pid, " ".join(quote.split()), round(yes, 3), missing or None)
