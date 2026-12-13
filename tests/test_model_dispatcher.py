"""Unit tests for ModelDispatcher retry/params/redaction logic (no network).

Run with: PYTHONPATH=maestro_backend pytest tests/test_model_dispatcher.py
"""
import asyncio
from types import SimpleNamespace

import httpx
import openai
import pytest

from ai_researcher.agentic_layer import model_dispatcher as md


def _resp(content="hello", finish_reason="stop", usage=True, tool_calls=None):
    msg = SimpleNamespace(content=content, tool_calls=tool_calls)
    u = SimpleNamespace(prompt_tokens=5, completion_tokens=7, total_tokens=12) if usage else None
    return SimpleNamespace(choices=[SimpleNamespace(message=msg, finish_reason=finish_reason)], usage=u)


def _status_error(code, headers=None):
    req = httpx.Request("POST", "http://x/v1/chat/completions")
    r = httpx.Response(code, request=req, headers=headers or {}, json={"error": {"message": "boom"}})
    cls = openai.RateLimitError if code == 429 else openai.APIStatusError
    return cls("boom", response=r, body=None)


class FakeClient:
    base_url = "http://x/v1/"

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    async def _create(self, **params):
        self.calls.append(dict(params))
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out


def _dispatcher(client, model="gpt-4o-mini", provider="custom"):
    d = md.ModelDispatcher({})
    d.retry_delay = 0
    d.max_retries = 3
    d._select_model_and_client = lambda requested_model=None, agent_mode=None: (client, model, provider)
    return d


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    async def fake_sleep(_):
        return None
    monkeypatch.setattr(md.asyncio, "sleep", fake_sleep)


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("name,expected", [
    ("openai/o3-mini", True), ("o1", True), ("o4-mini", True), ("gpt-5", True),
    ("openai/gpt-5-mini", True), ("gpt-4o", False), ("gpt-4o-mini", False),
    ("openai/gpt-4.1", False), ("gpt-5-chat-latest", False), ("llama-3-70b", False), (None, False),
])
def test_is_reasoning_model(name, expected):
    assert md.is_reasoning_model(name) is expected


def test_parse_retry_after():
    assert md.parse_retry_after({"retry-after": "3"}) == 3.0
    assert md.parse_retry_after({"retry-after-ms": "1500"}) == 1.5
    assert md.parse_retry_after({"retry-after": "9999"}) == md.MAX_RETRY_AFTER_SECONDS
    assert md.parse_retry_after({}) is None
    assert md.parse_retry_after({"retry-after": "garbage"}) is None


def test_redaction_never_leaks_key():
    safe = md._redact_provider_details({"api_key": "sk-secret-123", "base_url": "http://x"})
    assert "sk-secret-123" not in str(safe)
    assert safe["base_url"] == "http://x"


def test_retries_503_then_succeeds():
    client = FakeClient([_status_error(503), _resp()])
    d = _dispatcher(client)
    response, details = run(d.dispatch([{"role": "user", "content": "hi"}], agent_mode="research"))
    assert response is not None and len(client.calls) == 2
    assert details["prompt_tokens"] == 5


def test_non_retryable_400_raises():
    client = FakeClient([_status_error(400)])
    d = _dispatcher(client)
    with pytest.raises(openai.APIStatusError):
        run(d.dispatch([{"role": "user", "content": "hi"}]))


def test_gives_up_after_max_retries():
    client = FakeClient([_status_error(500)] * 3)
    d = _dispatcher(client)
    assert run(d.dispatch([{"role": "user", "content": "hi"}])) == (None, None)
    assert len(client.calls) == 3


def test_max_tokens_and_temperature_kwargs_honored():
    client = FakeClient([_resp()])
    d = _dispatcher(client)
    run(d.dispatch([{"role": "user", "content": "hi"}], max_tokens=20, temperature=0.1))
    assert client.calls[0]["max_tokens"] == 20
    assert client.calls[0]["temperature"] == 0.1


def test_reasoning_model_params():
    client = FakeClient([_resp()])
    d = _dispatcher(client, model="openai/o3-mini", provider="openai")
    run(d.dispatch([{"role": "user", "content": "hi"}], max_tokens=20, temperature=0.1))
    p = client.calls[0]
    assert "max_tokens" not in p and "temperature" not in p
    assert p["max_completion_tokens"] >= md.REASONING_MIN_COMPLETION_TOKENS


def test_truncated_json_retried_with_bigger_budget():
    client = FakeClient([_resp('{"a":', finish_reason="length"), _resp('{"a": 1}')])
    d = _dispatcher(client)
    response, details = run(d.dispatch([{"role": "user", "content": "hi"}], max_tokens=100,
                                       response_format={"type": "json_object"}))
    assert response.choices[0].message.content == '{"a": 1}'
    assert client.calls[1]["max_tokens"] == 200


def test_truncated_json_final_attempt_fails_visibly():
    client = FakeClient([_resp('{"a":', finish_reason="length")] * 3)
    d = _dispatcher(client)
    d.max_retries = 1
    response, details = run(d.dispatch([{"role": "user", "content": "hi"}], max_tokens=100,
                                       response_format={"type": "json_object"}))
    assert response is None and details["truncated"] is True


def test_temperature_400_retries_without_temperature():
    err = _status_error(400)
    err.args = ("Unsupported value: 'temperature' does not support 0.5 with this model",)
    client = FakeClient([err, _resp()])
    d = _dispatcher(client, model="gpt-4o", provider="openai")
    response, _ = run(d.dispatch([{"role": "user", "content": "hi"}]))
    assert response is not None and "temperature" not in client.calls[1]


def test_client_cache_reuses_until_credentials_change(monkeypatch):
    d = md.ModelDispatcher({})
    monkeypatch.setitem(md.config.PROVIDER_CONFIG, "custom", {"api_key": "k1", "base_url": "http://a/v1"})
    async def go():
        c1 = d._get_or_create_client("custom", None)
        c2 = d._get_or_create_client("custom", None)
        assert c1 is c2
        md.config.PROVIDER_CONFIG["custom"] = {"api_key": "k2", "base_url": "http://a/v1"}
        c3 = d._get_or_create_client("custom", None)
        assert c3 is not c1
        await asyncio.sleep(0)
    run(go())


def test_empty_content_cut_off_by_reasoning_retries_with_room_to_think():
    # Thinking models can spend a small budget entirely on reasoning: content "" + finish_reason=length
    client = FakeClient([_resp("", finish_reason="length"), _resp("three questions")])
    d = _dispatcher(client)
    response, details = run(d.dispatch([{"role": "user", "content": "hi"}], max_tokens=150))
    assert response.choices[0].message.content == "three questions"
    assert client.calls[1]["max_tokens"] == md.THINKING_RETRY_MIN_TOKENS  # max(150*4, floor)


def test_empty_content_with_stop_still_uses_plain_retry():
    client = FakeClient([_resp("", finish_reason="stop"), _resp("ok")])
    d = _dispatcher(client)
    response, details = run(d.dispatch([{"role": "user", "content": "hi"}], max_tokens=150))
    assert response.choices[0].message.content == "ok"
    assert client.calls[1]["max_tokens"] == 150
