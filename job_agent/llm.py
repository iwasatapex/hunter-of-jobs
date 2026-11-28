"""One call in, validated JSON out. Backend is chosen in config.yaml under `llm:`.

- provider: ollama  -> a local model through Ollama (default; free, private, slower)
- provider: claude  -> the Claude API (needs ANTHROPIC_API_KEY)
- provider: openrouter -> a cloud model through OpenRouter (needs OPENROUTER_API_KEY). When
  OpenRouter stops answering (daily free limit, no credit, rate limit, outage), the rest of the
  run uses the local Ollama model instead.

Both backends enforce the JSON schema during decoding, so callers always get the shape they asked for.
"""

import json
import os
import re
import time

import requests

from . import ui

CLAUDE_MODEL = "claude-opus-5-5"

_settings = {
    "provider": "ollama",
    # Defaults picked by testing on real jobs (2026-11-28). ornith scores, tailors and fact-checks:
    # Spark copied the resume unchanged when tailoring and scored the same job 78 then 62; glm was
    # faster but wrote generic emails with errors. Spark only reads alert emails: dozens per run,
    # simple extraction, and the LinkedIn page fetch corrects any title it misreads.
    "model": "ornith:35b",
    "email_model": "hf.co/XHToken/Spark-X2.6-4B-GGUF:Q8_0",   # reads alert emails; "" = same as model
    "ollama_url": "http://localhost:11434",
    "openrouter_model": "openrouter/free",  # OpenRouter picks a free model per request
    "num_ctx": 16384,
    "think": False,
}
_claude_client = None
_cloud_down: str | None = None  # why OpenRouter stopped answering in this run; local model from then on


class LLMError(RuntimeError):
    pass


def configure(cfg) -> None:
    for key in _settings:
        value = cfg.get(f"llm.{key}")
        if value is not None:
            _settings[key] = value


