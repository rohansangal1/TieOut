"""Clients for one structured reply: the real Anthropic API, a response cache, and a scripted fake.

Every client has the same method:

    complete(model=..., system=..., messages=[...], tool={...}, max_tokens=...) -> dict
        {"input": <the reply as a dict, or None if it was not valid JSON>,
         "usage": {"input_tokens", "output_tokens"}, "stop_reason": str, "cached": bool}

`tool` is {"name", "description", "input_schema"}. The real client asks for a JSON reply that matches
`input_schema` (structured outputs, `output_config.format`). Forcing a tool call with `tool_choice`
is not supported by current Sonnet models, so it is not used.

The cache stores only responses and the request hash, never prompts, so file contents are not
written to disk a second time (CLAUDE.md rule 9).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tieout.config import dotenv_value


class LLMError(RuntimeError):
    pass


class AnthropicClient:
    """The real API. Created lazily so cached runs need neither the SDK nor a key."""

    def __init__(self, api_key: str | None = None, root: Path | None = None):
        self._key = api_key or os.environ.get("ANTHROPIC_API_KEY") or dotenv_value("ANTHROPIC_API_KEY", root)
        self._client = None

    @property
    def has_key(self) -> bool:
        return bool(self._key)

    def _sdk(self):
        if self._client is None:
            if not self._key:
                raise LLMError("ANTHROPIC_API_KEY is not set. Add it to .env (git-ignored).")
            try:
                import anthropic
            except ImportError as exc:
                raise LLMError('The anthropic SDK is not installed. Run: pip install -e ".[ai]"') from exc
            self._client = anthropic.Anthropic(api_key=self._key)
        return self._client

    def complete(self, *, model: str, system: str, messages: list[dict], tool: dict, max_tokens: int) -> dict:
        resp = self._sdk().messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            output_config={"format": {"type": "json_schema", "schema": tool["input_schema"]}},
        )
        text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", None) == "text")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None  # fails the schema check, which triggers the retry
        return {
            "input": parsed if isinstance(parsed, dict) else None,
            "usage": {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens},
            "stop_reason": resp.stop_reason,
            "cached": False,
        }


def request_key(**request: Any) -> str:
    return hashlib.sha256(json.dumps(request, sort_keys=True, default=str).encode()).hexdigest()


class CachedClient:
    """Answers repeated requests from disk. With inner=None it is replay-only (offline)."""

    def __init__(self, inner: Any | None, cache_dir: Path):
        self.inner = inner
        self.dir = Path(cache_dir)
        self.hits = self.misses = 0

    def complete(self, **request: Any) -> dict:
        path = self.dir / f"{request_key(**request)}.json"
        if path.exists():
            self.hits += 1
            return {**json.loads(path.read_text()), "cached": True}
        if self.inner is None:
            raise LLMError("offline: no cached response for this request")
        out = self.inner.complete(**request)
        self.misses += 1  # counts successful API calls only
        self.dir.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({k: out[k] for k in ("input", "usage", "stop_reason")}))
        return {**out, "cached": False}


class ScriptedClient:
    """A fake for tests: `respond(request)` returns the tool input. Records every request."""

    def __init__(self, respond: Callable[[dict], dict | None]):
        self.respond = respond
        self.calls: list[dict] = []

    def complete(self, **request: Any) -> dict:
        self.calls.append(request)
        return {
            "input": self.respond(request),
            "usage": {"input_tokens": 0, "output_tokens": 0},
            "stop_reason": "tool_use",
            "cached": False,
        }


def make_client(root: Path, cache_dir: Path, offline: bool = False) -> CachedClient:
    """Cached real client. With no API key it falls back to cache-only and says so once."""
    inner = None if offline else AnthropicClient(root=root)
    if inner is not None and not inner.has_key:
        import sys

        print(
            "ANTHROPIC_API_KEY is empty (environment and .env), so only cached responses can be used.\n"
            "Add a line ANTHROPIC_API_KEY=sk-ant-... to .env and save it.",
            file=sys.stderr,
        )
        inner = None
    return CachedClient(inner, cache_dir)
