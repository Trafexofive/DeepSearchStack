# Design

Why the parts are the way they are, and what version 1 had instead.

## An answer, step by step

1. **Plan.** A follow-up is rewritten so it makes sense alone. Deep mode also asks the model for up to three more searches.
2. **Search.** `app/dss/sources.py` lists 14 sources. Each says for which questions it is worth asking: arXiv isn't asked about recipes. Once the open web has answered, the others get half a second more (two in deep mode).
3. **Rank.** Lists are merged by reciprocal rank fusion, the same page under several addresses counts once, and a cross-encoder scores title and snippet against the question.
4. **Read.** Six pages side by side in fast mode, sixteen in deep mode, at most two (four) from one site. A page that is blocked gives its place to the next. What arrives late still lands in the library.
5. **Choose.** Pages are cut into passages of about 130 words that remember the headings above them. The best go to the model, with passages from the library competing on equal terms. If none is relevant, the answer is "nothing found", and no model is asked.
6. **Write and check.** Each sentence is checked as soon as it is complete, while the next one is being written.

Everything is streamed from `POST /api/ask` as server-sent events: `plan`, `source`, `results`, `read`, `sources`, `delta`, `check`, `done`. `check.at` and `check.len` are byte offsets into the answer so far.

## Checking

For each citation the checker takes runs of one to four sentences from the cited passages and asks an entailment model whether they support the claim.

| Status | Meaning |
|---|---|
| `supported` | entailment of 0.7 or more, and every figure in the sentence is in the source |
| `partial` | entailment of 0.2 or more, or most of the words are there |
| `unsupported` | neither |
| `conflict` | the source contradicts it with 0.8 or more |
| `uncited` | a claim without a citation |

Without the model files the same code falls back to word overlap. The Health tab shows which one is active. Overlap is good enough for tests and not for use.

## The library

One SQLite file with full text search, and vectors in memory. A page keeps its last five versions. It used to be Postgres, Redis, Chroma and an embedding service, for a library that fits in one process.

## Security

Pages come from strangers. The crawler parses them in worker processes with a time limit, resolves every address itself and connects only to public ones, also for what Chromium loads. It has no keys and shares no network with the gateway. Only the app's port is published, on 127.0.0.1. `DSS_TOKEN` adds a token.

## Proxies

Optional, and only used when a question asks for a country (`"country": "de"`). Two providers can be set, and the second is used when the first fails. `PROXY_LIMIT_MB` caps the month. A site that refused a direct request isn't tried again through a proxy.

## What version 1 had that is gone

Fourteen containers became four and 47,000 lines were removed. Most of it is replaced; this is what isn't:

| Gone | Why |
|---|---|
| YaCy, DuckDuckGo instant answers, wikibooks, wikiversity, wikisource, wikidata, GitLab, DOAJ, Crossref, Internet Archive sources | rarely gave a used source, or covered by another one |
| Tor, Tinyproxy and the free proxy pool | slow, and only useful against sites that had said no |
| Wayback copies of paywalled articles | a way around a paywall |
| Reddit and Twitter shortcuts | both refuse |
| OCR of scanned PDFs | 400 MB of models for a rare case |
| RSS watch lists and scheduled re-reading | not part of answering a question |
| The fact store | it called a claim verified when the model had said so itself |
| Go clients, Python and C++ SDKs | `dss --json` and a small HTTP API |
| Grafana, Prometheus, Traefik, nginx | the Health tab, and nothing to put a proxy in front of |

`/api/aggregate` on the app and `/crawl` on the crawler still answer in their old shape. The old library comes over with `make import FROM=<volume or folder with warehouse.db>`.
