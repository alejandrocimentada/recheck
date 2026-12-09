"""Model calls: JSON output validated with pydantic, capped concurrency, backoff, fallback chain, ledger.

Providers:
- anthropic (default, decided 8 Dec): real Anthropic Messages API (ANTHROPIC_API_KEY), claude-sonnet-5-5;
  structured output via output_config.format (JSON schema).
- gemini (supported alternative, GEMINI_API_KEY): tier chains from config.MODEL_CHAINS.
- claude-cli (DEV ONLY, model comparison at $0): Claude Code headless on the developer's subscription.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Type

from pydantic import BaseModel, ValidationError

from . import config
from .ledger import Ledger

_client = None
_sem: asyncio.Semaphore | None = None
_exhausted: set[str] = set()   # models whose DAILY quota is used up: skipped for the rest of the run


class LLMError(RuntimeError):
    pass


def _get_client():
    global _client
    if _client is None:
        from google import genai
        key = os.environ.get(config.API_KEY_ENV)
        if not key:
            raise LLMError(f"Environment variable {config.API_KEY_ENV} is not set")
        _client = genai.Client(api_key=key)
    return _client


def _get_sem() -> asyncio.Semaphore:
    global _sem
    if _sem is None:
        _sem = asyncio.Semaphore(config.MAX_CONCURRENCY)
    return _sem


def _retry_delay(err: str, attempt: int) -> float:
    m = re.search(r"retry in ([\d.]+)s|'retryDelay': '(\d+)s'", err)
    if m:
        return min(float(m.group(1) or m.group(2)) + 1.0, 60.0)
    return min(config.BACKOFF_BASE_S * (2 ** attempt), config.BACKOFF_MAX_S) + random.uniform(0, 2)


def _is_retryable(err: str) -> bool:
    return any(code in err for code in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "500", "INTERNAL", "DEADLINE"))


def _extract_json(text: str) -> Any:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    return json.loads(text)


async def call_json(
    prompt: str,
    schema: Type[BaseModel],
    *,
    step: str,
    ledger: Ledger,
    images: list[bytes] | None = None,
    tier: str = "main",
    temperature: float = 0.0,
) -> BaseModel:
    """Call the model and return a validated pydantic object. One repair retry on bad JSON."""
    js = schema.model_json_schema()
    msgs = [prompt]
    last_err = ""
    for repair in range(2):
        text = await _generate(msgs, js, images or [], step=step, ledger=ledger, tier=tier,
                               temperature=temperature, bypass_cache=repair > 0)
        try:
            return schema.model_validate(_extract_json(text))
        except (ValidationError, json.JSONDecodeError, TypeError) as e:
            last_err = str(e)[:500]
            msgs = msgs + [f"Your previous answer was not valid JSON for the schema. Error: {last_err}. "
                           "Answer again with valid JSON only."]
    raise LLMError(f"{step}: invalid JSON after repair: {last_err}")


def _cache_key(msgs, js, images, tier) -> str:
    h = hashlib.sha256()
    who = config.MODEL_CHAINS[tier][0] if config.PROVIDER == "gemini" else config.CLAUDE_CHAINS[tier]
    h.update(f"{config.PROVIDER}|{tier}|{who}".encode())
    h.update(json.dumps(js, sort_keys=True).encode())
    for m in msgs:
        h.update(m.encode("utf-8"))
    for img in images:
        h.update(img)
    return h.hexdigest()


async def _generate(msgs, js, images, *, step, ledger, tier, temperature, bypass_cache=False) -> str:
    cache_file = None
    if config.DEV_CACHE and not bypass_cache:
        cache_file = Path(config.DEV_CACHE_DIR) / f"{_cache_key(msgs, js, images, tier)}.json"
        if cache_file.exists():
            ledger.add_cache_hit(step)
            return json.loads(cache_file.read_text(encoding="utf-8"))["text"]
        if config.DEV_CACHE_ONLY:
            raise LLMError(f"{step}: no cached answer and AUDITOR_DEV_CACHE_ONLY=1 (no new model calls)")
    async with _get_sem():
        if config.PROVIDER == "anthropic":
            text = await _anthropic(msgs, js, images, step=step, ledger=ledger, tier=tier, temperature=temperature)
        elif config.PROVIDER == "claude-cli":
            text = await _claude_cli(msgs, js, images, step=step, ledger=ledger, tier=tier)
        elif config.PROVIDER != "gemini":
            raise LLMError(f"unknown provider '{config.PROVIDER}' (anthropic, gemini, claude-cli)")
        else:
            text = await _gemini(msgs, js, images, step=step, ledger=ledger, tier=tier, temperature=temperature)
    if cache_file is not None:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps({"step": step, "text": text}), encoding="utf-8")
    return text


async def _gemini(msgs, js, images, *, step, ledger, tier, temperature) -> str:
    from google.genai import types
    client = _get_client()
    chain = config.MODEL_CHAINS[tier]
    contents: list = list(msgs) + [types.Part.from_bytes(data=i, mime_type="image/png") for i in images]
    cfg = types.GenerateContentConfig(temperature=temperature, response_mime_type="application/json",
                                      response_json_schema=js)
    timeouts = 0
    for attempt in range(config.MAX_RETRIES + 1):
        model = chain[0] if attempt < config.PRIMARY_ATTEMPTS else chain[1]
        if model in _exhausted:
            model = chain[1] if model == chain[0] else chain[0]
        if model in _exhausted:
            raise LLMError(f"{step}: daily quota exhausted for {chain[0]} and {chain[1]} "
                           "(free tier); rerun after the quota resets or use a paid key")
        t0 = time.time()
        try:
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(model=model, contents=contents, config=cfg),
                timeout=config.call_timeout(step))
            u = resp.usage_metadata
            ledger.add_call(step, tokens_in=(u.prompt_token_count or 0) if u else 0,
                            tokens_out=((u.candidates_token_count or 0) + (u.thoughts_token_count or 0)) if u else 0,
                            seconds=time.time() - t0, model=model)
            return resp.text or ""
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}" if str(e) else f"{type(e).__name__} after {config.call_timeout(step)}s"
            # quota errors are kept whole: the quota metric (per day / per minute, requests / tokens) is near the end
            ledger.add_retry(step, f"[{model}] {err[:2000] if '429' in err else err[:200]}")
            if "PerDay" in err:          # daily quota: retrying today is useless
                _exhausted.add(model)
                continue
            if isinstance(e, asyncio.TimeoutError):
                timeouts += 1
                if timeouts > config.TIMEOUT_RETRIES:
                    raise LLMError(f"{step}: {err[:300]} (cut {timeouts} times; not retried again)") from e
            if attempt < config.MAX_RETRIES and (_is_retryable(err) or isinstance(e, asyncio.TimeoutError)):
                if not isinstance(e, asyncio.TimeoutError):
                    await asyncio.sleep(_retry_delay(err, attempt))
                continue
            raise LLMError(f"{step}: {err[:300]}") from e
    raise LLMError(f"{step}: retries exhausted")


# ---------------------------------------------------------------- Claude (shared)
SYSTEM_PROMPT = ("You are a careful auditor of scientific papers. Follow the instructions in the user message exactly, "
                 "use only the material it contains, and answer only with the requested JSON structure.")
TOOL_NAME = "submit_answer"


_UNSUPPORTED = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
                "minLength", "maxLength", "minItems", "maxItems", "uniqueItems", "pattern"}


def strict_schema(js):
    """Our pydantic schema in the form structured outputs accept: every object closed
    (additionalProperties false); numeric/string/array constraints dropped (pydantic still validates them after)."""
    if isinstance(js, list):
        return [strict_schema(x) for x in js]
    if not isinstance(js, dict):
        return js
    out = {k: strict_schema(v) for k, v in js.items() if k not in _UNSUPPORTED}
    if out.get("type") == "object" or "properties" in out:
        out["additionalProperties"] = False
    return out


def build_anthropic_request(msgs: list[str], js: dict, images: list[bytes], model: str,
                            max_tokens: int = config.CLAUDE_MAX_TOKENS, temperature: float | None = None) -> dict:
    """Messages API request. Structured output via output_config.format (JSON schema); no tools, no
    tool_choice (forced tool use is rejected by current models). temperature only when given (some models reject it)."""
    content: list[dict] = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                                         "data": base64.b64encode(i).decode()}} for i in images]
    content += [{"type": "text", "text": m} for m in msgs]
    req = {
        "model": model,
        "max_tokens": max_tokens,
        "system": SYSTEM_PROMPT,
        "output_config": {"format": {"type": "json_schema", "schema": strict_schema(js)}},
        "messages": [{"role": "user", "content": content}],
    }
    if temperature is not None:
        req["temperature"] = temperature
    return req


_NO_TEMPERATURE: set[str] = set()   # models that answered 400 to a temperature: sent without it from then on
# Claude 5-generation models reject non-default sampling parameters (400): never sent to them.
_NO_SAMPLING_MODEL = re.compile(r"claude-(?:opus|sonnet|haiku|fable|mythos)-5", re.I)


def _is_timeout(e: BaseException) -> bool:
    import socket
    return isinstance(e, (TimeoutError, socket.timeout)) or isinstance(getattr(e, "reason", None), (TimeoutError, socket.timeout))


def temperature_rejected(code: int, detail: str) -> bool:
    return code == 400 and "temperature" in (detail or "").lower()


def parse_anthropic_response(resp: dict) -> tuple[str, int, int]:
    """Returns (json text, tokens_in, tokens_out). The answer is the text block (valid JSON under output_config)."""
    stop = resp.get("stop_reason")
    if stop in ("refusal", "max_tokens"):
        raise LLMError(f"response stopped early (stop_reason={stop})")
    text = "".join(b.get("text", "") for b in resp.get("content", []) if b.get("type") == "text").strip()
    if not text:
        raise LLMError(f"no text block in response (stop_reason={stop})")
    u = resp.get("usage") or {}
    tin = (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
    return text, tin, u.get("output_tokens") or 0


# ---------------------------------------------------------------- spending stop (Anthropic provider)
class SpendCapReached(LLMError):
    pass


_reserved = 0.0   # worst-case cost of calls in flight (check + reserve has no await between: atomic in asyncio)


def _spend_load() -> dict:
    p = Path(config.SPEND_LOG)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"calls": []}


def spend_total(log: dict) -> float:
    """Real billed cost where known, else the logged upper-bound estimate."""
    return sum(c["real_cost_usd"] if c.get("real_cost_usd") is not None else c["estimated_cost_usd"] for c in log["calls"])


def worst_case_cost(body: bytes, max_tokens: int) -> float:
    """Upper bound for one call: every request byte counted as a token (tokens are always fewer), full max_tokens out."""
    pin, pout = float(config.CLAUDE_PRICE_IN_PER_M), float(config.CLAUDE_PRICE_OUT_PER_M)
    return len(body) / 1e6 * pin + max_tokens / 1e6 * pout


def _spend_check(body: bytes, model: str, step: str) -> float:
    """Returns the amount reserved for this call (release it with _spend_release)."""
    global _reserved
    if not config.SPEND_CAP_USD:
        return 0.0
    if not (config.CLAUDE_PRICE_IN_PER_M and config.CLAUDE_PRICE_OUT_PER_M):
        raise SpendCapReached("a spend cap is set but AUDITOR_CLAUDE_PRICE_IN/OUT are not: refusing to call")
    cap = float(config.SPEND_CAP_USD)
    spent = spend_total(_spend_load())
    worst = worst_case_cost(body, config.CLAUDE_MAX_TOKENS)
    if spent + _reserved + worst > cap:
        raise SpendCapReached(f"{step}: spending stop: spent ${spent:.4f} + in flight ${_reserved:.4f} + worst case "
                              f"${worst:.4f} for this call would exceed the ${cap:.2f} cap; no call made")
    _reserved += worst
    return worst


def _spend_release(amount: float) -> None:
    global _reserved
    _reserved = max(0.0, _reserved - amount)


def _spend_record(resp: dict, model: str, step: str, tin: int, tout: int) -> float | None:
    if not config.SPEND_CAP_USD:
        return None
    est = tin / 1e6 * float(config.CLAUDE_PRICE_IN_PER_M) + tout / 1e6 * float(config.CLAUDE_PRICE_OUT_PER_M)
    _spend_log_append({"id": resp.get("id"), "model": model, "step": step, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                       "tokens_in": tin, "tokens_out": tout, "estimated_cost_usd": round(est, 6), "real_cost_usd": None})
    return est


def _spend_log_append(entry: dict) -> None:
    log = _spend_load()
    log["calls"].append(entry)
    p = Path(config.SPEND_LOG)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(log, indent=1), encoding="utf-8")


async def _anthropic(msgs, js, images, *, step, ledger, tier, temperature=0.0) -> str:
    key = os.environ.get(config.ANTHROPIC_API_KEY_ENV)
    if not key:
        raise LLMError(f"Environment variable {config.ANTHROPIC_API_KEY_ENV} is not set")
    ledger.set_provider("anthropic")
    model = config.CLAUDE_CHAINS[tier]
    def make_body():
        temp = None if model in _NO_TEMPERATURE or _NO_SAMPLING_MODEL.search(model) else temperature
        return json.dumps(build_anthropic_request(msgs, js, images, model, temperature=temp)).encode()
    body = make_body()

    def post():
        req = urllib.request.Request(config.ANTHROPIC_URL, data=body, headers={
            "x-api-key": key, "anthropic-version": config.ANTHROPIC_VERSION, "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=config.call_timeout(step)) as r:
            return json.loads(r.read())
    timeouts = 0
    for attempt in range(config.MAX_RETRIES + 1):
        t0 = time.time()
        held = _spend_check(body, model, step)          # hard stop BEFORE any request leaves (every attempt)
        try:
            resp = await asyncio.to_thread(post)
        except urllib.error.HTTPError as e:
            _spend_release(held)
            detail = e.read().decode("utf-8", "replace")[:300]
            ledger.add_retry(step, f"[{model}] HTTP {e.code}: {detail}")
            if temperature_rejected(e.code, detail) and model not in _NO_TEMPERATURE:
                _NO_TEMPERATURE.add(model)          # a rejected request is not billed; resend at the model's default
                body = make_body()
                continue
            if e.code in (429, 500, 502, 503, 504, 529) and attempt < config.MAX_RETRIES:
                ra = e.headers.get("retry-after")
                await asyncio.sleep(min(float(ra), 60.0) if ra and ra.replace(".", "").isdigit()
                                    else _retry_delay("", attempt))
                continue
            raise LLMError(f"{step}: Anthropic HTTP {e.code}: {detail}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            # The request may have reached the server and be billed: count its worst case as spent.
            _spend_log_append({"id": None, "model": model, "step": step, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                               "estimated_cost_usd": round(held, 6), "real_cost_usd": None,
                               "note": f"no response ({type(e).__name__}); worst case assumed"}) if held else None
            _spend_release(held)
            ledger.add_retry(step, f"[{model}] {type(e).__name__}: {e}")
            if _is_timeout(e):
                timeouts += 1
                if timeouts > config.TIMEOUT_RETRIES:     # a cut call is probably billed: do not keep paying for it
                    raise LLMError(f"{step}: Anthropic call cut after {config.call_timeout(step)}s, {timeouts} times; "
                                   "not retried again") from e
            if attempt < config.MAX_RETRIES:
                await asyncio.sleep(_retry_delay("", attempt))
                continue
            raise LLMError(f"{step}: Anthropic: {e}") from e
        try:
            text, tin, tout = parse_anthropic_response(resp)
        finally:
            u = resp.get("usage") or {}
            est = _spend_record(resp, model, step, (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
                                + (u.get("cache_read_input_tokens") or 0), u.get("output_tokens") or 0)
            _spend_release(held)
        ledger.add_call(step, tokens_in=tin, tokens_out=tout, seconds=time.time() - t0, model=model, cost_usd=est)
        return text
    raise LLMError(f"{step}: retries exhausted")


# ---------------------------------------------------------------- Claude Code headless (DEV ONLY)
def claude_cli_command(js: dict, model: str, exe: str = "claude") -> list[str]:
    """As close to the raw API as Claude Code allows: our system prompt, no tools (only the structured-output one
    Claude Code adds for --json-schema), no settings/hooks/MCP/skills/commands, sessions not saved."""
    return [exe, "-p", "--output-format", "stream-json", "--verbose", "--input-format", "stream-json",
            "--system-prompt", SYSTEM_PROMPT, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
            "--disable-slash-commands", "--no-session-persistence", "--model", model,
            "--json-schema", json.dumps(js, separators=(",", ":"))]


def claude_cli_env() -> dict:
    """Child env without Claude Code / Anthropic variables (so it uses the subscription login, not a key or a parent session)."""
    return {k: v for k, v in os.environ.items()
            if not (k.startswith("CLAUDE_CODE_") or k.startswith("ANTHROPIC_") or k in ("CLAUDECODE", "CLAUDE_CODE"))}


def parse_claude_cli_output(stdout: str) -> dict:
    result = None
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("{") and '"type":"result"' in line.replace(" ", ""):
            try:
                result = json.loads(line)
            except json.JSONDecodeError:
                continue
    if result is None:
        raise LLMError(f"claude-cli: no result event in output: {stdout[-300:]!r}")
    if result.get("is_error") or result.get("subtype") != "success":
        raise LLMError(f"claude-cli: {result.get('subtype')}: {str(result.get('result'))[:300]}")
    return result


async def _claude_cli(msgs, js, images, *, step, ledger, tier) -> str:
    exe = shutil.which("claude")
    if not exe:
        raise LLMError("claude-cli provider: the 'claude' command was not found on PATH")
    ledger.set_provider("claude-cli")
    model = config.CLAUDE_CHAINS[tier]
    ledger.mark_dev_provider(f"claude-cli:{model}")
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                            "data": base64.b64encode(i).decode()}} for i in images]
    content += [{"type": "text", "text": m} for m in msgs]
    stdin = json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n"
    workdir = Path(tempfile.gettempdir()) / "recheck_claude_cli"     # scratch folder: no project files, no CLAUDE.md
    workdir.mkdir(exist_ok=True)
    cmd = claude_cli_command(js, model, exe)

    def run():
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              cwd=workdir, env=claude_cli_env(), timeout=config.CLAUDE_CLI_TIMEOUT_S)
    for attempt in range(2):
        t0 = time.time()
        try:
            r = await asyncio.to_thread(run)
            res = parse_claude_cli_output(r.stdout)
        except (subprocess.TimeoutExpired, LLMError) as e:
            err = f"{type(e).__name__}: {str(e)[:250]}"
            ledger.add_retry(step, f"[claude-cli:{model}] {err}")
            if attempt == 0 and "limit" not in err.lower():
                continue
            raise LLMError(f"{step}: {err}") from e
        u = res.get("usage") or {}
        tin = (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
        ledger.add_call(step, tokens_in=tin, tokens_out=u.get("output_tokens") or 0, seconds=time.time() - t0,
                        model=f"claude-cli:{model}", cost_usd=res.get("total_cost_usd"))
        out = res.get("structured_output")
        return json.dumps(out) if out is not None else (res.get("result") or "")
    raise LLMError(f"{step}: claude-cli failed")
