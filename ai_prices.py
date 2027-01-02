"""Model prices that keep themselves up to date, for the AI Usage report.

engine.PRICING is a table written by hand, so every new model stayed without a
cost until an app update. This module downloads the current published prices at
most once a day (and sooner when a used model has no price yet) and keeps them
in the app-data folder, so a model released tomorrow gets its cost by itself.

Sources, both public and read without a key. Nothing about the user is sent:
  - LiteLLM's price catalogue on GitHub, which follows the providers' own
    pricing pages and lists new models soon after their release.
  - OpenRouter's own model list, for the models called through OpenRouter.

Rules:
  - Never a guess: a model that no source lists stays without a price. A zero
    price counts as free only where the provider really offers the model free.
  - A price change never rewrites the past: the old price is kept with the day
    it ended, and usage from before that day keeps its old cost.
  - A model that a source drops (retired) keeps its last known price.
  - A failed or broken download changes nothing.
"""
import datetime
import json
import math
import os
import threading
import time

LITELLM_URL = ("https://raw.githubusercontent.com/BerriAI/litellm/main/"
               "model_prices_and_context_window.json")
OPENROUTER_URL = "https://openrouter.ai/api/v1/models"

DAY = 24 * 3600
HOUR = 3600
_RETRY_AFTER_FAILURE = 10 * 60
_MAX_BYTES = 40 * 1024 * 1024
_MIN_MODELS = 50            # fewer than this is a broken file, not a catalogue
_MAX_USD_PER_TOKEN = 0.01   # $10,000 per 1M tokens: anything above is an error

# QA Studio's provider id -> LiteLLM's. Manus bills in credits, Ollama runs
# locally and NVIDIA's hosted endpoints are free, so they need no catalogue.
_LITELLM_PROVIDERS = {
    "anthropic": "anthropic", "openai": "openai", "azure": "azure_openai",
    "gemini": "gemini", "deepseek": "deepseek", "dashscope": "qwen",
    "groq": "groq", "cerebras": "cerebras", "openrouter": "openrouter",
    "mistral": "mistral", "minimax": "minimax", "zai": "glm",
}
_TEXT_MODES = ("chat", "responses", "completion")
# Z.AI publishes its "-flash" models as free. Elsewhere a zero in the catalogue
# means "price not published", so it must not turn into a free call.
_ZERO_IS_FREE = ("glm", "openrouter")

_LOCK = threading.Lock()            # guards _DATA
_REFRESH_LOCK = threading.Lock()    # one download at a time
_DATA = None
_LAST_TRY = 0.0


def _path():
    import platform_caps
    return os.path.join(platform_caps.app_data_dir(), "ai_prices.json")


def _empty():
    return {"checked": 0, "etag": "", "prices": {}, "changes": []}


def _valid_store(d):
    return (isinstance(d, dict) and isinstance(d.get("prices"), dict)
            and all(isinstance(v, dict) for v in d["prices"].values())
            and isinstance(d.get("changes"), list))


def _data():
    global _DATA
    with _LOCK:
        if _DATA is None:
            try:
                with open(_path(), "r", encoding="utf-8") as f:
                    d = json.load(f)
                _DATA = {**_empty(), **d} if _valid_store(d) else _empty()
            except Exception:
                _DATA = _empty()
        return _DATA


def _save(d):
    """Replace the file in one step, so a crash can't leave half a file."""
    p = _path()
    tmp = p + ".tmp"
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, p)
    except Exception:
        pass


def _rate(cost_in, cost_out):
    """[in, out] in USD per 1M tokens, or None when either isn't a sane price."""
    out = []
    for v in (cost_in, cost_out):
        if v is None or isinstance(v, bool):
            return None
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(v) or v < 0 or v > _MAX_USD_PER_TOKEN:
            return None
        out.append(round(v * 1_000_000, 6))
    return out


def parse_litellm(raw):
    """{provider: {model: [in, out]}} from LiteLLM's catalogue."""
    found = {}
    for key, e in (raw.items() if isinstance(raw, dict) else ()):
        if not isinstance(e, dict) or e.get("mode") not in _TEXT_MODES:
            continue
        source = e.get("litellm_provider")
        provider = _LITELLM_PROVIDERS.get(source) if isinstance(source, str) else None
        if not provider:
            continue
        cost = e
        tiers = e.get("tiered_pricing")
        if e.get("input_cost_per_token") is None and isinstance(tiers, list) and tiers:
            # Price by prompt size (Qwen). Usage rows are sums of calls, so use
            # the first tier, like the standard rate of the other providers.
            cost = tiers[0] if isinstance(tiers[0], dict) else {}
        rate = _rate(cost.get("input_cost_per_token"), cost.get("output_cost_per_token"))
        if not rate or (rate == [0, 0] and provider not in _ZERO_IS_FREE):
            continue
        name = str(key)
        if name.startswith(source + "/"):
            name = name[len(source) + 1:]
        found.setdefault(provider, {})[name.lower()] = rate
    return found


