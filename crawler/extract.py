"""Bytes in, clean markdown out. Runs in a worker process with a time limit,
because the input comes from strangers."""

from __future__ import annotations

import io
import re
import warnings
from html import unescape

MAX_CHARS = 400_000
warnings.filterwarnings("ignore", "SOCKS support in urllib3")  # trafilatura's own downloader, never used here

# Short pages that are a check or a wall, not content.
CHALLENGE = re.compile(
    r"just a moment\.\.\.|checking (if the site connection|your browser)|verify(ing)? (that )?you(’|'| a)?re? (a )?human"
    r"|are you a robot|unusual traffic from|enable javascript and cookies to continue|cf-challenge|captcha-delivery"
    r"|press (and|&) hold|access to this page has been denied",
    re.I,
)
PAYWALL = re.compile(
    r"subscribe (now )?to (read|continue|unlock)|this (article|content|story) is for (paid )?(subscribers|members)"
    r"|already a subscriber\?|to continue reading,? (subscribe|create|sign)",
    re.I,
)


def _tidy(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"[ \t\u00a0]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_CHARS]


def page(text: str, via: str, **meta) -> dict:
    text = _tidy(text or "")
    clean = {k: (str(v).strip() or None) if v else None for k, v in meta.items()}
    return {"markdown": text, "words": len(text.split()), "via": via,
            "title": None, "author": None, "published": None, "language": None, **clean}


def html(data: bytes, url: str, charset: str | None = None) -> dict:
    import trafilatura
    from lxml import html as lx
    from trafilatura.metadata import extract_metadata

    raw: bytes | str = data
    if charset:
        try:
            raw = data.decode(charset, "replace")
        except LookupError:
            pass
    tree = trafilatura.load_html(raw)
    if tree is None:
        return page("", "html")
    meta = extract_metadata(tree, default_url=url)
    lang = tree.get("lang")
    title = (meta.title if meta else None) or (tree.findtext(".//title") or "")
    plain = tree.text_content()[:200_000] if len(data) < 3_000_000 else ""
    body = trafilatura.extract(
        lx.tostring(tree, encoding="unicode"), url=url, output_format="markdown", include_comments=False,
        include_tables=True, include_links=False, include_formatting=True, deduplicate=True,
    ) or ""
    if len(body.split()) < 40:  # lists, indexes and reference pages: recall matters more than precision
        body = trafilatura.extract(
            lx.tostring(tree, encoding="unicode"), url=url, output_format="markdown", favor_recall=True,
            include_tables=True, include_comments=True, include_formatting=True,
        ) or body
    out = page(body, "html", title=title, author=meta.author if meta else None,
               published=meta.date if meta else None, language=(lang or "")[:2].lower())
    if out["words"] < 150:
        if CHALLENGE.search(plain) or CHALLENGE.search(title or ""):
            out["wall"] = "bot check"
        elif out["words"] < 120 and PAYWALL.search(plain):
            out["wall"] = "paywall"
    # An app shell: scripts, a mount point and next to no text. Worth one look with a browser.
    out["shell"] = out["words"] < 60 and bool(tree.xpath("//script[@src]")) and len(plain.split()) < 200
    return out


def pdf(data: bytes, url: str) -> dict:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    try:
        meta = doc.get_metadata_dict()
        parts, size = [], 0
        for i in range(min(len(doc), 300)):
            tp = doc[i].get_textpage()
            text = tp.get_text_range()
            parts.append(text)
            size += len(text)
            if size > MAX_CHARS:
                break
    finally:
        doc.close()
    text = "\n\n".join(parts).replace("\r\n", "\n")
    text = re.sub(r"(\w)(?:\ufffe|[\u00ad-]\n)(\w)", r"\1\2", text)  # re-join words split at line ends
    text = re.sub(r"(?<![.:!?\n])\n(?=[a-z(])", " ", text)
    made = re.match(r"D:(\d{4})(\d\d)(\d\d)", meta.get("CreationDate") or "")
    out = page(text, "pdf", title=meta.get("Title"), author=meta.get("Author"),
               published="-".join(made.groups()) if made else None)
    if not out["title"]:
        out["title"] = next((ln.strip()[:160] for ln in text.splitlines() if len(ln.split()) >= 3), None)
    if len(parts) and out["words"] < 20 * len(parts):
        out["wall"] = "scanned PDF without text"
    return out


def docx(data: bytes, url: str) -> dict:
    import docx as d

    doc = d.Document(io.BytesIO(data))
    lines = []
    for p in doc.paragraphs:
        style = (p.style.name or "") if p.style else ""
        level = re.match(r"Heading (\d)", style)
        lines.append(("#" * int(level[1]) + " " if level else "") + p.text)
    for t in doc.tables:
        lines += ["| " + " | ".join(c.text.strip() for c in r.cells) + " |" for r in t.rows]
    cp = doc.core_properties
    return page("\n\n".join(lines), "docx", title=cp.title, author=cp.author,
                published=cp.created.date().isoformat() if cp.created else None)


def epub(data: bytes, url: str) -> dict:
    import zipfile

    from lxml import etree
    from lxml import html as lx

    safe = etree.XMLParser(resolve_entities=False, no_network=True)
    z = zipfile.ZipFile(io.BytesIO(data))
    if sum(i.file_size for i in z.infolist()) > 200_000_000:
        raise ValueError("unpacks to more than 200 MB")
    opf = etree.fromstring(z.read("META-INF/container.xml"), safe).find(".//{*}rootfile").get("full-path")
    root = etree.fromstring(z.read(opf), safe)
    base = opf.rsplit("/", 1)[0] + "/" if "/" in opf else ""
    files = {i.get("id"): i.get("href") for i in root.iterfind(".//{*}item")}
    parts = []
    for ref in root.iterfind(".//{*}itemref"):
        try:
            tree = lx.fromstring(z.read(base + files[ref.get("idref")]))
        except (KeyError, etree.ParserError):
            continue
        for el in tree.iter("h1", "h2", "h3", "p", "li", "pre"):
            text = " ".join(el.text_content().split())
            parts.append({"h1": "# ", "h2": "## ", "h3": "### ", "li": "- "}.get(el.tag, "") + text)
    get = lambda tag: root.findtext(f".//{{http://purl.org/dc/elements/1.1/}}{tag}")  # noqa: E731
    return page("\n\n".join(parts), "epub", title=get("title"), author=get("creator"), published=get("date"),
                language=(get("language") or "")[:2])


def plain(data: bytes, url: str) -> dict:
    text = data.decode("utf-8", "replace")
    title = next((ln.lstrip("# ").strip()[:160] for ln in text.splitlines() if ln.strip()), None)
    return page(text, "text", title=title)


def strip_tags(s: str) -> str:
    """Small HTML fragments from APIs (comments, abstracts), keeping code and paragraphs."""
    s = re.sub(r"<pre><code[^>]*>(.*?)</code></pre>", lambda m: f"\n```\n{m[1].strip()}\n```\n", s, flags=re.S)
    s = re.sub(r"</?(code)>", "`", s)
    s = re.sub(r"<(p|br|li|div|h\d|tr)\b[^>]*>", "\n", s)
    return _tidy(unescape(re.sub(r"<[^>]+>", "", s)))


KINDS = {
    "application/pdf": pdf, "application/x-pdf": pdf, "application/epub+zip": epub,
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": docx,
    "text/plain": plain, "text/markdown": plain, "text/x-markdown": plain, "text/x-rst": plain,
    "application/json": plain, "application/xml": plain, "text/xml": plain, "text/csv": plain,
    "text/html": html, "application/xhtml+xml": html,
}
ENDINGS = {".pdf": pdf, ".epub": epub, ".docx": docx, ".md": plain, ".txt": plain, ".rst": plain}


def kind(content_type: str, url: str, head: bytes):
    """The extractor for a response, or None for things that aren't text."""
    ct = content_type.split(";")[0].strip().lower()
    if head.startswith(b"%PDF-"):
        return pdf
    if fn := KINDS.get(ct):
        return fn
    if ct in ("", "application/octet-stream", "binary/octet-stream"):
        path = url.split("?")[0].lower()
        for end, fn in ENDINGS.items():
            if path.endswith(end):
                return fn
        if re.match(rb"\s*<(!doctype html|html)", head, re.I):
            return html
    return plain if ct.startswith("text/") else None


def run(name: str, data: bytes, url: str, charset: str | None) -> dict:
    """Entry point for the worker process."""
    fn = {"html": html, "pdf": pdf, "docx": docx, "epub": epub, "plain": plain}[name]
    return fn(data, url, charset) if fn is html else fn(data, url)
