"""The only place that talks to an LLM. Provider is chosen by LLM_PROVIDER (see config.py).

    python -m app.llm models   # list the model IDs your provider/key can use
"""
import json
import re
import sys
import time

import anthropic
import httpx

from .config import settings, tls_verify

PROVIDERS = ("anthropic", "openai")
_anthropic: anthropic.Anthropic | None = None
_http: httpx.Client | None = None


def _provider() -> str:
    p = settings.llm_provider.strip().lower()
    if p not in PROVIDERS:
        raise ValueError(f"LLM_PROVIDER must be one of {PROVIDERS}, got {settings.llm_provider!r}")
    return p


def client() -> anthropic.Anthropic:
    global _anthropic
    if _anthropic is None:
        _anthropic = anthropic.Anthropic(
            api_key=settings.llm_api_key or settings.anthropic_api_key,
            http_client=anthropic.DefaultHttpxClient(verify=tls_verify()),
        )
    return _anthropic


def _openai_http() -> httpx.Client:
    global _http
    if _http is None:
        if not settings.llm_base_url:
            raise ValueError("LLM_BASE_URL is required when LLM_PROVIDER=openai")
        headers = {"Authorization": f"Bearer {settings.llm_api_key}"} if settings.llm_api_key else {}
        _http = httpx.Client(base_url=settings.llm_base_url.rstrip("/") + "/", headers=headers,
                             timeout=300, verify=tls_verify())
    return _http


RETRY_STATUS = {429, 500, 502, 503, 504}  # rate limits and temporary overload ("high demand")
RETRY_WAITS = (2, 8, 20)  # seconds; capped by a shorter Retry-After from the provider


def _quota(r: httpx.Response) -> dict | None:
    """For a 429, what was exceeded (Gemini/Google-style error details); None if not parseable."""
    if r.status_code != 429:
        return None
    try:
        body = r.json()
        err = body[0]["error"] if isinstance(body, list) else body["error"]
    except Exception:
        return None
    if not isinstance(err, dict):  # other providers may send a plain string
        return None
    info = {"per_day": False, "limit": None, "model": None, "retry_s": None}
    for d in err.get("details", []) or []:
        kind = str(d.get("@type", "")).rsplit(".", 1)[-1]
        if kind == "QuotaFailure":
            for v in d.get("violations", []):
                info["per_day"] |= "PerDay" in str(v.get("quotaId", ""))
                info["limit"] = info["limit"] or v.get("quotaValue")
                info["model"] = info["model"] or (v.get("quotaDimensions") or {}).get("model")
        elif kind == "RetryInfo":
            m = re.match(r"([\d.]+)s", str(d.get("retryDelay", "")))
            info["retry_s"] = float(m.group(1)) if m else None
    return info


def _hopeless(r: httpx.Response) -> bool:
    """A daily quota (or a wait longer than our retries) won't clear by retrying now."""
    q = _quota(r)
    return bool(q and (q["per_day"] or (q["retry_s"] or 0) > sum(RETRY_WAITS)))


def _send(method: str, path: str, **kw) -> httpx.Response:
    """One request, retried with backoff on per-minute rate limits and temporary server errors."""
    for attempt in range(len(RETRY_WAITS) + 1):
        r = _openai_http().request(method, path, **kw)
        if r.status_code not in RETRY_STATUS or attempt == len(RETRY_WAITS) or _hopeless(r):
            return r
        wait = RETRY_WAITS[attempt]
        try:
            wait = min(wait, max(0.0, float(r.headers.get("retry-after", wait))))
        except ValueError:
            pass
        time.sleep(wait)
    raise AssertionError("unreachable")


def _check(r: httpx.Response) -> dict:
    if not r.is_error:
        return r.json()
    q = _quota(r)
    if q and (q["per_day"] or (q["retry_s"] or 0) > sum(RETRY_WAITS)):
        which = q["model"] or "this model"
        limit = f" ({q['limit']} requests per day on the free tier)" if q["limit"] else ""
        when = f" It resets in about {round(q['retry_s'] / 3600, 1)} hours." if q["retry_s"] else ""
        raise RuntimeError(f"Daily quota used up for {which}{limit}.{when} Switch MODEL in .env to another "
                           "model, or enable billing for your Gemini API key.")
    hint = " Try again in a minute." if r.status_code in RETRY_STATUS else ""
    # surface the provider's message (wrong model ID, bad key, quota) instead of a bare status
    raise RuntimeError(f"{settings.llm_provider} API error {r.status_code}: {r.text[:500]}{hint}")


def ask(system: str, user: str, max_tokens: int = 2000, model: str | None = None) -> str:
    model = model or settings.model
    if _provider() == "anthropic":
        r = client().messages.create(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return "".join(b.text for b in r.content if b.type == "text")

    # OpenAI-compatible. No token cap is sent: reasoning models may spend output tokens on thinking
    # (which would cut the answer off), and some APIs reject `max_tokens` outright.
    data = _check(_send("POST", "chat/completions", json={
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }))
    return data["choices"][0]["message"].get("content") or ""


def ask_json(system: str, user: str, max_tokens: int = 2000, model: str | None = None) -> dict:
    text = ask(system + "\nReturn ONLY valid JSON. No prose, no code fences.", user, max_tokens, model)
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    if not text:
        raise ValueError(f"Model {model or settings.model} returned no text")
    return json.loads(text)


def list_models() -> list[str]:
    if _provider() == "anthropic":
        return [m.id for m in client().models.list()]
    # Gemini lists "models/<id>"; the bare <id> is what MODEL needs.
    return sorted(m["id"].removeprefix("models/") for m in _check(_send("GET", "models"))["data"])


if __name__ == "__main__":
    if sys.argv[1:] != ["models"]:
        sys.exit("usage: python -m app.llm models")
    print(f"provider={settings.llm_provider} model={settings.model} scoring_model={settings.scoring_model or '(model)'}")
    for mid in list_models():
        print(" ", mid)
