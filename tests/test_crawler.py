import io

import httpx
import pytest

import extract
import guard
import proxy


def test_reads_an_article(world):
    p = world.read("/raft")
    assert p["status"] == "ok" and p["title"] == "Raft consensus explained" and p["author"] == "Ada Example" and p["language"] == "en"
    assert "## Leader election" in p["markdown"] and "startElection" in p["markdown"]
    assert "Cookie policy" not in p["markdown"] and "About" not in p["markdown"]


@pytest.mark.parametrize("path,status", [
    ("/blocked", "blocked"), ("/gone", "gone"), ("/challenge", "blocked"), ("/picture", "error"), ("/loop", "error"), ("/big", "error"),
    ("/shell", "thin"), ("/private/x", "refused"), ("/notes.txt", "ok")])
def test_what_happened_is_said(world, path, status):
    p = world.read(path)
    assert p["status"] == status, p
    assert status in ("ok", "thin") or (p["reason"] and not p["markdown"])


def test_time_limit(world):
    p = world.read("/slow", timeout=1)
    assert p["status"] == "timeout" and p["ms"] < 2500


def test_a_refusal_is_final(world):
    world.read("/blocked")
    assert world.state()["hits"]["/blocked"] == 1


def test_no_proxy_configured(world):
    p = world.read("/raft", country="de")
    assert p["status"] == "error" and p["reason"] == "no proxy is configured"


def test_links_follow_the_sitemap_and_robots(world):
    import httpx
    urls = httpx.post(f"{world.crawler}/links", json={"url": f"{world.url}/docs/1", "limit": 50}).json()["urls"]
    assert len(urls) == 7 and all("/docs/" in u for u in urls)
    assert len(httpx.post(f"{world.crawler}/links", json={"url": f"{world.url}/docs/1", "limit": 3}).json()["urls"]) == 3


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost/", "http://gateway:8005/", "http://169.254.169.254/latest", "http://[::1]/", "http://10.0.0.5/",
    "http://[::ffff:10.0.0.1]/", "file:///etc/passwd", "ftp://example.com/", "http://user:pw@example.com/", "http://example.com:22/",
    "http://2130706433/", "http://0x7f.1/", "http://router.local/", "http://100.64.1.1/"])
def test_private_addresses_are_refused(monkeypatch, url):
    import asyncio
    monkeypatch.setattr(guard, "ALLOW_PRIVATE", False)

    async def go():
        guard.check_url(url)
        from urllib.parse import urlsplit
        await guard.resolve(urlsplit(url).hostname, 80)
    with pytest.raises((guard.Refused, Exception)) as e:
        asyncio.run(go())
    assert isinstance(e.value, guard.Refused), e.value


def test_name_that_points_inside(monkeypatch):
    import asyncio
    monkeypatch.setattr(guard, "ALLOW_PRIVATE", False)

    async def go():
        async def fake(*a, **k):
            return [(0, 0, 0, "", ("93.184.216.34", 80)), (0, 0, 0, "", ("10.0.0.1", 80))]
        asyncio.get_running_loop().getaddrinfo = fake
        await guard.resolve("example.com", 80)
    with pytest.raises(guard.Refused):
        asyncio.run(go())


def test_proxy_pool(monkeypatch, tmp_path):
    monkeypatch.setattr(proxy, "USAGE", tmp_path / "u.json")
    monkeypatch.setenv("PROXY_1", "http://u:p@a.example:8000")
    monkeypatch.setenv("PROXY_2", "http://u2:p2@b.example:9000")
    monkeypatch.setenv("PROXY_2_COUNTRY", "-cc-{CC}")
    monkeypatch.setenv("PROXY_LIMIT_MB", "1")
    pool = proxy.Pool()
    assert [p.address("de") for p in pool.pick()] == ["http://u:p_country-de@a.example:8000", "http://u2:p2-cc-DE@b.example:9000"]
    pool.failed(pool.providers[0], "407")
    assert [p.name for p in pool.pick()] == ["proxy 2"]
    pool.spent(pool.providers[1], 1_000_000)
    with pytest.raises(LookupError, match="limit of 1 MB"):
        proxy.Pool().pick()  # remembered across a restart
    assert "p2" not in str(pool.state())


