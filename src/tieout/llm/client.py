"""Clients for one structured reply: the real model through OpenRouter, a response cache, and a scripted fake.

Every client has the same method:

    complete(model=..., system=..., messages=[...], tool={...}, max_tokens=...) -> dict
        {"input": <the reply as a dict, or None if it was not valid JSON>,
         "usage": {"input_tokens", "output_tokens"}, "stop_reason": str, "cached": bool}

`tool` is {"name", "description", "input_schema"}. The real client calls OpenRouter's
OpenAI-compatible chat endpoint and asks for a JSON reply that matches `input_schema` (structured
outputs, `response_format` json_schema with `strict: true`). It asks OpenRouter to route only to
providers that support every parameter sent (`provider.require_parameters`), so a provider without
structured outputs is never used silently. Forcing a tool call with `tool_choice` is rejected by
current Sonnet models, so it is not used.

The cache stores only responses and the request hash, never prompts, so file contents are not
written to disk a second time (CLAUDE.md rule 9).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tieout.config import dotenv_value

# Free models (":free") allow about 20 calls a minute and are often busy, so calls are spaced out and retried
FREE_SPACING = 3.2
WAITS = (5, 15, 30, 60)  # seconds before each new try after "too many requests" or a server fault
BUSY = (408, 429, 500, 502, 503, 504)


class LLMError(RuntimeError):
    pass


class LLMBusyError(LLMError):
    """The model or provider is busy: the same call may work in a moment."""


class LLMTimeoutError(LLMBusyError):
    """No reply in time. Each try can take minutes and may be billed, so it is repeated only once."""


class LLMAccessError(LLMError):
    """The key is refused, out of credit or over its limit: every further call would fail the same way."""


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
KEY_NAMES = ("OPENROUTER_API_KEY", "OPENROUTER_KEY")  # environment first, then .env, either name
# OpenRouter's finish reasons, mapped to the names the reports already use ("max_tokens" = cut off)
STOP_REASONS = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use"}


def openrouter_key(root: Path | None = None) -> str | None:
    for name in KEY_NAMES:
        if os.environ.get(name):
            return os.environ[name]
    for name in KEY_NAMES:
        value = dotenv_value(name, root)
        if value:
            return value
    return None


class OpenRouterClient:
    """The real model, through OpenRouter. Only `complete` needs the key, so cached runs work without one.

    `session` is anything with a requests-style `post(url, headers=, json=, timeout=)`; tests pass a fake.
    """

    def __init__(
        self,
        api_key: str | None = None,
        root: Path | None = None,
        session: Any | None = None,
        timeout: float = 300,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next_free = 0.0
        self._key = api_key or openrouter_key(root)
        self._session = session
        self.timeout = timeout

    @property
    def has_key(self) -> bool:
        return bool(self._key)

    def _pace(self, model: str) -> None:
        if not model.endswith(":free"):
            return
        with self._lock:
            now = time.monotonic()
            wait = max(0.0, self._next_free - now)
            self._next_free = now + wait + FREE_SPACING
        if wait:
            self._sleep(wait)

    def _post(self, body: dict) -> dict:
        """One reply, waiting and trying again while the model is busy."""
        timeouts = 0
        for wait in (*WAITS, None):
            self._pace(body["model"])
            try:
                return self._post_once(body)
            except LLMBusyError as exc:
                timeouts += isinstance(exc, LLMTimeoutError)
                if wait is None or timeouts > 1:
                    raise
                print(f"{str(exc)[:120]}; trying again in {wait} s", file=sys.stderr, flush=True)
                self._sleep(wait)
        raise AssertionError("unreachable")

    def _post_once(self, body: dict) -> dict:
        if not self._key:
            raise LLMError("OPENROUTER_KEY is not set. Add it to .env (git-ignored).")
        if self._session is None:
            import requests

            self._session = requests.Session()
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Content-Type": "application/json",
            "X-Title": "TieOut",
        }
        try:
            resp = self._session.post(OPENROUTER_URL, headers=headers, json=body, timeout=self.timeout)
        except Exception as exc:  # the message never includes the key
            name = type(exc).__name__
            kind = LLMError
            if isinstance(exc, OSError) and not isinstance(exc, ValueError):  # connection faults, not a bad request
                kind = LLMTimeoutError if "Timeout" in name and "Connect" not in name else LLMBusyError
            raise kind(f"OpenRouter request failed: {name}") from None
        try:
            data = resp.json()
        except ValueError:
            data = None
        if resp.status_code != 200:
            why = _error_message(data)
            raise _kind(resp.status_code, why)(f"OpenRouter returned HTTP {resp.status_code}: {why}")
        if not isinstance(data, dict):
            raise LLMError("OpenRouter returned a reply that is not JSON")
        if "error" in data:  # errors can also arrive with HTTP 200
            why, code = _error_message(data), data["error"].get("code") if isinstance(data["error"], dict) else None
            raise _kind(code, why)(f"OpenRouter error: {why}")
        choice = (data.get("choices") or [{}])[0]
        if choice.get("error") or choice.get("finish_reason") == "error":  # failed part-way: not an answer to keep
            raise LLMBusyError(f"OpenRouter reply failed part-way: {_error_message(choice)}")
        return data

    def complete(self, *, model: str, system: str, messages: list[dict], tool: dict, max_tokens: int) -> dict:
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, *messages],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": tool["name"], "strict": True, "schema": tool["input_schema"]},
            },
            "provider": {"require_parameters": True},
        }
        data = self._post(body)
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("OpenRouter reply has no choices")
        choice = choices[0]
        content = (choice.get("message") or {}).get("content")
        if isinstance(content, list):  # some providers return content parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        try:
            parsed = json.loads(content or "")
        except json.JSONDecodeError:
            parsed = None  # fails the schema check, which triggers the retry
        usage = data.get("usage") or {}
        reason = choice.get("finish_reason")
        return {
            "input": parsed if isinstance(parsed, dict) else None,
            "usage": {
                "input_tokens": int(usage.get("prompt_tokens") or 0),
                "output_tokens": int(usage.get("completion_tokens") or 0),
            },
            "stop_reason": STOP_REASONS.get(reason, reason),
            "cached": False,
        }


def _kind(status: Any, message: str) -> type[LLMError]:
    if status == 403 and re.search(r"moderation|flagged", message, re.I):
        return LLMError  # this one question was refused, not the key
    if status in (401, 402, 403) or "per-day" in message:  # the day's free calls are used up
        return LLMAccessError
    return LLMBusyError if status in BUSY else LLMError


def _error_message(data: Any) -> str:
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        err = data["error"]
        return str(err.get("message") or err.get("code") or "unknown error")[:300]
    return "no error details"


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
    inner = None if offline else OpenRouterClient(root=root)
    if inner is not None and not inner.has_key:
        print(
            "OPENROUTER_KEY is empty (environment and .env), so only cached responses can be used.\n"
            "Add a line OPENROUTER_KEY=sk-or-... to .env and save it.",
            file=sys.stderr,
        )
        inner = None
    return CachedClient(inner, cache_dir)
