import json
import types

import httpx
import pytest

from app import llm
from app.config import settings

REAL_CLIENT = httpx.Client


@pytest.fixture(autouse=True)
def reset_clients(monkeypatch):
    monkeypatch.setattr(llm, "_anthropic", None)
    monkeypatch.setattr(llm, "_http", None)


def _openai(monkeypatch, handler, **cfg):
    cfg = {"llm_provider": "openai", "llm_base_url": "https://llm.example/v1beta/openai",
           "llm_api_key": "test-key", "model": "big-model", **cfg}
    for k, v in cfg.items():
        monkeypatch.setattr(settings, k, v)
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    monkeypatch.setattr(llm.httpx, "Client", lambda **kw: REAL_CLIENT(**kw, transport=httpx.MockTransport(record)))
    return seen


def _reply(text):
    return lambda request: httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_openai_compatible_request_shape(monkeypatch):
    seen = _openai(monkeypatch, _reply("hello"))
    assert llm.ask("SYS", "USER", max_tokens=50) == "hello"
    req = seen[0]
    assert str(req.url) == "https://llm.example/v1beta/openai/chat/completions"
    assert req.headers["Authorization"] == "Bearer test-key"
    assert json.loads(req.content) == {
        "model": "big-model",
        "messages": [{"role": "system", "content": "SYS"}, {"role": "user", "content": "USER"}],
    }  # no max_tokens: reasoning models would otherwise truncate the answer


def test_openai_compatible_scoring_model_and_json(monkeypatch):
    seen = _openai(monkeypatch, _reply('```json\n{"score": 72}\n```'), scoring_model="small-model")
    assert llm.ask_json("SYS", "USER", model=settings.scoring_model) == {"score": 72}
    assert json.loads(seen[0].content)["model"] == "small-model"


def test_openai_compatible_errors_are_readable(monkeypatch):
    _openai(monkeypatch, lambda r: httpx.Response(404, json={"error": {"message": "model not found"}}))
    with pytest.raises(RuntimeError, match="404.*model not found"):
        llm.ask("S", "U")
    monkeypatch.setattr(llm, "_http", None)
    _openai(monkeypatch, _reply(""))
    with pytest.raises(ValueError, match="returned no text"):
        llm.ask_json("S", "U")


def test_local_server_without_key_and_missing_base_url(monkeypatch):
    seen = _openai(monkeypatch, _reply("ok"), llm_api_key="", llm_base_url="http://localhost:11434/v1")
    assert llm.ask("S", "U") == "ok" and "Authorization" not in seen[0].headers
    monkeypatch.setattr(llm, "_http", None)
    monkeypatch.setattr(settings, "llm_base_url", "")
    with pytest.raises(ValueError, match="LLM_BASE_URL"):
        llm.ask("S", "U")


def test_retries_temporary_errors_then_succeeds(monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    replies = iter([httpx.Response(503, json={"error": "high demand"}),
                    httpx.Response(429, headers={"retry-after": "1"}, json={"error": "rate"}),
                    httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})])
    seen = _openai(monkeypatch, lambda r: next(replies))
    assert llm.ask("S", "U") == "ok" and len(seen) == 3
    assert waits == [2, 1.0]  # backoff, then the provider's shorter Retry-After


def test_gives_up_after_retries_with_readable_error(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    seen = _openai(monkeypatch, lambda r: httpx.Response(503, json={"error": {"message": "high demand"}}))
    with pytest.raises(RuntimeError, match="503.*high demand"):
        llm.ask("S", "U")
    assert len(seen) == 4  # 1 try + 3 retries


def _gemini_429(quota_id, retry="81298s", model="gemini-4-hydrogen", limit="20"):
    return httpx.Response(429, json=[{"error": {"code": 429, "message": "You exceeded your current quota", "details": [
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
            {"quotaId": quota_id, "quotaValue": limit, "quotaDimensions": {"model": model},
             "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests"}]},
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry}]}}])


def test_daily_quota_fails_fast_with_clear_message(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("no retry")))
    seen = _openai(monkeypatch, lambda r: _gemini_429("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    with pytest.raises(RuntimeError) as e:
        llm.ask("S", "U")
    assert len(seen) == 1
    assert str(e.value) == ("Daily quota used up for gemini-4-hydrogen (20 requests per day on the free tier). "
                            "It resets in about 22.6 hours. Switch MODEL in .env to another model, "
                            "or enable billing for your Gemini API key.")


def test_per_minute_quota_is_still_retried(monkeypatch):
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    replies = iter([_gemini_429("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", retry="7s"),
                    httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})])
    _openai(monkeypatch, lambda r: next(replies))
    assert llm.ask("S", "U") == "ok" and waits == [2]


def test_does_not_retry_client_errors(monkeypatch):
    seen = _openai(monkeypatch, lambda r: httpx.Response(400, json={"error": "bad model"}))
    with pytest.raises(RuntimeError, match="400"):
        llm.ask("S", "U")
    assert len(seen) == 1


def test_list_models_openai_compatible(monkeypatch):
    seen = _openai(monkeypatch, lambda r: httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]}))
    assert llm.list_models() == ["a", "b"]
    assert str(seen[0].url).endswith("/v1beta/openai/models")


def test_anthropic_is_default_and_uses_sdk(monkeypatch):
    calls = []

    class FakeMessages:
        def create(self, **kw):
            calls.append(kw)
            return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text="claude says hi")])

    monkeypatch.setattr(llm, "_anthropic", types.SimpleNamespace(messages=FakeMessages()))
    assert settings.llm_provider == "anthropic"
    assert llm.ask("SYS", "USER", max_tokens=99) == "claude says hi"
    assert calls == [{"model": settings.model, "max_tokens": 99, "system": "SYS",
                      "messages": [{"role": "user", "content": "USER"}]}]


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "gemini")
    with pytest.raises(ValueError, match="LLM_PROVIDER must be one of"):
        llm.ask("S", "U")
