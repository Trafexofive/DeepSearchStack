"""The library: every page that was read, every answer that was given.

One SQLite file. Full-text search is FTS5, search by meaning is a dot product
over vectors kept in memory, which takes about 10 ms at 100,000 passages and
needs no second database.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time
import zlib
from contextlib import contextmanager
from urllib.parse import urlsplit

import numpy as np

from . import config, models
from .rank import same
from .text import STOP, passages, words

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, url TEXT NOT NULL, site TEXT NOT NULL, title TEXT NOT NULL,
    author TEXT, published TEXT, language TEXT, via TEXT, words INTEGER NOT NULL, markdown TEXT NOT NULL,
    sha TEXT NOT NULL, first_at REAL NOT NULL, fetched_at REAL NOT NULL, opened INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pages_fetched ON pages(fetched_at);
CREATE TABLE IF NOT EXISTS revisions (
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE, sha TEXT NOT NULL, fetched_at REAL NOT NULL, body BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS revisions_page ON revisions(page_id);
CREATE TABLE IF NOT EXISTS passages (
    id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE, nth INTEGER NOT NULL,
    heading TEXT NOT NULL, text TEXT NOT NULL, vector BLOB
);
CREATE INDEX IF NOT EXISTS passages_page ON passages(page_id);
CREATE INDEX IF NOT EXISTS passages_todo ON passages(id) WHERE vector IS NULL;
CREATE VIRTUAL TABLE IF NOT EXISTS passages_fts USING fts5(
    title, heading, text, content='', contentless_delete=1, tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY, parent INTEGER, query TEXT NOT NULL, status TEXT NOT NULL, model TEXT, answer TEXT NOT NULL,
    data TEXT NOT NULL, at REAL NOT NULL, ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, label TEXT NOT NULL, state TEXT NOT NULL, urls TEXT NOT NULL, done TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL, updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Store:
    """Blocking by design; the API calls it in a thread."""

    def __init__(self, path: str | None = None):
        if path is None:
            config.DATA.mkdir(parents=True, exist_ok=True)
            path = str(config.DATA / "library.db")
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        for p in ("journal_mode=WAL", "synchronous=NORMAL", "foreign_keys=ON", "busy_timeout=5000"):
            self.db.execute(f"PRAGMA {p}")
        self.db.executescript(SCHEMA)
        self._vectors_match_model()
        self._load()

    @contextmanager
    def write(self):
        with self.lock, self.db:
            yield self.db

    def rows(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    def row(self, sql: str, *args) -> dict | None:
        return next(iter(self.rows(sql, *args)), None)

    # ── vectors ───────────────────────────────────────────────────────────

    def _vectors_match_model(self) -> None:
        """Vectors of two models can't be compared. After a change, make them again."""
        now = models.state()["embed"]
        was = self.row("SELECT value FROM meta WHERE key='embed'")
        if not was or was["value"] != now:
            with self.write() as db:
                db.execute("UPDATE passages SET vector=NULL")
                db.execute("INSERT OR REPLACE INTO meta VALUES('embed', ?)", (now,))

    def _load(self) -> None:
        found = self.rows("SELECT id, vector FROM passages WHERE vector IS NOT NULL ORDER BY id")
        self.ids = np.array([r["id"] for r in found], np.int64)
        self.vec = (np.frombuffer(b"".join(r["vector"] for r in found), np.float16).reshape(-1, models.DIM).astype(np.float32)
                    if found else np.zeros((0, models.DIM), np.float32))

    def embed_pending(self, batch: int = 32) -> int:
        """Give vectors to passages that have none yet. Returns how many it did."""
        todo = self.rows("SELECT p.id, p.heading, p.text, g.title FROM passages p JOIN pages g ON g.id=p.page_id "
                         "WHERE p.vector IS NULL LIMIT ?", batch)
        if not todo:
            return 0
        v = models.embed([f"{r['title']}. {r['heading']}. {r['text']}"[:1800] for r in todo])
        with self.write() as db:
            db.executemany("UPDATE passages SET vector=? WHERE id=?",
                           [(x.astype(np.float16).tobytes(), r["id"]) for x, r in zip(v, todo, strict=True)])
            self.ids = np.concatenate([self.ids, np.array([r["id"] for r in todo], np.int64)])
            self.vec = np.concatenate([self.vec, v])
        return len(todo)

    # ── pages ─────────────────────────────────────────────────────────────

    def save(self, page: dict) -> int:
        """Add a page, or a new revision of it. Returns its id."""
        url, text, now = page["url"], page["markdown"], page.get("fetched_at") or time.time()
        key, sha = same(url), hashlib.sha256(text.encode()).hexdigest()
        title = (page.get("title") or urlsplit(url).path.strip("/").rsplit("/", 1)[-1] or urlsplit(url).netloc)[:300]
        with self.write() as db:
            old = db.execute("SELECT id, sha, fetched_at, markdown FROM pages WHERE key=?", (key,)).fetchone()
            if old and old["sha"] == sha:
                db.execute("UPDATE pages SET fetched_at=max(fetched_at, ?) WHERE id=?", (now, old["id"]))
                return old["id"]
            values = (url, urlsplit(url).netloc.removeprefix("www."), title, page.get("author"), page.get("published"),
                      page.get("language"), page.get("via"), len(text.split()), text, sha, now)
            if old:
                pid = old["id"]
                db.execute("INSERT INTO revisions VALUES(?,?,?,?)",
                           (pid, old["sha"], old["fetched_at"], zlib.compress(old["markdown"].encode())))
                db.execute("DELETE FROM revisions WHERE page_id=? AND fetched_at NOT IN "
                           "(SELECT fetched_at FROM revisions WHERE page_id=? ORDER BY fetched_at DESC LIMIT 5)", (pid, pid))
                self._forget_passages(db, pid)
                db.execute("UPDATE pages SET url=?, site=?, title=?, author=?, published=?, language=?, via=?, words=?, "
                           "markdown=?, sha=?, fetched_at=? WHERE id=?", (*values, pid))
            else:
                pid = db.execute("INSERT INTO pages(url, site, title, author, published, language, via, words, markdown, sha, "
                                 "fetched_at, key, first_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (*values, key, now)).lastrowid
            for nth, p in enumerate(passages(text)):
                rid = db.execute("INSERT INTO passages(page_id, nth, heading, text) VALUES(?,?,?,?)",
                                 (pid, nth, p.heading, p.text)).lastrowid
                db.execute("INSERT INTO passages_fts(rowid, title, heading, text) VALUES(?,?,?,?)", (rid, title, p.heading, p.text))
        return pid

    def _forget_passages(self, db, pid: int) -> None:
        gone = [r[0] for r in db.execute("SELECT id FROM passages WHERE page_id=?", (pid,))]
        db.executemany("DELETE FROM passages_fts WHERE rowid=?", [(i,) for i in gone])
        db.execute("DELETE FROM passages WHERE page_id=?", (pid,))
        keep = ~np.isin(self.ids, gone)
        self.ids, self.vec = self.ids[keep], self.vec[keep]

    def page(self, pid: int) -> dict | None:
        p = self.row("SELECT * FROM pages WHERE id=?", pid)
        if p:
            p["revisions"] = self.rows("SELECT sha, fetched_at FROM revisions WHERE page_id=? ORDER BY fetched_at DESC", pid)
        return p

    def by_url(self, url: str) -> dict | None:
        return self.row("SELECT * FROM pages WHERE key=?", same(url))

    def delete(self, pid: int) -> bool:
        with self.write() as db:
            self._forget_passages(db, pid)
            return db.execute("DELETE FROM pages WHERE id=?", (pid,)).rowcount > 0

    def list(self, limit: int = 50, offset: int = 0, site: str = "") -> list[dict]:
        return self.rows("SELECT id, url, site, title, author, published, language, via, words, first_at, fetched_at, "
                         "substr(markdown, 1, 400) AS lead FROM pages WHERE ?='' OR site=? ORDER BY fetched_at DESC LIMIT ? OFFSET ?",
                         site, site, limit, offset)

    # ── search ────────────────────────────────────────────────────────────

    def search(self, query: str, limit: int = 20, pool: int = 40) -> list[dict]:
        """Best passages for a question: full text and meaning, fused, then read and scored."""
        w = [x for x in words(query) if x not in STOP] or words(query)
        fused: dict[int, float] = {}
        if w:
            match = " OR ".join('"' + x.replace('"', "") + '"' for x in dict.fromkeys(w))
            for rank, r in enumerate(self.rows("SELECT rowid AS id FROM passages_fts WHERE passages_fts MATCH ? "
                                               "ORDER BY bm25(passages_fts, 3, 2, 1) LIMIT ?", match, pool)):
                fused[r["id"]] = 1 / (61 + rank)
        ids, vec = self.ids, self.vec
        if len(ids) and w:
            sim = vec @ models.embed([query], query=True)[0]
            for rank, i in enumerate(np.argsort(-sim)[:pool]):
                if sim[i] > 0.05:
                    fused[int(ids[i])] = fused.get(int(ids[i]), 0) + 1 / (61 + rank)
        best = sorted(fused, key=lambda i: -fused[i])[:pool]
        if not best:
            return []
        marks = ",".join("?" * len(best))
        found = self.rows(f"SELECT p.id, p.page_id, p.heading, p.text, g.url, g.site, g.title, g.published, g.fetched_at, g.words, "
                          f"g.via FROM passages p JOIN pages g ON g.id=p.page_id WHERE p.id IN ({marks})", *best)
        for r, s in zip(found, models.rerank(query, [f"{r['title']}. {r['heading']}. {r['text']}" for r in found]), strict=True):
            r["score"] = round(s, 4)
        return sorted(found, key=lambda r: -r["score"])[:limit]

    # ── answers, jobs ─────────────────────────────────────────────────────

    def save_answer(self, query: str, status: str, model: str, answer: str, data: dict, ms: int, parent: int | None) -> int:
        with self.write() as db:
            return db.execute("INSERT INTO answers(parent, query, status, model, answer, data, at, ms) VALUES(?,?,?,?,?,?,?,?)",
                              (parent, query, status, model, answer, json.dumps(data, ensure_ascii=False), time.time(), ms)).lastrowid

    def answers(self, limit: int = 50, q: str = "") -> list[dict]:
        like = "%" + re.sub(r"([%_\\])", r"\\\1", q) + "%"
        return self.rows("SELECT id, parent, query, status, model, at, ms, substr(answer, 1, 200) AS lead FROM answers "
                         "WHERE query LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?", like, limit)

    def answer(self, aid: int) -> dict | None:
        a = self.row("SELECT * FROM answers WHERE id=?", aid)
        if a:
            a |= json.loads(a.pop("data"))
        return a

    def counts(self) -> dict:
        return self.row("SELECT (SELECT count(*) FROM pages) AS pages, (SELECT count(*) FROM passages) AS passages, "
                        "(SELECT count(*) FROM passages WHERE vector IS NULL) AS unindexed, "
                        "(SELECT count(*) FROM answers) AS answers, (SELECT coalesce(sum(words),0) FROM pages) AS words, "
                        "(SELECT count(DISTINCT site) FROM pages) AS sites") or {}
