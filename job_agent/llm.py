"""One call in, validated JSON out. Backend is chosen in config.yaml under `llm:`.

- provider: ollama  -> a local model through Ollama (default; free, private, slower)
- provider: claude  -> the Claude API (needs ANTHROPIC_API_KEY)

Both backends enforce the JSON schema during decoding, so callers always get the shape they asked for.
"""

import json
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
    "num_ctx": 16384,
    "think": False,
}
_claude_client = None


class LLMError(RuntimeError):
    pass


def configure(cfg) -> None:
    for key in _settings:
        value = cfg.get(f"llm.{key}")
        if value is not None:
            _settings[key] = value


def max_posting_chars() -> int:
    """How much of a job posting to send. Local models get less, to fit num_ctx and keep runs fast."""
    return 40000 if _settings["provider"] == "claude" else min(24000, int(_settings["num_ctx"]) * 3 // 2)


def email_model() -> str | None:
    """The Ollama model that reads alert emails, when it differs from the main one."""
    if _settings["provider"] == "claude":
        return None
    name = str(_settings.get("email_model") or "").strip()
    return name if name and name != _settings["model"] else None


def describe() -> str:
    if _settings["provider"] == "claude":
        return CLAUDE_MODEL
    em = email_model()
    return f"{_settings['model']} (Ollama)" + (f", emails read by {em}" if em else "")


def ask_json(system: str, user: str, schema: dict, *, effort: str = "medium",
             max_tokens: int = 16000, label: str = "", model: str | None = None) -> dict:
    """`model` overrides the Ollama model for this call (ignored for Claude)."""
    if _settings["provider"] == "claude":
        return _ask_claude(system, user, schema, effort, max_tokens)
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