def max_posting_chars() -> int:
    """How much of a job posting to send. Local models get less, to fit num_ctx and keep runs fast."""
    if _settings["provider"] == "claude" or (_settings["provider"] == "openrouter" and not _cloud_down):
        return 40000
    return min(24000, int(_settings["num_ctx"]) * 3 // 2)


def email_model() -> str | None:
    """The Ollama model that reads alert emails, when it differs from the main one."""
    if _settings["provider"] == "claude":
        return None
    name = str(_settings.get("email_model") or "").strip()
    if _settings["provider"] == "openrouter":  # alert emails stay local: they'd use up the daily cloud limit
        return name or str(_settings["model"])
    return name if name and name != _settings["model"] else None


def describe() -> str:
    if _settings["provider"] == "claude":
        return CLAUDE_MODEL
    em = email_model()
    if _settings["provider"] == "openrouter":
        return (f"{_settings['openrouter_model']} (OpenRouter), then {_settings['model']} (Ollama) if it stops"
                + (f", emails read by {em}" if em else ""))
    return f"{_settings['model']} (Ollama)" + (f", emails read by {em}" if em else "")


def ask_json(system: str, user: str, schema: dict, *, effort: str = "medium",
             max_tokens: int = 16000, label: str = "", model: str | None = None) -> dict:
    """`model` overrides the Ollama model for this call (ignored for Claude)."""
    if _settings["provider"] == "claude":
        return _ask_claude(system, user, schema, effort, max_tokens)
    if _settings["provider"] == "openrouter" and not model and not _cloud_down:
        try:
            return _ask_openrouter(system, user, schema, label)
        except CloudDown as e:
            _switch_to_local(str(e))
        except LLMError as e:  # a bad answer from the cloud model: redo just this call locally
            ui.warn(f"  ☁ {e}; redoing this step with the local model")
    return _ask_ollama(system, user, schema, label, model or _settings["model"])


# ---------------------------------------------------------------- Ollama

_loaded: str | None = None  # the Ollama model this process used last


def _ours() -> set[str]:
    """Models this tool is set up to use. Only these are ever unloaded, never other apps' models."""
    return {str(_settings[k]) for k in ("model", "email_model") if _settings.get(k)}


def _unload(name: str) -> None:
    try:
        requests.post(_settings["ollama_url"].rstrip("/") + "/api/generate",
                      json={"model": name, "keep_alive": 0}, timeout=30)
    except requests.RequestException:
        pass  # best effort; Ollama may still fit both


def _unload_previous(model: str) -> None:
    """Switching models: unload the other one first. Two at once ran the 6 GB GPU out of memory.
    On the first call, also unload one of ours left loaded by an earlier run."""
    global _loaded
    if _loaded is None:
        try:
            r = requests.get(_settings["ollama_url"].rstrip("/") + "/api/ps", timeout=5)
            stale = [m["name"] for m in r.json().get("models", []) if m["name"] in _ours() - {model}]
        except (requests.RequestException, ValueError):
            stale = []
    else:
        stale = [_loaded] if _loaded != model else []
    for name in stale:
        _unload(name)
    _loaded = model


def release() -> None:
    """Free the model's memory now instead of 30 minutes later. For unattended runs."""
    global _loaded
    if _loaded and _settings["provider"] != "claude":
        _unload(_loaded)
    _loaded = None


def _ask_ollama(system: str, user: str, schema: dict, label: str = "", model: str = "") -> dict:
    model = model or _settings["model"]
    _unload_previous(model)
    url = _settings["ollama_url"].rstrip("/") + "/api/chat"
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "format": schema,                  # constrained decoding to the JSON schema
        "stream": True,                    # stream so --live can show tokens as they're written
        "think": bool(_settings["think"]),
        "keep_alive": "30m",               # keep the model loaded between jobs
        "options": {"num_ctx": int(_settings["num_ctx"]), "temperature": 0.2},
    }
    started = time.time()
    try:
        r = requests.post(url, json=body, timeout=(10, 1800), stream=True)
    except requests.ConnectionError as e:
        raise SystemExit(f"Can't reach Ollama at {_settings['ollama_url']}. Start it with `ollama serve`.") from e
    except requests.Timeout as e:
        raise LLMError("Ollama took longer than 30 minutes on one request.") from e
    if r.status_code == 404:
        raise SystemExit(f"Ollama has no model '{model}'. Check `ollama list`.")
    if r.status_code != 200:
        raise LLMError(f"Ollama error {r.status_code}: {r.text[:300]}")

    parts, data = [], {}
    ui.stream_start(f"{label} · {model}" if label else model)
    try:
        # Closing the response (finally, below) on Ctrl+C tells Ollama to stop generating.
        for line in r.iter_lines():
            if not line:
                continue
            data = json.loads(line)
            if data.get("error"):
                raise LLMError(f"Ollama error: {data['error']}")
            piece = (data.get("message") or {}).get("content", "")
            parts.append(piece)
            ui.stream(piece)
            if data.get("done"):
                break
    except requests.RequestException as e:
        raise LLMError(f"Lost connection to Ollama mid-response: {e}") from e
    finally:
        r.close()
        ui.stream_end(time.time() - started, data.get("eval_count"))
    if data.get("done_reason") == "length":
        raise LLMError(f"Ollama output was cut off; raise llm.num_ctx (now {_settings['num_ctx']}).")
    text = "".join(parts)
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"Local model returned invalid JSON: {e}; got {text[:200]!r}") from e


# ---------------------------------------------------------------- OpenRouter

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
RETRIES = 2  # extra tries for a busy model before giving the run to the local one


class CloudDown(LLMError):
    """OpenRouter can't be used for the rest of this run."""


def _switch_to_local(reason: str) -> None:
    global _cloud_down
    _cloud_down = reason
    ui.warn(f"  ☁ OpenRouter stopped: {reason}. Using the local model ({_settings['model']}) for the rest of this run.")


def reset_cloud() -> None:
    """Try OpenRouter again (each run starts with it)."""
    global _cloud_down
    _cloud_down = None


def _json_text(text: str) -> str:
    """Some models wrap JSON in ```json fences even when asked for a schema."""
    m = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.S)
    return m.group(1) if m else text.strip()


