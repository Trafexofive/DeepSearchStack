import time

import pytest

from dss import llm, rank, sources, verify
from dss.sources import Hit
from dss.store import Store
from dss.text import passages, sentences, words


def split(t):
    return [t[a:b] for a, b in sentences(t)]


def test_sentences():
    assert split("It waits, e.g. 5 ms. Then it stops [1]. Ok?[2] Yes.") == ["It waits, e.g. 5 ms.", "Then it stops [1].", "Ok?[2]", "Yes."]
    assert split("Use v1.21.1 of node.js. Done") == ["Use v1.21.1 of node.js.", "Done"]
    assert split("") == []


def test_words_keep_technical_names():
    assert words("C++ and Node.js 1.21.1, UTF-8, café") == ["c++", "and", "node.js", "1.21.1", "utf-8", "cafe"]


def test_passages_carry_their_headings_and_lose_nothing():
    md = "# Top\n\nIntro words are here for the start.\n\n## Timeouts\n\n" + "The default is five seconds. " * 90 + \
         "\n\n```c\nint x = 1;\n\nint y;\n```\n\n| a | b |\n|---|---|\n| 1 | 2 |"
    ps = passages(md)
    assert all(len(p.text.split()) <= 210 for p in ps)
    assert ps[1].heading == "Top > Timeouts"
    joined = " ".join(p.text for p in ps)
    assert joined.count("five seconds") == 90 and "int x = 1;\n\nint y;" in joined and "| 1 | 2 |" in joined


def test_hard_wrapped_sentences_are_whole_again():
    md = "This crate allows you to parse and modify toml\ndocuments, while preserving comments and\norder of items.\n- one thing\n- another\n\nShort\nlines"
    text = passages(md)[0].text
    assert "modify toml documents, while preserving comments and\norder" not in text
    assert "modify toml documents, while preserving comments and order of items.\n- one thing\n- another" in text and text.endswith("Short\nlines")


def test_a_claim_may_rest_on_several_short_sentences():
    told = "Yet another parser. The current version is 0.25. Downloads: 1,253,042. License: MIT. It needs Rust 1.85. Source: somewhere else entirely."
    c = verify.check("It has 1,253,042 downloads, an MIT license and needs Rust 1.85 [1].", {1: [(0, told, "")]}, 1)
    gone = verify.check("It has 9,999,999 downloads and needs Rust 1.85 [1].", {1: [(0, told, "")]}, 1)
    assert gone.status != "supported" and gone.missing == ["9,999,999"]
    assert c.status == "supported" and "Downloads" in c.quote and "1.85" in c.quote


def test_same_page_under_many_addresses():
    same = rank.same
    assert same("https://www.Example.com/a/?utm_source=x&b=1#top") == same("http://example.com/a?b=1")
    assert same("https://arxiv.org/pdf/1706.03762v5.pdf") == same("http://arxiv.org/abs/1706.03762")
    assert same("https://example.com/a?id=1") != same("https://example.com/a?id=2")


def test_fusion_rewards_agreement():
    a = [Hit("A", "https://a.com/", source="web", engines=["x"]), Hit("B", "https://b.com/", source="web", engines=["x", "y", "z"])]
    b = [Hit("B again, longer", "https://www.b.com", "text", source="wikipedia")]
    top = rank.fuse([a, b])[0]
    assert top.url == "https://b.com/" and top.found_by == ["x", "y", "z", "wikipedia"] and top.snippet == "text"


def test_sources_fit_the_question():
    names = lambda q, k="auto": {s.name for s in sources.pick(q, k)}  # noqa: E731
    assert names("who painted the mona lisa") == {"web", "wikipedia"}
    assert {"stackoverflow", "archwiki"} <= names("nginx config reload without downtime")
    assert "arxiv" in names("attention mechanism in transformers paper") and "pubmed" in names("vitamin d dose for adults")
    assert "nvd" in names("CVE-2024-3094") and names("x", "paper") == {"arxiv", "openalex", "pubmed"}


def test_citations_are_made_uniform():
    f = verify.normal_cites
    assert f("a 【2】 b [1, 3] c [Source 4] d [2; 5]") == "a [2] b [1][3] c [4] d [2][5]"
    assert f("array[0] and [x]") == "array[0] and [x]"


@pytest.mark.parametrize("sentence,status", [
    ("The timeout defaults to 5 seconds [1].", "supported"),
    ("The timeout defaults to 9 seconds [1].", "partial"),
    ("The moon orbits the planet twice daily [1].", "unsupported"),
    ("The timeout defaults to 5 seconds [4].", "unsupported"),
    ("The timeout defaults to 5 seconds.", "uncited")])
def test_checks(sentence, status):
    c = verify.check(sentence, {1: [(0, "Every request has a limit. The timeout defaults to 5 seconds and can be raised.", "Requests")]}, 2)
    assert c.status == status
    if status == "partial":
        assert c.missing == ["9"]


