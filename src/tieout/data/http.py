"""HTTP helpers with polite rate limiting and SEC's User-Agent rule."""

from __future__ import annotations

import os
import time

import requests

from tieout.config import dotenv_value

_last_call = 0.0


class SecClient:
    """Minimal client for SEC endpoints.

    SEC requires a descriptive User-Agent with contact info and asks for at most
    10 requests per second. See https://www.sec.gov/page/sec-api-documentation
    """

    def __init__(self, user_agent: str, min_interval: float = 0.2) -> None:
        ua = os.environ.get("SEC_USER_AGENT") or dotenv_value("SEC_USER_AGENT") or user_agent
        if not ua or "your-email@example.com" in ua:
            raise SystemExit(
                'Set a real contact email for SEC: add SEC_USER_AGENT="Tieout research you@domain.com" to .env '
                "(git-ignored), or export SEC_USER_AGENT in your shell"
            )
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})
        self.min_interval = min_interval

    def get(self, url: str) -> requests.Response:
        global _last_call
        wait = self.min_interval - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        for attempt in range(3):
            resp = self.session.get(url, timeout=30)
            _last_call = time.monotonic()
            if resp.status_code in (429, 503):
                time.sleep(2 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp
        resp.raise_for_status()
        return resp

    def get_json(self, url: str) -> dict:
        return self.get(url).json()


def get(url: str, **kwargs) -> requests.Response:
    resp = requests.get(url, timeout=30, **kwargs)
    resp.raise_for_status()
    return resp
