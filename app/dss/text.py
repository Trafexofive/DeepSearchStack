"""Splitting text: into sentences, and pages into passages."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

STOP = frozenset(
    "a an and are as at be by can did do does for from had has have how i if in into is it its me my of on or our "
    "should so than that the their them then there these they this to use used using was we were what when where "
    "which who why will with would you your".split()
)
_WORD = re.compile(r"[^\W_]+(?:[.\-+#'][^\W_]+)*[+#]*")


def words(text: str) -> list[str]:
    """Lower-case words, accents folded. Keeps c++, node.js, 1.21.1 and utf-8 whole."""
    text = unicodedata.normalize("NFKD", text.lower())
    return _WORD.findall("".join(c for c in text if not unicodedata.combining(c)))


def stem(w: str) -> str:
    """Just enough to match plurals and tenses."""
    for end in ("ization", "ations", "ation", "ings", "ing", "ies", "ied", "ers", "ed", "es", "er", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[: -len(end)]
    return w


def terms(text: str) -> list[str]:
    return [stem(w) for w in words(text) if w not in STOP]


_ABBR = re.compile(r"\b(e\.g|i\.e|etc|vs|cf|al|fig|figs|eq|vol|pp|ca|approx|dr|mr|mrs|prof|st|jr|inc|ltd|dept|u\.s|[a-z])\.$", re.I)
_END = re.compile(r"(?<=[.!?؟。])[\"'”’)\]]*(?:\[\d+\])*\s+(?=[^\sa-z])")


def sentences(text: str) -> list[tuple[int, int]]:
    """(start, end) of every sentence. Citations after the full stop stay with their sentence."""
    spans, start = [], 0
    for m in _END.finditer(text):
        if _ABBR.search(text[start : m.start()]):
            continue
        end = m.start() + len(m.group().rstrip())
        if text[start:end].strip():
            spans.append((start, end))
        start = m.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans


@dataclass
class Passage:
    heading: str
    text: str


_OWN_LINE = re.compile(r"\s*([-*+>|]|\d+[.)])\s")


def _unwrap(lines: list[str]) -> str:
    """Join lines that were broken only to fit a width, as most readmes are. Otherwise a sentence loses its half."""
    out: list[str] = []
    for ln in lines:
        if out and len(out[-1]) >= 40 and out[-1][-1] not in ".!?:;|" and not _OWN_LINE.match(ln):
            out[-1] += " " + ln.strip()
        else:
            out.append(ln)
    return "\n".join(out)


def _blocks(md: str):
    """(kind, text) for headings, code, tables and paragraphs."""
    para: list[str] = []
    lines = iter(md.split("\n"))
    for ln in lines:
        s = ln.strip()
        if s.startswith("```"):
            if para:
                yield "text", _unwrap(para)
                para = []
            code = [ln]
            for c in lines:
                code.append(c)
                if c.strip().startswith("```"):
                    break
            yield "code", "\n".join(code)
        elif re.match(r"#{1,6}\s", s):
            if para:
                yield "text", _unwrap(para)
                para = []
            yield "head", s
        elif not s:
            if para:
                yield "text", _unwrap(para)
                para = []
        else:
            para.append(ln.rstrip())
    if para:
        yield "text", _unwrap(para)


def passages(md: str, target: int = 130, most: int = 210) -> list[Passage]:
    """Cut a page into passages of about `target` words that start and end at a sentence.

    Each remembers the headings above it, because "Defaults to 5 seconds" means
    nothing without "election timeout" over it.
    """
    out: list[Passage] = []
    path: list[tuple[int, str]] = []
    buf: list[str] = []
    size = 0

    def flush() -> None:
        nonlocal buf, size
        text = "\n".join(buf).strip()
        if size >= 6 or "```" in text:
            out.append(Passage(" > ".join(h for _, h in path[-2:]), text))
        buf, size = [], 0

    for kind, text in _blocks(md):
        if kind == "head":
            flush()
            level = len(text) - len(text.lstrip("#"))
            path = [p for p in path if p[0] < level] + [(level, text.lstrip("# ").strip(" #*")[:100])]
            continue
        n = len(text.split())
        if kind == "code" and n > most:
            text, n = "\n".join(text.split("\n")[:40]), most
        if size + n <= most:
            buf.append(text)
            size += n
        else:
            units = text.split("\n") if kind == "code" or "|" in text[:3] else [text[a:b] for a, b in sentences(text)]
            for unit in units:
                k = len(unit.split())
                if size and size + k > most:
                    flush()
                buf.append(unit)
                size += k
                if size >= target:
                    flush()
        if size >= target:
            flush()
    flush()
    return out


def clip(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rsplit(" ", 1)[0] + "…"
