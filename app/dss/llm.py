"""Talking to the gateway."""

from __future__ import annotations

import json
import re

import httpx

from . import config


class NoModel(Exception):
    pass


class Thinking:
    """Drops <think>…</think>, also when the tags arrive in pieces."""

    def __init__(self) -> None:
        self.buf, self.inside = "", False

    def feed(self, text: str) -> str:
        self.buf += text
        out = ""
        while self.buf:
            tag = "</think>" if self.inside else "<think>"
            at = self.buf.find(tag)
            if at >= 0:
                out += "" if self.inside else self.buf[:at]
                self.buf = self.buf[at + len(tag):]
                self.inside = not self.inside
                continue
            hold = next((n for n in range(min(len(tag) - 1, len(self.buf)), 0, -1) if tag.startswith(self.buf[-n:])), 0)
            out += "" if self.inside else self.buf[: len(self.buf) - hold]
            self.buf = self.buf[len(self.buf) - hold:]
            break
        return out


async def stream(http: httpx.AsyncClient, messages: list[dict], model: str, usage: dict, max_tokens: int = 1200):
    """Yield text. Fills `usage` with the model that answered and its token counts."""
    body = {"model": model, "messages": messages, "stream": True, "temperature": 0.2, "max_tokens": max_tokens,
            "stream_options": {"include_usage": True}}
    think = Thinking()
    async with http.stream("POST", f"{config.GATEWAY}/v1/chat/completions", json=body, timeout=httpx.Timeout(120, connect=5)) as r:
        if r.status_code != 200:
            raw = (await r.aread()).decode("utf-8", "replace")
            try:
                raw = json.loads(raw)["detail"]
            except (ValueError, KeyError, TypeError):
                pass
            raise NoModel(str(raw)[:400])
        async for line in r.aiter_lines():
            if not line.startswith("data:") or line.endswith("[DONE]"):
                continue
            chunk = json.loads(line[5:])
            if err := chunk.get("error"):
                raise NoModel(err.get("message", "the model stopped") if isinstance(err, dict) else str(err))
            usage["model"] = chunk.get("model") or usage.get("model", "")
            if u := chunk.get("usage"):
                usage |= {"prompt": u.get("prompt_tokens", 0), "completion": u.get("completion_tokens", 0)}
            for c in chunk.get("choices") or []:
                if text := think.feed((c.get("delta") or {}).get("content") or ""):
                    yield text
    if think.buf and not think.inside:
        yield think.buf


async def once(http: httpx.AsyncClient, prompt: str, model: str, max_tokens: int = 200) -> str:
    return "".join([t async for t in stream(http, [{"role": "user", "content": prompt}], model, {}, max_tokens)]).strip()


def lines(text: str, most: int) -> list[str]:
    """A model's list, without its bullets and numbers."""
    out = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", ln).strip(' "`') for ln in text.splitlines()]
    return [x for x in out if 5 < len(x) < 200][:most]