def parse_openrouter(raw):
    """{model: [in, out]} from OpenRouter's list (USD per token, as strings).
    A negative price marks a router whose price depends on the model it picks."""
    found = {}
    for m in (raw.get("data") if isinstance(raw, dict) else None) or ():
        p = m.get("pricing") if isinstance(m, dict) else None
        rate = _rate(p.get("prompt"), p.get("completion")) if isinstance(p, dict) else None
        if rate and m.get("id"):
            found[str(m["id"]).lower()] = rate
    return found


def _download(url, etag=""):
    """(parsed JSON or None when unchanged, etag). Raises on any failure."""
    import requests
    with requests.get(url, headers={"If-None-Match": etag} if etag else {},
                      timeout=(6, 30), stream=True) as r:
        if r.status_code == 304:
            return None, etag
        r.raise_for_status()
        body = bytearray()
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > _MAX_BYTES:
                raise ValueError("price list too large")
        return json.loads(bytes(body)), r.headers.get("ETag") or ""


def _merge(old, fresh, builtin, today):
    """A new store: `old` with the `fresh` prices, remembering changed ones."""
    prices = {p: dict(t) for p, t in old["prices"].items()}
    changes = list(old["changes"])
    for provider, table in fresh.items():
        shipped = {k.lower(): [v["in"], v["out"]]
                   for k, v in (builtin.get(provider) or {}).items()}
        mine = prices.setdefault(provider, {})
        for model, rate in table.items():
            before = mine.get(model) or shipped.get(model)
            if before and list(before) != list(rate):
                changes.append({"p": provider, "m": model, "until": today,
                                "in": before[0], "out": before[1]})
            mine[model] = rate
    return {**old, "prices": prices, "changes": changes}


def refresh(builtin=None, max_age=DAY):
    """Download the prices if the last check is older than max_age seconds.
    Returns True when a price was added or changed. Never raises. Blocks on the
    network, so call it off the UI thread."""
    global _DATA, _LAST_TRY
    with _REFRESH_LOCK:
        old = _data()
        now = time.time()
        if 0 <= now - (old.get("checked") or 0) < max_age:
            return False
        if 0 <= now - _LAST_TRY < _RETRY_AFTER_FAILURE:
            return False
        _LAST_TRY = now
        fresh, etag, ok = {}, old.get("etag") or "", False
        try:
            raw, new_etag = _download(LITELLM_URL, etag)
            if raw is None:
                ok = True
            else:
                parsed = parse_litellm(raw)
                if sum(len(t) for t in parsed.values()) >= _MIN_MODELS:
                    fresh, etag, ok = parsed, new_etag, True
        except Exception:
            pass
        try:
            routed = parse_openrouter(_download(OPENROUTER_URL)[0])
            if routed:
                fresh.setdefault("openrouter", {}).update(routed)
        except Exception:
            pass    # LiteLLM's few OpenRouter rows still apply
        if not ok and not fresh:
            return False
        today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
        new = _merge(old, fresh, builtin or {}, today)
        if ok:
            new["checked"], new["etag"] = now, etag
        changed = new["prices"] != old["prices"]
        with _LOCK:
            _DATA = new
        _save(new)
        return changed


def refresh_in_background(builtin=None):
    threading.Thread(target=refresh, args=(builtin,), daemon=True).start()


def lookup(provider, model, day=None):
    """{"in", "out"} per 1M tokens for a model on a day (YYYY-MM-DD, UTC; None
    means today), or None when no source has listed it."""
    d = _data()
    model = str(model or "").lower()
    rate = (d["prices"].get(provider) or {}).get(model)
    if not rate:
        return None
    if day:
        # Oldest first: the first price that was still valid on that day.
        for c in d["changes"]:
            if c.get("p") == provider and c.get("m") == model and day < c.get("until", ""):
                return {"in": c["in"], "out": c["out"]}
    return {"in": rate[0], "out": rate[1]}


def last_checked():
    """Local date of the last successful check (YYYY-MM-DD), or ""."""
    ts = _data().get("checked") or 0
    return datetime.date.fromtimestamp(ts).isoformat() if ts else ""
