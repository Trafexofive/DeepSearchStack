"""Sites with a public API that says more than their page does."""

from __future__ import annotations

import asyncio
import os
import re

import httpx
from lxml import etree

from extract import html, page, strip_tags


async def _json(http: httpx.AsyncClient, url: str, **kw):
    r = await http.get(url, timeout=10, **kw)
    r.raise_for_status()
    return r.json()


async def arxiv(http, m) -> dict:
    """Title, authors and abstract. Ask for the /pdf/ address to get the whole paper."""
    r = await http.get(f"https://export.arxiv.org/api/query?id_list={m[1]}", timeout=10)
    r.raise_for_status()
    root = etree.fromstring(r.content, etree.XMLParser(resolve_entities=False, no_network=True))
    e = root.find("{*}entry")
    title = " ".join(e.findtext("{*}title").split())
    authors = ", ".join(a.findtext("{*}name") for a in e.iterfind("{*}author"))
    abstract = " ".join(e.findtext("{*}summary").split())
    return page(f"# {title}\n\n{authors}\n\n{abstract}", "arxiv", title=title, author=authors,
                published=e.findtext("{*}published")[:10], language="en")


async def github_issue(http, m) -> dict:
    owner, repo, number = m[1], m[2], m[4]
    token = os.getenv("GITHUB_TOKEN")
    head = {"Accept": "application/vnd.github+json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    base = f"https://api.github.com/repos/{owner}/{repo}/issues/{number}"
    issue, comments = await asyncio.gather(_json(http, base, headers=head),
                                           _json(http, f"{base}/comments?per_page=50", headers=head))
    parts = [f"# {issue['title']}", f"{owner}/{repo} #{number}, {issue['state']}, opened by {issue['user']['login']}",
             issue.get("body") or ""]
    parts += [f"## {c['user']['login']} on {c['created_at'][:10]}\n\n{c['body']}" for c in comments]
    return page("\n\n".join(parts), "github", title=issue["title"], author=issue["user"]["login"],
                published=issue["created_at"][:10], language="en")


async def github_repo(http, m) -> dict:
    token = os.getenv("GITHUB_TOKEN")
    head = {"Accept": "application/vnd.github.raw+json"} | ({"Authorization": f"Bearer {token}"} if token else {})
    r = await http.get(f"https://api.github.com/repos/{m[1]}/{m[2]}/readme", headers=head, timeout=10)
    r.raise_for_status()
    return page(_readme(r.text), "github", title=f"{m[1]}/{m[2]}", language="en")


def _readme(text: str) -> str:
    return re.sub(r"</?[a-zA-Z!][^>]{0,400}>", "", re.sub(r"<img[^>]*>|\[?!\[[^\]]*\]\([^)]*\)(\]\([^)]*\))?", "", text))


def _package(name: str, version: str, about: str, facts: dict, readme: str, via: str, published: str | None) -> dict:
    """What a registry knows about a package, as sentences, and then its readme."""
    told = ". ".join(f"{k} {v}" for k, v in facts.items() if v)
    return page(f"# {name}\n\n{about}\n\nThe current version is {version}. {told}.\n\n{readme}", via,
                title=f"{name} {version}", published=(published or "")[:10] or None, language="en")


async def crate(http, m) -> dict:
    d = await _json(http, f"https://crates.io/api/v1/crates/{m[1]}")
    c, v = d["crate"], d["versions"][0]
    r = await http.get(f"https://crates.io/api/v1/crates/{m[1]}/{v['num']}/readme", timeout=10, follow_redirects=True)
    readme = html(r.content, str(r.url), "utf-8")["markdown"] if r.status_code == 200 else ""
    return _package(c["name"], v["num"], c.get("description") or "", {
        "Downloads:": f"{c['downloads']:,}", "License:": v.get("license"), "It needs Rust": v.get("rust_version"), "Source:": c.get("repository"),
    }, readme, "crates.io", v["created_at"])


async def npm_package(http, m) -> dict:
    d = await _json(http, f"https://registry.npmjs.org/{m[1].replace('/', '%2f')}")
    latest = d["dist-tags"]["latest"]
    v = d["versions"][latest]
    license_ = v.get("license")
    return _package(d["name"], latest, v.get("description") or "", {
        "License:": license_ if isinstance(license_, str) else None, "It needs Node": (v.get("engines") or {}).get("node"),
        "Dependencies:": ", ".join(v.get("dependencies") or {}) or "none",
    }, _readme(d.get("readme") or ""), "npm", d.get("time", {}).get(latest))


async def pypi(http, m) -> dict:
    d = await _json(http, f"https://pypi.org/pypi/{m[1]}/json")
    i = d["info"]
    return _package(i["name"], i["version"], i.get("summary") or "", {
        "License:": i.get("license_expression"), "It needs Python": i.get("requires_python"),
    }, _readme(i.get("description") or ""), "pypi", (d.get("urls") or [{}])[0].get("upload_time"))


async def hackernews(http, m) -> dict:
    item = await _json(http, f"https://hn.algolia.com/api/v1/items/{m[1]}")
    parts = [f"# {item.get('title') or 'Hacker News comment'}", item.get("url") or "", strip_tags(item.get("text") or "")]

    def walk(node: dict, depth: int) -> None:
        for c in node.get("children") or []:
            if len(parts) > 200:
                return
            if c.get("text"):
                parts.append(f"{c.get('author')}: {strip_tags(c['text'])}")
            if depth < 4:
                walk(c, depth + 1)

    walk(item, 0)
    return page("\n\n".join(p for p in parts if p), "hackernews", title=item.get("title"), author=item.get("author"),
                published=(item.get("created_at") or "")[:10], language="en")


async def youtube(http, m) -> dict:
    from youtube_transcript_api import YouTubeTranscriptApi

    url = f"https://www.youtube.com/watch?v={m[1]}"
    about = await _json(http, "https://www.youtube.com/oembed", params={"url": url, "format": "json"})
    lines = await asyncio.to_thread(lambda: YouTubeTranscriptApi().fetch(m[1], languages=("en", "fr", "ar", "de", "es")))
    text = " ".join(s.text.replace("\n", " ") for s in lines)
    return page(f"# {about['title']}\n\n{text}", "youtube", title=about["title"], author=about.get("author_name"),
                language=lines.language_code[:2])


TABLE = [
    (re.compile(r"^https?://arxiv\.org/abs/([\w.\-/]+?)(?:v\d+)?/?(?:[?#].*)?$"), arxiv),
    (re.compile(r"^https?://github\.com/([\w.-]+)/([\w.-]+)/(issues|pull)/(\d+)"), github_issue),
    (re.compile(r"^https?://github\.com/(?!topics|search|features|orgs|sponsors)([\w.-]+)/([\w.-]+?)(?:\.git)?/?(?:[?#].*)?$"), github_repo),
    (re.compile(r"^https?://crates\.io/crates/([\w-]+)/?(?:[?#].*)?$"), crate),
    (re.compile(r"^https?://(?:www\.)?npmjs\.com/package/((?:@[\w.-]+/)?[\w.-]+)/?(?:[?#].*)?$"), npm_package),
    (re.compile(r"^https?://pypi\.org/project/([\w.-]+)/?(?:[?#].*)?$"), pypi),
    (re.compile(r"^https?://news\.ycombinator\.com/item\?id=(\d+)"), hackernews),
    (re.compile(r"^https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/)|youtu\.be/)([\w-]{11})"), youtube),
]


def match(url: str):
    for pattern, fn in TABLE:
        if m := pattern.match(url):
            return fn, m
    return None
