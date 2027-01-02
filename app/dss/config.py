"""Every setting, read once from the environment."""

import os
from pathlib import Path


def _list(name: str, default: str) -> list[str]:
    return [x.strip() for x in os.getenv(name, default).split(",") if x.strip()]


DATA = Path(os.getenv("DSS_DATA", "/data"))
MODELS = Path(os.getenv("DSS_MODELS", "/models"))
CRAWLER = os.getenv("CRAWLER_URL", "http://crawler:8000")
GATEWAY = os.getenv("GATEWAY_URL", "http://gateway:8005")
SEARXNG = os.getenv("SEARXNG_URL", "http://searxng:8080")

# Names this API answers to. Anything else is a web page trying to reach localhost.
HOSTS = _list("DSS_HOSTS", "localhost,127.0.0.1,app,dss-app,dss-web-api,testserver")
TOKEN = os.getenv("DSS_TOKEN", "")  # when set, every request needs "Authorization: Bearer <token>"

SOURCES_OFF = set(_list("SOURCES_OFF", ""))
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
CONTACT = os.getenv("DSS_CONTACT", "")  # mail address some academic APIs ask for; never sent unless set
FRESH_H = float(os.getenv("DSS_FRESH_HOURS", "24"))  # a saved page younger than this isn't fetched again
THREADS = int(os.getenv("DSS_THREADS", str(max(2, (os.cpu_count() or 4) // 2))))
AGENT = "DeepSearchStack/2.0 (+https://github.com/Trafexofive/DeepSearchStack)"