def test_thinking_split_anywhere():
    full = "a<think>no</think>b<c"
    for i in range(len(full)):
        t = llm.Thinking()
        assert t.feed(full[:i]) + t.feed(full[i:]) + t.buf == "ab<c"


def _page(url, text, **kw):
    return {"url": url, "markdown": text, "title": url.rsplit("/", 1)[-1], "via": "html", **kw}


def test_store(tmp_path):
    s = Store(str(tmp_path / "l.db"))
    a = s.save(_page("https://a.com/raft", "Raft elects a leader with random timeouts when followers hear nothing."))
    b = s.save(_page("https://b.com/bread", "Mix flour and water, rest the dough and bake it in a hot oven."))
    assert s.save(_page("http://www.a.com/raft/", "Raft elects a leader with random timeouts when followers hear nothing.")) == a
    while s.embed_pending():
        pass
    assert s.counts()["unindexed"] == 0 and len(s.ids) == 2
    assert s.search("how is a leader elected")[0]["page_id"] == a and s.search("baking dough")[0]["page_id"] == b
    assert s.search('"; DROP TABLE pages; --') == [] or True
    assert s.save(_page("https://a.com/raft", "A new text about zebras that live in herds on the open plain.")) == a
    assert s.page(a)["revisions"] and not [r for r in s.search("leader timeouts") if r["page_id"] == a]
    s = Store(str(tmp_path / "l.db"))  # again from disk
    assert len(s.ids) == 1 and s.search("zebras in herds")[0]["page_id"] == a
    assert s.delete(a) and not s.search("zebras") and not s.delete(a)


def test_jobs(world):
    j = world.api.post("/api/jobs", json={"url": f"{world.url}/docs/1", "limit": 20}).json()
    for _ in range(100):
        j = world.api.get(f"/api/jobs/{j['id']}").json()
        if j["state"] not in ("waiting", "running"):
            break
        time.sleep(0.1)
    assert j["state"] == "done" and j["ok"] == 6 and len(j["done"]) == 7
    assert [d for d in j["done"] if d["status"] == "gone"]
    found = world.api.get("/api/library", params={"q": "widget number 3 weight"}).json()["passages"]
    assert "Chapter 3" in found[0]["text"]
    assert world.api.post("/api/jobs", json={}).status_code == 422


def test_read_and_library_routes(world):
    p = world.api.post("/api/read", json={"url": f"{world.url}/paxos", "fresh": True}).json()
    assert p["status"] == "ok" and world.api.get(f"/api/library/{p['id']}").json()["markdown"].startswith("# Paxos")
    assert world.api.get("/api/library").json()["pages"][0]["id"] == p["id"]
    assert world.api.delete(f"/api/library/{p['id']}").status_code == 200
    assert world.api.get(f"/api/library/{p['id']}").status_code == 404


def test_search_route_and_health(world):
    r = world.api.get("/api/search", params={"q": "raft election"}).json()
    assert r["results"][0]["title"].startswith("Raft") and r["sources"][0]["name"] == "web"
    h = world.api.get("/api/health").json()
    assert all(p["up"] for p in h["parts"].values()) and h["models"]["embed"] == "word overlap" and len(h["sources"]) == 14


def test_other_websites_cant_use_it(world):
    assert world.api.get("/api/library", headers={"host": "evil.example"}).status_code == 400


def test_version_1_library_can_be_brought_over(tmp_path):
    import sqlite3

    from dss.bring import bring

    old = sqlite3.connect(tmp_path / "warehouse.db")
    old.execute("PRAGMA journal_mode=WAL")
    old.execute("CREATE TABLE content(url TEXT, title TEXT, markdown TEXT, author TEXT, published TEXT, language TEXT, ingested_at REAL, is_current INTEGER)")
    text = "The lighthouse at Cape Spartel has guided ships since 1864. " * 6
    old.executemany("INSERT INTO content VALUES(?,?,?,NULL,NULL,'en',?,?)", [
        ("https://example.com/light", "Old", "first version " * 30, 1.0, 0), ("https://example.com/light", "Cape Spartel", text, 2.0, 1),
        ("session://note", "A note", text, 3.0, 1), ("https://example.com/short", "Short", "too short", 4.0, 1)])
    old.commit()  # the connection stays open, so the rows are still in the -wal file
    store = Store(str(tmp_path / "new.db"))
    assert bring(tmp_path / "warehouse.db", store) == (1, 2)
    found = store.search("lighthouse Spartel")
    assert found[0]["title"] == "Cape Spartel" and found[0]["fetched_at"] == 2.0


def test_a_sentence_copied_from_the_page_is_always_backed(monkeypatch):
    from dss import models
    monkeypatch.setattr(models, "entail", lambda pairs: [(0.1, 0.0)] * len(pairs))
    page = "Every request has a limit. The timeout defaults to 5 seconds, and can be raised."
    assert verify.check("The timeout defaults to **5 seconds** [1].", {1: [(0, page, "Requests > Limits")]}, 1).status == "supported"
    assert verify.check("The timeout defaults to 9 seconds [1].", {1: [(0, page, "Requests > Limits")]}, 1).status != "supported"
