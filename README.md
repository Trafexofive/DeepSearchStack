# DeepSearchStack

Ask a question on your own machine and get an answer in which every sentence has been checked against the page it cites.

![The answer on the left, and beside each sentence what its source really says](docs/img/margin.png)

It searches the web and 13 specialist sources, opens the best pages, lets a language model write an answer from them, and then compares each sentence with the passage it points to. Green means the source says it, amber means part of it is there, red means it isn't. Every page it reads is kept in a library you can search.

The model is the only part that isn't on your machine, and it can be: any OpenAI-compatible server works.

## Start it

You need Docker with Compose, and a key for one model provider. [NVIDIA](https://build.nvidia.com) and [Gemini](https://aistudio.google.com) have free tiers.

```sh
git clone https://github.com/Trafexofive/DeepSearchStack && cd DeepSearchStack
cp .env.example .env     # put one key in it
make up                  # four containers, on 127.0.0.1:8083 only
make client && bin/dss   # the terminal client, see the note below
```

To look around first, without a key: `make demo`, then `DSS_URL=http://127.0.0.1:18083 bin/dss`. It runs the same containers against a pretend internet about Raft, Paxos and bread.

## The client

One 2 MB binary. It is drawn with inkcell, a terminal library of mine that isn't public yet, so for now only people with access to it can build the client. The web API and everything else work without it.

Press `?` and it lists what every key does to the thing that is highlighted.

| | |
|---|---|
| ![Desk: sources, answer and the cited passage](docs/img/desk.png) | ![Ledger: one row per sentence](docs/img/ledger.png) |
| **Desk**: sources, answer, and the passage behind the selected sentence | **Ledger**: one row per sentence, claim against source |
| ![A live answer, with checks arriving while it writes](docs/img/live.png) | ![The same answer in 64 columns](docs/img/small.png) |
| Checks arrive while the model is still writing | It folds down to 30 columns |

`l` changes the look, `t` the colours, `enter` opens the source at the quoted line, `f` asks a follow-up. The other tabs search without a model, browse the library, crawl a site in the background, and show how every part and source is doing.

The same binary works in scripts:

```sh
dss ask "what does SIGWINCH do"        # the answer, its sources, and the sentences to check yourself
dss search "terminal file manager"     # ranked results, no model
dss read https://example.com/page.pdf  # one page as markdown
dss ask --json "..." | jq .check
```

## How it works

```
question ─► search 14 sources ─► fuse and rank ─► open the best pages ─► pick passages ─► model writes ─► check each sentence
                                                         │                     ▲
                                                         └────► library ───────┘
```

| Container | What it does | What it can't reach |
|---|---|---|
| `app` | sources, ranking, answers, checks, library (one SQLite file) | |
| `crawler` | turns HTML, PDF, Word and EPUB into markdown, with Chromium for pages that need it | your keys, the gateway, private addresses |
| `gateway` | one address for all model providers, with budgets and failover; the only holder of keys | |
| `searxng` | the open web through several search engines | |

- **Ranking.** Result lists are merged by reciprocal rank fusion, then a small cross-encoder scores them. Passages are picked the same way, from the pages and from the library.
- **Checking.** An entailment model compares each sentence with the best runs of text in the passages it cites. A figure that isn't in the source is never green.
- **The three small models** run on the CPU, are built into the image, and need no download at start.
- **Free tiers.** The gateway counts requests per minute, rests a provider that says "too many", and moves on to the next one. It only switches before the first word, so one answer has one author.
- **Manners.** It reads robots.txt, waits between requests to the same site, and takes a refusal as a refusal. It doesn't get around logins, paywalls or bot checks.

The API is at `http://127.0.0.1:8083/docs`. [docs/design.md](docs/design.md) has the reasons behind the parts.

## Numbers

Measured on a 4-core cloud machine on January 2, 2027, unless it says otherwise.

| | |
|---|---|
| Containers | 4 |
| Cold start, images built, without the ranking models | 12 s |
| Memory right after an answer, models and Chromium loaded | 620 MiB app, 302 MiB crawler, 83 MiB searxng, 37 MiB gateway |
| Client | 2.1 MB, needs only libc |
| Tests | 84 for the services, 98 checks for the client, and a boot of the real containers |

How often is the sentence check right? 113 sentences about 17 short passages were marked by hand, and `make checks` compares. The thresholds were set while looking at 73 of them. The other 40 were written and marked before their first run:

| 40 fresh sentences | Green | Amber or red |
|---|---|---|
| 19 that the passage backs | 17 | 2 |
| 21 that it doesn't say or contradicts | 1 | 20 |

The one wrong green: "RDB logs every single write", next to a passage that says this about AOF. On a shared 4-core machine one comparison takes about 17 ms, and a sentence needs up to 20 of them.

Not measured yet: answer quality and speed with a real language model and the real web. `make bench` asks 40 questions with known answers, six of them about things that don't exist, and counts right answers, fitting sources, backed sentences and seconds. Its result belongs here, and until it is here, treat quality as unproven.

## Limits

- A green mark means the cited page says it. It doesn't mean the page is right.
- The check reads the passages the model was shown, so a true sentence can be amber because the proof stood elsewhere on the page.
- Search engines sometimes refuse SearXNG. The other 13 sources don't depend on it, and the Health tab says who refused.
- Ranking and checking were chosen with English in mind. Other languages work less well.
- The client speaks plain HTTP. For a stack on another machine, use WireGuard or an SSH tunnel.

## Working on it

```sh
make test    # fast tests, no containers
make checks  # how often the sentence check is right
make smoke   # boots the four containers against a pretend internet, asks, checks, removes them
```

The pictures show real pages from crates.io. The model's reply in them was written by hand to show every kind of mark.
