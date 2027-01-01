"""Optional paid proxies, for reading pages as seen from another country.

Off unless a request asks for it. Two providers can be set, the second is used
when the first itself fails (login refused, out of data, not reachable). A
site's refusal is never a reason to try again from another address.

    PROXY_1=http://user:pass@host:port
    PROXY_1_COUNTRY=_country-{cc}     added to the password, as MarsProxies does
    PROXY_2=...
    PROXY_LIMIT_MB=200                per calendar month, both together
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

USAGE = Path(os.getenv("CRAWLER_DATA", "/data")) / "proxy-usage.json"


@dataclass
class Provider:
    name: str
    url: str
    country: str
    down_until: float = 0.0
    last_error: str = ""

    def address(self, cc: str) -> str:
        if not cc:
            return self.url
        u = urlsplit(self.url)
        tail = self.country.format(cc=cc.lower(), CC=cc.upper())
        auth = f"{u.username or ''}:{(u.password or '') + tail}"
        return urlunsplit((u.scheme, f"{auth}@{u.hostname}:{u.port}", "", "", ""))


class Pool:
    def __init__(self) -> None:
        self.providers = [
            Provider(os.getenv(f"PROXY_{i}_NAME", f"proxy {i}"), url, os.getenv(f"PROXY_{i}_COUNTRY", "_country-{cc}"))
            for i in (1, 2)
            if (url := os.getenv(f"PROXY_{i}", "").strip())
        ]
        self.limit = int(float(os.getenv("PROXY_LIMIT_MB", "200")) * 1e6)
        self.used: dict[str, dict[str, int]] = {}
        try:
            self.used = json.loads(USAGE.read_text())
        except (OSError, ValueError):
            pass

    @property
    def month(self) -> dict[str, int]:
        return self.used.setdefault(time.strftime("%Y-%m"), {})

    def pick(self) -> list[Provider]:
        """Providers to try, in order. Raises LookupError with the reason when there are none."""
        if not self.providers:
            raise LookupError("no proxy is configured")
        if sum(self.month.values()) >= self.limit:
            raise LookupError(f"this month's proxy limit of {self.limit // 10**6} MB is used up")
        now = time.monotonic()
        up = [p for p in self.providers if p.down_until <= now]
        if not up:
            raise LookupError("; ".join(f"{p.name}: {p.last_error}" for p in self.providers))
        return up

    def spent(self, p: Provider, n: int) -> None:
        self.month[p.name] = self.month.get(p.name, 0) + n
        try:
            USAGE.parent.mkdir(parents=True, exist_ok=True)
            USAGE.write_text(json.dumps(self.used))
        except OSError:
            pass

    def failed(self, p: Provider, why: str) -> None:
        p.last_error, p.down_until = why, time.monotonic() + 300

    def state(self) -> dict:
        now = time.monotonic()
        return {
            "limit_mb": self.limit // 10**6,
            "providers": [
                {"name": p.name, "used_mb": round(self.month.get(p.name, 0) / 1e6, 2), "up": p.down_until <= now,
                 "last_error": p.last_error}
                for p in self.providers
            ],
        }
