"""The three small models that judge text, all on the CPU through ONNX Runtime.

    embed    bge-small-en-v1.5          finds saved passages by meaning
    rerank   ms-marco-MiniLM-L-6-v2     scores "does this passage answer that question"
    entail   nli-deberta-v3-xsmall      scores "does this passage support that sentence"

Without model files every call falls back to word overlap. The tests run that
way, and /api/health says so.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections import Counter
from functools import lru_cache

import numpy as np

from . import config
from .text import terms

log = logging.getLogger("dss")
DIM = 384


class _Net:
    def __init__(self, name: str, limit: int):
        import onnxruntime as ort
        from tokenizers import Tokenizer, Truncation

        ort.set_default_logger_severity(3)  # it warns about graphics cards it does not find
        path = config.MODELS / name
        tok = Tokenizer.from_file(path / "tokenizer.json")
        tok.truncation, tok.padding = Truncation(limit), None
        self.tok = tok.compile()
        opt = ort.SessionOptions()
        opt.intra_op_num_threads = config.THREADS
        opt.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.net = ort.InferenceSession(str(path / "model.onnx"), opt, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.net.get_inputs()}

    def __call__(self, items: list, batch: int = 16) -> np.ndarray:
        enc = self.tok.encode_batch(items)
        order = sorted(range(len(enc)), key=lambda i: len(enc[i].ids))  # similar lengths together: less padding
        out: list = [None] * len(enc)
        for at in range(0, len(order), batch):
            idx = order[at : at + batch]
            width = max(len(enc[i].ids) for i in idx)
            feed = {k: np.zeros((len(idx), width), np.int64) for k in ("input_ids", "attention_mask", "token_type_ids")}
            for row, i in enumerate(idx):
                n = len(enc[i].ids)
                feed["input_ids"][row, :n] = enc[i].ids
                feed["attention_mask"][row, :n] = 1
                feed["token_type_ids"][row, :n] = enc[i].type_ids
            y = self.net.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            for row, i in enumerate(idx):
                out[i] = y[row]
        return out


@lru_cache(maxsize=3)
def _net(name: str, limit: int) -> _Net | None:
    if not (config.MODELS / name / "model.onnx").exists():
        log.warning("model %s is not here, using word overlap instead", name)
        return None
    try:
        return _Net(name, limit)
    except Exception:  # noqa: BLE001  a damaged file must not take the whole stack down; /health shows it
        log.exception("model %s can't be loaded, using word overlap instead", name)
        return None


def _embedder():
    return _net("embed", 320)


def _reranker():
    return _net("rerank", 320)


def _entailer():
    return _net("entail", 320)


def state() -> dict:
    return {n: "ready" if f() else "word overlap" for n, f in
            (("embed", _embedder), ("rerank", _reranker), ("entail", _entailer))}


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, float(x)))))


# ── embed ─────────────────────────────────────────────────────────────────

def _hashed(text: str) -> np.ndarray:
    v = np.zeros(DIM, np.float32)
    for w, n in Counter(terms(text)).items():
        h = int.from_bytes(hashlib.blake2b(w.encode(), digest_size=4).digest(), "big")
        v[h % DIM] += (1 + math.log(n)) * (1 if h & 1 << 20 else -1)
    return v


def embed(texts: list[str], query: bool = False) -> np.ndarray:
    """Unit vectors, one row per text."""
    if not texts:
        return np.zeros((0, DIM), np.float32)
    if net := _embedder():
        if query:
            texts = [f"Represent this sentence for searching relevant passages: {t}" for t in texts]
        v = np.stack([y[0] for y in net(texts)]).astype(np.float32)  # first token
    else:
        v = np.stack([_hashed(t) for t in texts])
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)


# ── rerank ────────────────────────────────────────────────────────────────

def overlap(query: str, texts: list[str]) -> list[float]:
    """BM25 over just these texts, scaled to 0..1 by the best a text could do."""
    q = list(dict.fromkeys(terms(query)))
    docs = [Counter(terms(t)) for t in texts]
    if not q or not docs:
        return [0.0] * len(texts)
    avg = sum(d.total() for d in docs) / len(docs) or 1
    idf = {w: math.log(1 + (len(docs) - (n := sum(w in d for d in docs)) + 0.5) / (n + 0.5)) + 0.2 for w in q}
    top = sum(idf.values()) * 2.2
    return [
        sum(idf[w] * d[w] * 2.2 / (d[w] + 1.2 * (0.25 + 0.75 * d.total() / avg)) for w in q if w in d) / top
        for d in docs
    ]


def rerank(query: str, texts: list[str]) -> list[float]:
    """0..1 per text: how well it answers the query."""
    if not texts:
        return []
    if net := _reranker():
        return [sigmoid(y[0]) for y in net([(query, t) for t in texts])]
    q = set(terms(query))
    cover = [len(q & set(terms(t))) / max(1, len(q)) for t in texts]
    return [0.5 * o + 0.5 * c for o, c in zip(overlap(query, texts), cover, strict=True)]


def ready() -> bool:
    return _reranker() is not None


def relevant() -> float:
    """A passage scored below this doesn't answer the question. Shared words alone are weaker evidence."""
    return 0.12 if ready() else 0.2


