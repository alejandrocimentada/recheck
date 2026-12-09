"""Per-paper record of time, model calls, tokens and estimated cost (for the Writeup)."""
from __future__ import annotations

import time
from collections import defaultdict

from . import config


class Ledger:
    def __init__(self, paper_id: str):
        self.paper_id = paper_id
        self.t0 = time.time()
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.retries: list[dict] = []
        self.by_step: dict[str, dict] = defaultdict(lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0, "llm_seconds": 0.0})
        self.step_seconds: dict[str, float] = {}
        self.by_model: dict[str, int] = defaultdict(int)
        self.cache_hits = 0
        # Provider from the settings (not from the first call): a run answered fully from the dev cache is still labelled.
        self.provider = config.PROVIDER
        self.dev_provider: str | None = (
            f"{config.PROVIDER}:{config.CLAUDE_MODEL}"
            if config.PROVIDER in config.DEV_PROVIDERS else None)
        self.cost = 0.0
        self.cost_known = True

    def add_call(self, step: str, tokens_in: int, tokens_out: int, seconds: float, model: str = "",
                 cost_usd: float | None = None):
        """cost_usd: given by the provider (Claude Code reports it); else estimated from config prices."""
        self.calls += 1
        if cost_usd is None:
            cost_usd = self._price(tokens_in, tokens_out)
        if cost_usd is None:
            self.cost_known = False
        else:
            self.cost += cost_usd
        self.by_model[model or config.MODEL] += 1
        self.tokens_in += tokens_in
        self.tokens_out += tokens_out
        s = self.by_step[step]
        s["calls"] += 1
        s["tokens_in"] += tokens_in
        s["tokens_out"] += tokens_out
        s["llm_seconds"] += round(seconds, 2)

    def add_cache_hit(self, step: str):
        self.cache_hits += 1
        self.by_step[step]["cache_hits"] = self.by_step[step].get("cache_hits", 0) + 1

    def mark_dev_provider(self, name: str):
        self.dev_provider = name

    def set_provider(self, name: str):
        self.provider = name

    def _price(self, tin: int, tout: int) -> float | None:
        if self.provider == "anthropic":
            if not (config.CLAUDE_PRICE_IN_PER_M and config.CLAUDE_PRICE_OUT_PER_M):
                return None
            return tin / 1e6 * float(config.CLAUDE_PRICE_IN_PER_M) + tout / 1e6 * float(config.CLAUDE_PRICE_OUT_PER_M)
        return tin / 1e6 * config.PRICE_IN_PER_M + tout / 1e6 * config.PRICE_OUT_PER_M

    def add_retry(self, step: str, error: str):
        self.retries.append({"step": step, "error": error})

    def cost_usd(self) -> float | None:
        return round(self.cost, 4) if self.cost_known else None

    def to_dict(self) -> dict:
        return {
            "paper_id": self.paper_id,
            "provider": self.dev_provider or self.provider,
            "models": config.MODEL_CHAINS if self.provider == "gemini" else config.CLAUDE_CHAINS,
            "calls_by_model": dict(self.by_model),
            "dev_cache_hits": self.cache_hits,
            # False if the dev cache or the dev provider was used: never report these numbers
            "measurement_valid": self.cache_hits == 0 and self.dev_provider is None,
            "wall_seconds": round(time.time() - self.t0, 1),
            "llm_calls": self.calls,
            "tokens_in": self.tokens_in,
            "tokens_out_incl_thinking": self.tokens_out,
            "estimated_cost_usd": self.cost_usd(),
            "cost_note": {"gemini": f"main-model rate (${config.PRICE_IN_PER_M}/${config.PRICE_OUT_PER_M} per 1M in/out) applied to all calls: an upper-bound estimate",
                          "anthropic": f"Anthropic list rates ${config.CLAUDE_PRICE_IN_PER_M}/${config.CLAUDE_PRICE_OUT_PER_M} per 1M in/out (AUDITOR_CLAUDE_PRICE_IN/OUT)",
                          "claude-cli": "Claude Code's API-equivalent estimate (total_cost_usd); paid by subscription, not billed"}.get(self.provider, ""),
            "retries": len(self.retries),
            "retry_log": self.retries[:30],
            "by_step": dict(self.by_step),
            "step_seconds": self.step_seconds,
        }
