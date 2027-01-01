"""Where results come from.

SearXNG covers the open web. The rest are public APIs of places that know one
subject well; each says for which questions it is worth asking. Several return
the text itself (an abstract, a question's body), so a paper behind a publisher's
page can still be quoted.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from itertools import zip_longest
from urllib.parse import quote

import httpx

from . import config
from .text import STOP, clip, words


@dataclass
class Hit:
    title: str
    url: str
    snippet: str = ""
    published: str | None = None
    body: str = ""  # quotable text that came with the result
    source: str = ""
    engines: list[str] = field(default_factory=list)


Fetch = Callable[[httpx.AsyncClient, str, int], Awaitable[list[Hit]]]


def _bare(html: str) -> str:
    from html import unescape

    html = re.sub(r"<pre><code[^>]*>(.*?)</code></pre>", lambda m: f"\n```\n{m[1].strip()}\n```\n", html, flags=re.S)
    html = re.sub(r"</?code>", "`", re.sub(r"<(p|br|li|h\d)\b[^>]*>", "\n", html))
    return unescape(re.sub(r"<[^>]+>", "", html)).strip()


def _key(query: str) -> str:
    """The query without filler, for APIs that need every word to match."""
    return " ".join(w for w in words(query) if w not in STOP) or query


_GENERIC = frozenset("""best good better fast faster fastest simple easy popular modern lightweight small tool tools library libraries package
packages crate crates repo repository github npm open source alternative alternatives framework written rust cargo javascript typescript node
node.js nodejs keep keeps support supports let lets using want need like recommend recommended compare vs versus difference between""".split())


async def _registry(ask: Callable[[str], Awaitable[list[Hit]]], q: str, sizes: tuple[int, ...], n: int, gap: float = 0.0) -> list[Hit]:
    """Package indexes match names and one-line descriptions, so a whole question finds nothing there.
    Ask with its first few telling words, then with fewer, and take turns between the lists."""
    telling = [w for w in dict.fromkeys(_key(q).split()) if w not in _GENERIC] or _key(q).split()
    lists = []
    for i, text in enumerate(dict.fromkeys(" ".join(telling[:k]) for k in sizes)):
        if i and gap:
            await asyncio.sleep(gap)
        lists.append(await ask(text))
    out = [h for row in zip_longest(*lists) for h in row if h]
    return list({h.url: h for h in reversed(out)}.values())[::-1][: n * 2]


async def _get(http: httpx.AsyncClient, url: str, **params):
    r = await http.get(url, params=params)
    r.raise_for_status()
    return r.json()


async def searxng(http, q, n):
    data = await _get(http, f"{config.SEARXNG}/search", q=q, format="json")
    return [Hit(r.get("title", ""), r["url"], r.get("content") or "", (r.get("publishedDate") or "")[:10] or None,
                engines=r.get("engines") or []) for r in data["results"][: n * 2] if r.get("url")]


def _wiki(api: str, page: str) -> Fetch:
    async def run(http, q, n):
        data = await _get(http, api, action="query", format="json", generator="search", gsrsearch=_key(q), gsrlimit=n,
                          prop="extracts|info", exintro=1, explaintext=1, exlimit="max", inprop="url")
        pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p["index"])
        return [Hit(p["title"], page + quote(p["title"].replace(" ", "_"), safe="/:()_,"), clip(p.get("extract") or "", 300),
                    body=p.get("extract") or "") for p in pages if "may refer to" not in (p.get("extract") or "")[:200]]
    return run


async def archwiki(http, q, n):
    data = await _get(http, "https://wiki.archlinux.org/api.php", action="query", list="search", srsearch=_key(q),
                      srlimit=n, format="json")
    return [Hit(r["title"], "https://wiki.archlinux.org/title/" + quote(r["title"].replace(" ", "_")), _bare(r["snippet"]),
                r["timestamp"][:10]) for r in data["query"]["search"] if not re.search(r"\((?!.*English)[^)]+\)$", r["title"])]


async def stackexchange(http, q, n):
    data = await _get(http, "https://api.stackexchange.com/2.3/search/advanced", q=_key(q), site="stackoverflow",
                      sort="relevance", order="desc", pagesize=n, filter="withbody")
    return [Hit(_bare(r["title"]), r["link"], f"score {r['score']}, {r['answer_count']} answers. {clip(_bare(r['body']), 240)}",
                time.strftime("%Y-%m-%d", time.gmtime(r["creation_date"]))) for r in data["items"] if r["answer_count"]]


async def hackernews(http, q, n):
    data = await _get(http, "https://hn.algolia.com/api/v1/search", query=_key(q), tags="story", hitsPerPage=n)
    return [Hit(r["title"], f"https://news.ycombinator.com/item?id={r['objectID']}",
                f"{r.get('points') or 0} points, {r.get('num_comments') or 0} comments", r["created_at"][:10])
            for r in data["hits"] if r.get("title") and (r.get("num_comments") or 0) >= 3]


async def github(http, q, n):
    head = {"Accept": "application/vnd.github+json"}
    if config.GITHUB_TOKEN:
        head["Authorization"] = f"Bearer {config.GITHUB_TOKEN}"

    async def ask(text: str) -> list[Hit]:
        r = await http.get("https://api.github.com/search/repositories", params={"q": text, "per_page": n}, headers=head)
        r.raise_for_status()
        return [Hit(i["full_name"], i["html_url"], f"{i.get('description') or ''} ({i['stargazers_count']} stars, {i.get('language') or 'docs'})",
                    i["pushed_at"][:10]) for i in r.json()["items"]]

    return await _registry(ask, q, (3, 2), n)


async def npm(http, q, n):
    async def ask(text: str) -> list[Hit]:
        data = await _get(http, "https://registry.npmjs.org/-/v1/search", text=text, size=n)
        return [Hit(f"{p['name']} {p['version']}", f"https://www.npmjs.com/package/{p['name']}", p.get("description") or "",
                    p["date"][:10]) for p in (o["package"] for o in data["objects"])]

    return await _registry(ask, q, (3, 2), n)


async def crates(http, q, n):
    async def ask(text: str) -> list[Hit]:
        data = await _get(http, "https://crates.io/api/v1/crates", q=text, per_page=n + 2)
        return [Hit(f"{c['name']} {c['max_version']}", f"https://crates.io/crates/{c['name']}",
                    f"{(c.get('description') or '').strip()} ({c['downloads']} downloads)", c["updated_at"][:10]) for c in data["crates"]]

    return await _registry(ask, q, (2, 1), n, gap=1.0)  # crates.io asks for one request a second


async def mdn(http, q, n):
    data = await _get(http, "https://developer.mozilla.org/api/v1/search", q=_key(q), size=n, locale="en-US")
    return [Hit(d["title"], "https://developer.mozilla.org" + d["mdn_url"], d.get("summary") or "") for d in data["documents"]]


async def arxiv(http, q, n):
    import xml.etree.ElementTree as ET

    search = " AND ".join(f"all:{w}" for w in _key(q).split()[:8])
    r = await http.get("https://export.arxiv.org/api/query", params={"search_query": search, "max_results": n, "sortBy": "relevance"})
    r.raise_for_status()
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(r.text).iterfind("a:entry", ns):
        text = " ".join(e.findtext("a:summary", "", ns).split())
        out.append(Hit(" ".join(e.findtext("a:title", "", ns).split()), e.findtext("a:id", "", ns).replace("http://", "https://"),
                       clip(text, 300), e.findtext("a:published", "", ns)[:10], body=text))
    return out


async def openalex(http, q, n):
    params = {"search": _key(q), "per-page": n,
              "select": "display_name,doi,id,publication_date,cited_by_count,abstract_inverted_index"}
    if config.CONTACT:
        params["mailto"] = config.CONTACT
    data = await _get(http, "https://api.openalex.org/works", **params)
    out = []
    for w in data["results"]:
        at = sorted((i, t) for t, where in (w.get("abstract_inverted_index") or {}).items() for i in where)
        text = " ".join(t for _, t in at)
        out.append(Hit(w.get("display_name") or "", w.get("doi") or w["id"],
                       f"cited {w['cited_by_count']} times. {clip(text, 260)}", w.get("publication_date"), body=text))
    return out


async def pubmed(http, q, n):
    import xml.etree.ElementTree as ET

    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    ids = (await _get(http, f"{base}/esearch.fcgi", db="pubmed", term=_key(q), retmode="json", retmax=n,
                      sort="relevance"))["esearchresult"]["idlist"]
    if not ids:
        return []
    r = await http.get(f"{base}/efetch.fcgi", params={"db": "pubmed", "id": ",".join(ids), "retmode": "xml"})
    r.raise_for_status()
    out = []
    for a in ET.fromstring(r.text).iterfind("PubmedArticle"):
        flat = lambda el: " ".join("".join(el.itertext()).split())  # noqa: E731
        text = " ".join(flat(x) for x in a.iterfind(".//AbstractText"))
        title = a.find(".//ArticleTitle")
        out.append(Hit(flat(title) if title is not None else "", f"https://pubmed.ncbi.nlm.nih.gov/{a.findtext('.//PMID')}/",
                       clip(text, 300), a.findtext(".//PubDate/Year"), body=text))
    return out


async def rfc(http, q, n):
    m = re.search(r"\brfc[\s-]?(\d{3,5})\b", q, re.I)
    if not m:
        return []
    d = await _get(http, f"https://datatracker.ietf.org/doc/rfc{m[1]}/doc.json")
    return [Hit(f"RFC {m[1]}: {d['title']}", f"https://www.rfc-editor.org/rfc/rfc{m[1]}.txt", clip(d.get("abstract") or "", 300),
                body=d.get("abstract") or "")]


async def nvd(http, q, n):
    m = re.search(r"\bCVE-\d{4}-\d{4,}\b", q, re.I)
    params = {"cveId": m[0].upper()} if m else {"keywordSearch": _key(q), "resultsPerPage": n}
    data = await _get(http, "https://services.nvd.nist.gov/rest/json/cves/2.0", **params)
    out = []
    for c in (v["cve"] for v in data["vulnerabilities"]):
        text = next((d["value"] for d in c["descriptions"] if d["lang"] == "en"), "")
        score = next((m["cvssData"]["baseScore"] for k in c.get("metrics", {}).values() for m in k), None)
        out.append(Hit(c["id"], f"https://nvd.nist.gov/vuln/detail/{c['id']}", clip(text, 300), c["published"][:10],
                       body=text + (f" CVSS base score {score}." if score else "")))
    return out


# ── when to ask whom ──────────────────────────────────────────────────────

_CODE = re.compile(
    r"\b(api|async|bash|bug|c\+\+|cargo|cli|code|compil\w*|config\w*|css|daemon|database|debug\w*|docker|error|exception|"
    r"framework|func\w*|gcc|git|github|go(lang)?|html|http|java|javascript|json|kernel|kubernetes|lib(rary)?|linux|"
    r"makefile|mutex|neovim|nginx|npm|package|parse\w*|pip|postgres\w*|python|react|redis|regex|repo\w*|rust|script|"
    r"segfault|server|shell|sql\w*|ssh|sys\w+|systemd|thread\w*|typescript|vim|wayland|webassembly|websocket)\b|[a-z]+_[a-z_]+|\w+\(\)",
    re.I)
_PAPER = re.compile(
    r"\b(algorithm|arxiv|attention|benchmark\w*|clinical|complexity|diffusion|embedding\w*|evidence|gene\w*|language models?|"
    r"meta-analysis|neural|paper|physics|proof|protein\w*|quantum|randomi[sz]ed|study|studies|survey|theorem|transformer\w*|trial\w*|llms?)\b", re.I)
_BIO = re.compile(
    r"\b(antibod\w*|bacteri\w*|blood|cancer|cells?|clinical|diabet\w*|disease\w*|dos(e|age)|drug\w*|dna|gene\w*|health|"
    r"infection\w*|medic\w*|patient\w*|protein\w*|sleep|symptom\w*|syndrome|therap\w*|trial\w*|vaccin\w*|virus\w*|vitamin\w*)\b", re.I)


_REPO = re.compile(r"\b(github|repo\w*|librar(y|ies)|tools?|alternatives?|open[- ]source|framework|client|plugin)\b", re.I)


@dataclass
class Source:
    name: str
    kind: str  # web, reference, paper, code, talk, security
    fetch: Fetch
    when: Callable[[str], bool] = lambda q: True
    limit: int = 6
    gap: float = 0.0  # seconds the API asks for between two requests
    ok: int = 0
    failed: int = 0
    ms: float = 0.0
    last_error: str = ""
    strikes: int = 0
    rest_until: float = 0.0
    next: float = 0.0

    def state(self) -> dict:
        return {"name": self.name, "kind": self.kind, "on": self.name not in config.SOURCES_OFF, "ok": self.ok,
                "failed": self.failed, "ms": round(self.ms), "last_error": self.last_error,
                "resting_s": max(0, round(self.rest_until - time.monotonic()))}


ALL = [
    Source("web", "web", searxng, limit=12),
    Source("wikipedia", "reference", _wiki("https://en.wikipedia.org/w/api.php", "https://en.wikipedia.org/wiki/"), limit=4),
    Source("archwiki", "reference", archwiki, lambda q: bool(_CODE.search(q)), limit=3),
    Source("mdn", "reference", mdn, lambda q: bool(re.search(r"\b(css|html|javascript|dom|browser|fetch|websocket|http|web ?api)\b", q, re.I)), limit=3),
    Source("rfc", "reference", rfc, lambda q: bool(re.search(r"\brfc[\s-]?\d", q, re.I)), limit=1),
    Source("stackoverflow", "talk", stackexchange, lambda q: bool(_CODE.search(q)), limit=5),
    Source("hackernews", "talk", hackernews, lambda q: bool(_CODE.search(q) or re.search(r"\b(vs|versus|opinion|experience|worth)\b", q, re.I)), limit=4),
    Source("github", "code", github, lambda q: bool(_REPO.search(q)), limit=5, gap=0.5),
    Source("npm", "code", npm, lambda q: bool(re.search(r"\b(npm|node(\.?js)?|typescript|javascript) ", q + " ", re.I)), limit=3),
    Source("crates", "code", crates, lambda q: bool(re.search(r"\b(crate|cargo|rust)\b", q, re.I)), limit=4, gap=2.0),
    Source("arxiv", "paper", arxiv, lambda q: bool(_PAPER.search(q)), limit=5, gap=3.0),
    Source("openalex", "paper", openalex, lambda q: bool(_PAPER.search(q) or _BIO.search(q)), limit=5),
    Source("pubmed", "paper", pubmed, lambda q: bool(_BIO.search(q)), limit=5, gap=0.4),
    Source("nvd", "security", nvd, lambda q: bool(re.search(r"\bcve\b|vulnerabilit|exploit|security (bug|hole|flaw)", q, re.I)), limit=4, gap=6.0),
]
KINDS = ("web", "reference", "paper", "code", "talk", "security")


def pick(query: str, kind: str = "auto") -> list[Source]:
    on = [s for s in ALL if s.name not in config.SOURCES_OFF]
    if kind == "all":
        return on
    if kind in KINDS:
        return [s for s in on if s.kind == kind]
    return [s for s in on if s.when(query)]


async def ask(s: Source, http: httpx.AsyncClient, query: str, timeout: float) -> tuple[list[Hit], str]:
    """(results, error). Never raises; a source that fails three times in a row rests."""
    now = time.monotonic()
    if s.rest_until > now:
        return [], f"resting: {s.last_error}"
    at = max(now, s.next)
    if at - now > timeout / 2:
        return [], "asked too recently"
    s.next = at + s.gap
    await asyncio.sleep(at - now)
    t0 = time.monotonic()
    try:
        hits = await asyncio.wait_for(s.fetch(http, query, s.limit), timeout)
        error = ""
    except httpx.HTTPStatusError as e:
        error = f"HTTP {e.response.status_code}"
    except (TimeoutError, httpx.TimeoutException):
        error = "too slow"
    except (httpx.HTTPError, KeyError, ValueError, TypeError, SyntaxError) as e:
        error = type(e).__name__
    if error:
        s.failed += 1
        s.strikes += 1
        s.last_error = error
        if s.strikes >= 3 or error == "HTTP 429":
            s.rest_until = time.monotonic() + min(60 * 2 ** max(0, s.strikes - 3), 1800)
        return [], error
    took = (time.monotonic() - t0) * 1000
    s.ms = took if not s.ok else 0.8 * s.ms + 0.2 * took
    s.ok += 1
    s.strikes = 0
    for h in hits:
        h.source = s.name
        h.title = " ".join(h.title.split())
        h.snippet = " ".join(h.snippet.split())
    return [h for h in hits if h.title and h.url.startswith("http")], ""
