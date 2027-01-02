"""Bring the saved pages of a version 1 warehouse.db into the library.

    make import FROM=infra_warehouse_data      (a volume, or a folder with warehouse.db in it)
"""

from __future__ import annotations

import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .store import Store


def bring(old: Path, store: Store) -> tuple[int, int]:
    """Returns (pages brought, rows left out). The old file is copied first and never written to."""
    with tempfile.TemporaryDirectory() as tmp:
        for suffix in ("", "-wal"):  # the newest pages may still be in the write-ahead log
            if Path(f"{old}{suffix}").exists():
                shutil.copy(f"{old}{suffix}", f"{tmp}/old.db{suffix}")
        db = sqlite3.connect(f"{tmp}/old.db")
        db.row_factory = sqlite3.Row
        have = {r[1] for r in db.execute("PRAGMA table_info(content)")}
        newest = "WHERE is_current=1" if "is_current" in have else ""
        brought = left = 0
        for r in db.execute(f"SELECT * FROM content {newest} ORDER BY ingested_at"):
            text = (r["markdown"] or "").strip()
            if urlsplit(r["url"] or "").scheme not in ("http", "https") or len(text.split()) < 30:
                left += 1
                continue
            store.save({"url": r["url"], "markdown": text, "title": r["title"], "author": r["author"], "published": r["published"],
                        "language": r["language"], "via": "v1", "fetched_at": r["ingested_at"]})
            brought += 1
        db.close()
    return brought, left


if __name__ == "__main__":
    brought, left = bring(Path(sys.argv[1]), Store())
    print(f"{brought} pages are in the library now, {left} were left out (no web address, or under 30 words)")
