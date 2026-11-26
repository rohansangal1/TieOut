"""OpenRouter client against a fake HTTP session: no network, no real key."""

import json

import pytest

from tieout.llm import client as llm
from tieout.llm.client import LLMError, OpenRouterClient, make_client

TOOL = {
    "name": "submit_ok",
    "description": "Say ok.",
    "input_schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]},
}
REQUEST = dict(
    model="anthropic/claude-sonnet-5.5",
    system="You are terse.",
    messages=[{"role": "user", "content": "Say ok."}],
    tool=TOOL,
    max_tokens=50,
)


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response, self.error = response, error
        self.posts = []

    def post(self, url, headers, json, timeout):
        self.posts.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        if self.error:
            raise self.error
        return self.response


def reply(content, finish="stop"):
    return {
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
    }


def test_request_shape_and_parsed_reply():
    session = FakeSession(FakeResponse(200, reply('{"ok": true}')))
    out = OpenRouterClient(api_key="sk-or-test", session=session).complete(**REQUEST)
    assert out == {
        "input": {"ok": True},
        "usage": {"input_tokens": 12, "output_tokens": 3},
        "stop_reason": "end_turn",
        "cached": False,
    }
    (post,) = session.posts
    assert post["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert post["headers"]["Authorization"] == "Bearer sk-or-test"
    assert post["headers"]["X-Title"] == "TieOut"
    body = post["json"]
    assert body["model"] == "anthropic/claude-sonnet-5.5"
    assert body["max_tokens"] == 50
    assert body["messages"] == [
        {"role": "system", "content": "You are terse."},
        {"role": "user", "content": "Say ok."},
    ]
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "submit_ok", "strict": True, "schema": TOOL["input_schema"]},
    }
    assert body["provider"] == {"require_parameters": True}
    json.dumps(body)  # the body is plain JSON


def test_invalid_or_cut_off_json_gives_none():
    session = FakeSession(FakeResponse(200, reply('{"ok": tr', finish="length")))
    out = OpenRouterClient(api_key="k", session=session).complete(**REQUEST)
    assert out["input"] is None
    assert out["stop_reason"] == "max_tokens"  # the name the reports already use for cut off
    session = FakeSession(FakeResponse(200, reply("[1, 2]")))
    assert OpenRouterClient(api_key="k", session=session).complete(**REQUEST)["input"] is None
    session = FakeSession(FakeResponse(200, reply(None)))
    assert OpenRouterClient(api_key="k", session=session).complete(**REQUEST)["input"] is None


def test_http_errors_raise_without_the_key():
    body = {"error": {"code": 401, "message": "No auth credentials found"}}
    session = FakeSession(FakeResponse(401, body))
    with pytest.raises(LLMError, match="HTTP 401: No auth credentials found") as err:
        OpenRouterClient(api_key="sk-or-secret", session=session).complete(**REQUEST)
    assert "sk-or-secret" not in str(err.value)
    with pytest.raises(LLMError, match="HTTP 502: no error details"):
        OpenRouterClient(api_key="k", session=FakeSession(FakeResponse(502, "<html>"))).complete(**REQUEST)
    with pytest.raises(LLMError, match="OpenRouter error: overloaded"):  # an error sent with HTTP 200
        overloaded = FakeResponse(200, {"error": {"message": "overloaded"}})
        OpenRouterClient(api_key="k", session=FakeSession(overloaded)).complete(**REQUEST)
    with pytest.raises(LLMError, match="no choices"):
        OpenRouterClient(api_key="k", session=FakeSession(FakeResponse(200, {"choices": []}))).complete(**REQUEST)
    with pytest.raises(LLMError, match="request failed: ConnectionError"):
        OpenRouterClient(api_key="sk-or-secret", session=FakeSession(error=ConnectionError("sk-or-secret"))).complete(
            **REQUEST
        )


def _repo(tmp_path, env_text):
    (tmp_path / "pyproject.toml").write_text("")
    (tmp_path / "configs").mkdir()
    (tmp_path / ".env").write_text(env_text)
    return tmp_path


def test_key_from_environment_or_env_file(tmp_path, monkeypatch):
    for name in llm.KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    root = _repo(tmp_path, "OPENROUTER_KEY =sk-or-from-file\n")
    assert llm.openrouter_key(root) == "sk-or-from-file"
    monkeypatch.setenv("OPENROUTER_KEY", "sk-or-env-short")
    assert llm.openrouter_key(root) == "sk-or-env-short"
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-env")
    assert llm.openrouter_key(root) == "sk-or-env"


def test_missing_key_raises_before_any_request(tmp_path, monkeypatch):
    for name in llm.KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    session = FakeSession(FakeResponse(200, reply('{"ok": true}')))
    with pytest.raises(LLMError, match="OPENROUTER_KEY"):
        OpenRouterClient(root=_repo(tmp_path, ""), session=session).complete(**REQUEST)
    assert session.posts == []


def test_make_client_without_key_is_cache_only(tmp_path, monkeypatch, capsys):
    for name in llm.KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    root = _repo(tmp_path, "")
    client = make_client(root, tmp_path / "cache")
    assert client.inner is None
    assert "OPENROUTER_KEY" in capsys.readouterr().err