def test_pdf_docx_epub():
    import docx
    d = docx.Document()
    d.add_heading("Title here", 1)
    d.add_paragraph("A paragraph of text.")
    d.add_table(1, 2).rows[0].cells[0].text = "cell"
    b = io.BytesIO()
    d.save(b)
    out = extract.docx(b.getvalue(), "")
    assert "# Title here" in out["markdown"] and "| cell |" in out["markdown"]

    text = b"BT /F1 12 Tf 72 700 Td (Election timeouts are ran-) Tj 0 -14 Td (dom in Raft and short.) Tj ET"
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length %d>>stream\n%s\nendstream" % (len(text), text), b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    pdf = b"%PDF-1.4\n"
    for i, o in enumerate(objs, 1):
        pdf += b"%d 0 obj%s endobj\n" % (i, o)
    pdf += b"trailer<</Root 1 0 R/Size 6>>"
    assert "random in Raft" in extract.pdf(pdf, "")["markdown"]
    assert extract.kind("application/octet-stream", "http://x/y", pdf) is extract.pdf

    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("META-INF/container.xml", '<container xmlns="urn:x"><rootfiles><rootfile full-path="o/c.opf"/></rootfiles></container>')
        z.writestr("o/c.opf", '<package xmlns="p" xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>Book</dc:title></metadata>'
                              '<manifest><item id="a" href="a.xhtml"/></manifest><spine><itemref idref="a"/></spine></package>')
        z.writestr("o/a.xhtml", "<html><body><h1>One</h1><p>First words.</p></body></html>")
    out = extract.epub(b.getvalue(), "")
    assert out["title"] == "Book" and "# One\n\nFirst words." in out["markdown"]


def test_package_pages_come_from_the_registry():
    import asyncio

    import shortcuts

    def answer(req: httpx.Request) -> httpx.Response:
        if req.url.host == "crates.io":
            if req.url.path.endswith("/readme"):
                return httpx.Response(200, html="<h1>tidy</h1><p>This crate edits settings files and keeps every comment where it was.</p>")
            return httpx.Response(200, json={"crate": {"name": "tidy", "description": "Edits settings.", "downloads": 1234567, "repository": None},
                                             "versions": [{"num": "1.2.0", "license": "MIT", "rust_version": "1.85", "created_at": "2026-12-01T00:00:00Z"}]})
        assert req.url.raw_path == b"/@scope%2ftidy"
        return httpx.Response(200, json={"name": "@scope/tidy", "dist-tags": {"latest": "2.0.0"}, "time": {"2.0.0": "2026-11-05T00:00:00Z"},
                                         "versions": {"2.0.0": {"description": "Tidies.", "license": "MIT", "engines": {"node": ">=22"}}},
                                         "readme": "[![ci](a.svg)](b)\n<p\n align=center>Tidy your files</p>"})

    async def read(url: str) -> dict:
        fn, m = shortcuts.match(url)
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
            return await fn(http, m)

    p = asyncio.run(read("https://crates.io/crates/tidy"))
    assert p["title"] == "tidy 1.2.0" and "Downloads: 1,234,567. License: MIT. It needs Rust 1.85." in p["markdown"] and "keeps every comment" in p["markdown"]
    p = asyncio.run(read("https://www.npmjs.com/package/@scope/tidy"))
    assert p["published"] == "2026-11-05" and "It needs Node >=22. Dependencies: none." in p["markdown"]
    assert p["markdown"].endswith("Tidy your files") and "ci" not in p["markdown"].split()


def test_the_browser_gate_checks_every_request(world, monkeypatch):
    """Two addresses over one proxy, like a page and its script: the second must be routed, not sent after the first."""
    import asyncio

    import browser

    monkeypatch.setattr(guard, "ALLOW_PRIVATE", True)

    async def go():
        server = await asyncio.start_server(browser._gate, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with httpx.AsyncClient(proxy=f"http://127.0.0.1:{port}", trust_env=False) as http:
            first = await http.get(f"{world.url}/shell")
            return first, await http.get(f"{world.url}/app.js")

    first, second = asyncio.run(go())
    assert "id=root" in first.text and second.status_code == 200 and "harbour" in second.text
    assert first.headers["connection"] == "close"


def test_a_page_after_its_script_ran():
    text = "The harbour light turns once every twelve seconds and can be seen for twenty miles. " * 12
    out = extract.html(f"<html><head><script src=/app.js></script></head><body><div id=root><article><h1>Drawn by a script</h1><p>{text}"
                       "</p></article></div></body></html>".encode(), "http://x.test/shell", "utf-8")
    assert out["words"] > 100 and "twelve seconds" in out["markdown"]