# ── entail ────────────────────────────────────────────────────────────────

def judges() -> bool:
    return _entailer() is not None


def entail(pairs: list[tuple[str, str]]) -> list[tuple[float, float]]:
    """(supports, contradicts) for every (passage, sentence)."""
    if not pairs:
        return []
    if net := _entailer():
        out = []
        for y in net(pairs):  # labels: contradiction, entailment, neutral
            e = np.exp(y - y.max())
            e /= e.sum()
            out.append((float(e[1]), float(e[0])))
        return out
    out = []
    for passage, sentence in pairs:
        have, want = set(terms(passage)), set(terms(sentence))
        share = len(have & want) / max(1, len(want))
        out.append((max(0.0, min(1.0, (share - 0.3) / 0.5)), 0.0))
    return out


_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)*")


def numbers(text: str) -> set[str]:
    """Figures in a text, written one way: 1,000 is 1000 and 5.0 is 5."""
    out = set()
    for n in _NUMBER.findall(text):
        n = n.replace(",", "")
        if n.count(".") == 1:
            n = n.rstrip("0").rstrip(".")
        out.add(n)
    return out


def main() -> int:
    """`python -m dss.models`: do the three models load, judge plain cases right, and how fast are they here?"""
    import time

    for f in sorted(config.MODELS.glob("*/*")):
        print(hashlib.sha256(f.read_bytes()).hexdigest(), f.relative_to(config.MODELS))
    bad = [n for n, s in state().items() if s != "ready"]
    passage = "Raft uses randomized election timeouts, chosen from a fixed interval such as 150 to 300 ms, so split votes are rare."
    others = ["Sourdough bread rises for twelve hours in a cold kitchen.", "Paxos was described by Leslie Lamport in 1998."]
    question = "How does Raft avoid split votes?"
    yes, no, unrelated = entail([(passage, "Raft picks its election timeouts at random."),
                                 (passage, "Raft uses the same election timeout on every server."),
                                 (others[0], "Raft picks its election timeouts at random.")])
    ranked = rerank(question, [passage, *others])
    near = embed([passage, *others]) @ embed([question], query=True)[0]
    print(f"entail   says so {yes[0]:.2f}, says the opposite {no[1]:.2f}, unrelated {unrelated[0]:.2f}")
    print("rerank  ", " ".join(f"{x:.3f}" for x in ranked))
    print("embed   ", " ".join(f"{x:.3f}" for x in near))
    if yes[0] < 0.6 or no[1] < 0.5 or unrelated[0] > 0.3:
        bad.append("entail judges wrong")
    if max(ranked[1:]) >= relevant() or ranked[0] < relevant() or near[0] <= max(near[1:]):
        bad.append("ranking judges wrong")
    for name, fn in (("embed", lambda: embed([passage * 4] * 32)), ("rerank", lambda: rerank(question, [passage * 4] * 32)),
                     ("entail", lambda: entail([(passage * 2, question)] * 32))):
        t = time.perf_counter()
        fn()
        print(f"{name:8} {(time.perf_counter() - t) / 32 * 1000:.0f} ms each, {config.THREADS} threads")
    print("FAIL  " + ", ".join(bad) if bad else "ok    the models judge plain cases right")
    return bool(bad)


if __name__ == "__main__":
    raise SystemExit(main())