def _ask_openrouter(system: str, user: str, schema: dict, label: str = "") -> dict:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise CloudDown("OPENROUTER_API_KEY is not set in .env")
    model = _settings["openrouter_model"]
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "result", "strict": True, "schema": schema}},
        "provider": {"require_parameters": True},  # only providers that enforce the schema
        "temperature": 0.2,
    }
    started = time.time()
    ui.stream_start(f"{label} · {model}" if label else model)
    data = {}
    try:
        for attempt in range(1, RETRIES + 2):
            try:
                r = requests.post(OPENROUTER_URL, json=body, timeout=(15, 600),
                                  headers={"Authorization": f"Bearer {key}", "X-Title": "Hunter of Jobs"})
            except requests.RequestException as e:
                raise CloudDown(f"couldn't reach OpenRouter ({type(e).__name__})") from e
            try:
                data = r.json()
            except ValueError:
                data = {}
            err = data.get("error") or {}
            if r.status_code == 200 and not err:
                break
            code = err.get("code") or r.status_code
            msg = str(err.get("message") or r.text[:200])
            # A busy free model answers 429 / 5xx for a moment: wait and retry. The daily free limit,
            # no credit (402), a bad key (401/403) or an unknown model (404) won't fix themselves.
            daily = "per-day" in msg.lower() or r.headers.get("X-RateLimit-Remaining") == "0"
            transient = (code == 429 and not daily) or (isinstance(code, int) and code >= 500)
            if transient and attempt <= RETRIES:
                wait = r.headers.get("Retry-After", "")
                time.sleep(min(float(wait) if wait.replace(".", "", 1).isdigit() else 8.0 * attempt, 30.0))
                continue
            if code in (401, 402, 403, 404, 408, 429) or (isinstance(code, int) and code >= 500):
                raise CloudDown(("daily free limit reached" if daily else f"HTTP {code}") + f": {msg[:160]}")
            raise LLMError(f"OpenRouter error {code}: {msg[:200]}")
        choice = (data.get("choices") or [{}])[0]
        text = ((choice.get("message") or {}).get("content") or "")
        ui.stream(text)
        if data.get("model") and data["model"] != model:  # a router (openrouter/free) chose this one
            ui.stream(f"\n[answered by {data['model']}]")
    finally:
        ui.stream_end(time.time() - started, (data.get("usage") or {}).get("completion_tokens"))
    if choice.get("finish_reason") == "length":
        raise LLMError("OpenRouter output was cut off")
    try:
        result = json.loads(_json_text(text))
    except json.JSONDecodeError as e:
        raise LLMError(f"OpenRouter model returned invalid JSON: {e}") from e
    # Some free models ignore the schema; a missing field would otherwise crash the step as a KeyError.
    missing = [k for k in schema.get("required", []) if not isinstance(result, dict) or k not in result]
    if missing:
        raise LLMError(f"OpenRouter model's answer is missing {', '.join(missing)}")
    return result


# ---------------------------------------------------------------- Claude

def _ask_claude(system: str, user: str, schema: dict, effort: str, max_tokens: int) -> dict:
    import anthropic

    global _claude_client
    if _claude_client is None:
        _claude_client = anthropic.Anthropic(max_retries=4)
    try:
        resp = _claude_client.beta.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=max_tokens,
            # If a safety classifier declines, retry server-side on a suitable fallback model.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            # Cacheable: carries the base resume, identical across every job in a run.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": user}],
        )
    except anthropic.AuthenticationError as e:
        raise SystemExit("Claude API auth failed: set ANTHROPIC_API_KEY in .env.") from e
    except anthropic.APIStatusError as e:
        raise LLMError(f"Claude API error {e.status_code}: {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise LLMError(f"Could not reach the Claude API: {e}") from e

    if resp.stop_reason == "refusal":
        raise LLMError("Claude declined this request.")
    if resp.stop_reason == "max_tokens":
        raise LLMError("Response was cut off (max_tokens).")
    text = "".join(b.text for b in resp.content if b.type == "text")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise LLMError(f"Claude returned invalid JSON: {e}") from e
