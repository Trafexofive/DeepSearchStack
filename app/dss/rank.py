"""Many result lists in, one out."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from . import models
from .sources import Hit

K = 60  # the usual constant of reciprocal rank fusion
_TRACK = re.compile(r"^(utm_\w+|fbclid|gclid|msclkid|mc_[ce]id|igshid|ref|ref_src|source|si|spm|_hs\w+|srsltid)$", re.I)


@dataclass
class Result:
    url: str
    title: str
    snippet: str
    published: str | None
    body: str
    found_by: list[str] = field(default_factory=list)
    fused: float = 0.0
    score: float = 0.0

    @property
    def site(self) -> str:
        return urlsplit(self.url).netloc.removeprefix("www.")


def same(url: str) -> str:
    """One key for the addresses of one page."""
    u = urlsplit(url)
    host = u.netloc.lower().removeprefix("www.").removeprefix("m.").replace(".m.wikipedia.org", ".wikipedia.org")
    path = re.sub(r"/(index\.(html?|php))?$", "", u.path)
    if host == "arxiv.org":
        path = re.sub(r"^/(pdf|html)/", "/abs/", path)
        path = re.sub(r"(v\d+)?(\.pdf)?$", "", path)
    query = urlencode(sorted((k, v) for k, v in parse_qsl(u.query) if not _TRACK.match(k)))
    return urlunsplit(("", host, path, query, ""))


def clean(url: str) -> str:
    u = urlsplit(url)
    query = urlencode([(k, v) for k, v in parse_qsl(u.query, keep_blank_values=True) if not _TRACK.match(k)])
    frag = "" if not u.fragment.startswith(("!", "/")) else u.fragment
    return urlunsplit((u.scheme, u.netloc, u.path, query, frag))


def fuse(lists: list[list[Hit]]) -> list[Result]:
    """Reciprocal rank fusion. Engines inside SearXNG count as separate voices."""
    found: dict[str, Result] = {}
    for hits in lists:
        for rank, h in enumerate(hits):
            key = same(h.url)
            r = found.get(key)
            if r is None:
                r = found[key] = Result(clean(h.url), h.title, h.snippet, h.published, h.body)
            voices = [v for v in (h.engines or [h.source]) if v not in r.found_by]
            r.found_by += voices
            r.fused += max(1, len(voices)) ** 0.5 / (K + rank + 1)
            r.snippet = max(r.snippet, h.snippet, key=len)
            r.body = max(r.body, h.body, key=len)
            r.published = r.published or h.published
    return sorted(found.values(), key=lambda r: -r.fused)


def order(query: str, results: list[Result], limit: int = 40) -> list[Result]:
    """Re-order the head by reading title and snippet against the question."""
    head = results[:limit]
    if not head:
        return []
    scores = models.rerank(query, [f"{r.title}. {r.snippet}"[:600] for r in head])
    top = max(r.fused for r in head)
    for r, s in zip(head, scores, strict=True):
        r.score = round(0.75 * s + 0.25 * r.fused / top, 4)
    return sorted(head, key=lambda r: -r.score) + results[limit:]
