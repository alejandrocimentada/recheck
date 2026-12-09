"""Provider request building and response parsing (no network, no subprocess)."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from auditor import llm  # noqa: E402
from auditor.ledger import Ledger  # noqa: E402
from auditor.schemas import ClaimsOut  # noqa: E402

JS = ClaimsOut.model_json_schema()


def _objects(js):
    if isinstance(js, dict):
        if js.get("type") == "object" or "properties" in js:
            yield js
        for v in js.values():
            yield from _objects(v)
    elif isinstance(js, list):
        for v in js:
            yield from _objects(v)


def test_anthropic_request_uses_structured_output_not_forced_tool():
    req = llm.build_anthropic_request(["PROMPT", "REPAIR"], JS, [bytes([0x89]) + b"PNG"], "claude-test", max_tokens=1000)
    assert req["model"] == "claude-test" and req["max_tokens"] == 1000
    assert req["system"] == llm.SYSTEM_PROMPT
    assert "tools" not in req and "tool_choice" not in req and "temperature" not in req
    fmt = req["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    objs = list(_objects(fmt["schema"]))
    assert objs and all(o["additionalProperties"] is False for o in objs)
    assert not any(k in json.dumps(fmt["schema"]) for k in ('"maxItems"', '"minimum"', '"maxLength"'))
    content = req["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["media_type"] == "image/png"
    assert [c["text"] for c in content[1:]] == ["PROMPT", "REPAIR"]
    json.dumps(req)   # serialisable


def test_strict_schema_closes_objects_and_drops_constraints():
    s = llm.strict_schema({"type": "object", "properties": {"a": {"type": "array", "maxItems": 3,
                           "items": {"type": "object", "properties": {"n": {"type": "integer", "minimum": 0}}}}}})
    assert s["additionalProperties"] is False and "maxItems" not in s["properties"]["a"]
    assert s["properties"]["a"]["items"]["additionalProperties"] is False
    assert "minimum" not in s["properties"]["a"]["items"]["properties"]["n"]


def test_anthropic_response_parsing():
    resp = {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": '{"title": "T", "claims": []}'}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 7}}
    text, tin, tout = llm.parse_anthropic_response(resp)
    assert json.loads(text) == {"title": "T", "claims": []} and tin == 15 and tout == 7
    for bad in ({"content": [{"type": "text", "text": '{"title"'}], "stop_reason": "max_tokens"},
                {"content": [], "stop_reason": "refusal"}, {"content": [], "stop_reason": "end_turn"}):
        with pytest.raises(llm.LLMError):
            llm.parse_anthropic_response(bad)


def test_claude_cli_command_is_isolated():
    cmd = llm.claude_cli_command(JS, "claude-test")
    i = cmd.index("--tools")
    assert cmd[i + 1] == ""                                  # no tools
    for flag in ("--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands", "-p"):
        assert flag in cmd
    assert cmd[cmd.index("--setting-sources") + 1] == ""     # no user/project settings or hooks
    assert cmd[cmd.index("--system-prompt") + 1] == llm.SYSTEM_PROMPT
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == JS


def test_claude_cli_env_strips_claude_and_anthropic(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("KEEP_ME", "1")
    env = llm.claude_cli_env()
    assert "KEEP_ME" in env and not any(k.startswith(("ANTHROPIC_", "CLAUDE_CODE_")) or k == "CLAUDECODE" for k in env)


def test_claude_cli_output_parsing():
    ok = '{"type":"system","subtype":"init"}\n{"type":"result","subtype":"success","is_error":false,"structured_output":{"a":1},"total_cost_usd":0.01,"usage":{"input_tokens":3,"output_tokens":4}}\n'
    assert llm.parse_claude_cli_output(ok)["structured_output"] == {"a": 1}
    with pytest.raises(llm.LLMError):
        llm.parse_claude_cli_output('{"type":"result","subtype":"error_max_turns","is_error":true,"result":"x"}')
    with pytest.raises(llm.LLMError):
        llm.parse_claude_cli_output("garbage")


def test_ledger_costs_by_provider(monkeypatch):
    lg = Ledger("p")
    lg.set_provider("claude-cli")
    lg.add_call("s", 100, 10, 1.0, model="claude-cli:m", cost_usd=0.02)
    assert lg.cost_usd() == 0.02
    lg = Ledger("p")
    lg.set_provider("anthropic")
    monkeypatch.setattr(llm.config, "CLAUDE_PRICE_IN_PER_M", "")
    lg.add_call("s", 100, 10, 1.0)
    assert lg.cost_usd() is None                             # unknown price: never invent a cost


def test_ledger_provider_from_settings_even_without_calls(monkeypatch):
    monkeypatch.setattr(llm.config, "PROVIDER", "claude-cli")
    d = Ledger("p").to_dict()
    assert d["provider"].startswith("claude-cli") and d["measurement_valid"] is False
    monkeypatch.setattr(llm.config, "PROVIDER", "gemini")
    d = Ledger("p").to_dict()
    assert d["provider"] == "gemini" and d["measurement_valid"] is True


# ---- hard spending stop (testing gateway): no request may leave if the worst case would pass the cap
def _cap(monkeypatch, tmp_path, cap="1.50"):
    monkeypatch.setattr(llm.config, "SPEND_CAP_USD", cap)
    monkeypatch.setattr(llm.config, "SPEND_LOG", str(tmp_path / "spend.json"))
    monkeypatch.setattr(llm.config, "CLAUDE_PRICE_IN_PER_M", "0.5")
    monkeypatch.setattr(llm.config, "CLAUDE_PRICE_OUT_PER_M", "2.5")
    monkeypatch.setattr(llm, "_reserved", 0.0)


def test_spend_cap_blocks_before_call(monkeypatch, tmp_path):
    _cap(monkeypatch, tmp_path)
    (tmp_path / "spend.json").write_text(json.dumps({"calls": [{"estimated_cost_usd": 1.49, "real_cost_usd": None}]}))
    with pytest.raises(llm.SpendCapReached):
        llm._spend_check(b"x" * 100_000, "m", "s")


def test_spend_cap_uses_real_cost_and_reserves_in_flight(monkeypatch, tmp_path):
    _cap(monkeypatch, tmp_path)
    (tmp_path / "spend.json").write_text(json.dumps({"calls": [{"estimated_cost_usd": 1.40, "real_cost_usd": 0.10}]}))
    held = llm._spend_check(b"x" * 10_000, "m", "s")      # real 0.10 counts, not the 1.40 estimate
    assert held > 0 and llm._reserved == held
    monkeypatch.setattr(llm, "_reserved", 1.39)            # other calls in flight
    with pytest.raises(llm.SpendCapReached):
        llm._spend_check(b"x" * 10_000, "m", "s")


def test_spend_cap_refuses_without_prices(monkeypatch, tmp_path):
    _cap(monkeypatch, tmp_path)
    monkeypatch.setattr(llm.config, "CLAUDE_PRICE_IN_PER_M", "")
    with pytest.raises(llm.SpendCapReached):
        llm._spend_check(b"x", "m", "s")


# ---------------------------------------------------------------- call timeouts (8 Dec ledgers)

# Longest single Claude call per step in the 8 Dec ledgers (seconds).
LONGEST_SEEN = {"1_claims": 36.5, "3_5_analysis": 36.6, "6_reproduce": 16.6, "7_inference": 63.7,
                "3_5_gap_targets": 11.4, "6_confirm": 15.3, "1b_errata": 5.5, "8_figures": 6.1}


def test_call_timeouts_fit_real_claude_durations(monkeypatch):
    monkeypatch.setattr(llm.config, "CALL_TIMEOUT_OVERRIDE", None)
    for step, secs in LONGEST_SEEN.items():
        assert llm.config.call_timeout(step) >= 4 * secs, step
    assert llm.config.call_timeout("7_inference") > 85.2 * 3     # Gemini's longest call (inference) too
    monkeypatch.setattr(llm.config, "CALL_TIMEOUT_OVERRIDE", "45")
    assert llm.config.call_timeout("7_inference") == 45


def test_anthropic_uses_step_timeout_and_retries_a_cut_call_once(monkeypatch, tmp_path):
    import asyncio
    import socket
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(llm.config, "CALL_TIMEOUT_OVERRIDE", None)
    monkeypatch.setattr(llm.config, "TIMEOUT_RETRIES", 1)
    monkeypatch.setattr(llm.config, "SPEND_CAP_USD", "")
    monkeypatch.setattr(llm, "_retry_delay", lambda *a: 0)
    seen = []

    def fake_urlopen(req, timeout):
        seen.append(timeout)
        raise socket.timeout("timed out")
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    led = Ledger("p")
    with pytest.raises(llm.LLMError, match="not retried again"):
        asyncio.run(llm._anthropic(["P"], {"type": "object", "properties": {}}, [], step="7_inference", ledger=led,
                                   tier="main"))
    assert seen == [300, 300]          # the inference step's cut, one retry, then stop


def test_cache_only_mode_never_calls_the_model(monkeypatch, tmp_path):
    import asyncio
    from auditor import config
    monkeypatch.setattr(config, "DEV_CACHE", True)
    monkeypatch.setattr(config, "DEV_CACHE_ONLY", True)
    monkeypatch.setattr(config, "DEV_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(config, "PROVIDER", "claude-cli")

    async def boom(*a, **k):
        raise AssertionError("model called")
    monkeypatch.setattr(llm, "_claude_cli", boom)
    with pytest.raises(llm.LLMError, match="no cached answer"):
        asyncio.run(llm._generate(["hi"], {}, [], step="x", ledger=Ledger("p"), tier="main", temperature=0))
