"""Token cost accounting for the renovation agent (CLI report + cost eval).

Real prices come from OpenRouter's public model list (no key needed), cached per process.
For free models the actual cost is 0, and we also show a *theoretical* cost at an
equivalent paid rate (agent.yaml -> pricing.theoretical_per_million), so the cost report
stays meaningful even when nothing was billed.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import httpx
import yaml

_CFG = yaml.safe_load((Path(__file__).parent / "agent.yaml").read_text(encoding="utf-8"))
_PRICING = _CFG.get("pricing", {}) or {}
_MODELS_URL = "https://openrouter.ai/api/v1/models"


@lru_cache(maxsize=1)
def _catalog() -> dict[str, tuple[float, float]]:
    """model id -> (usd per prompt token, usd per completion token). Empty if offline."""
    try:
        with httpx.Client(timeout=10) as client:
            data = client.get(_MODELS_URL).json().get("data", [])
    except Exception:
        return {}
    out = {}
    for m in data:
        p = m.get("pricing") or {}
        try:
            out[m["id"]] = (float(p.get("prompt", 0)), float(p.get("completion", 0)))
        except (TypeError, ValueError, KeyError):
            continue
    return out


def rates(model: str) -> tuple[float, float]:
    """Actual USD per token (prompt, completion) for a model."""
    if model.endswith(":free"):
        return 0.0, 0.0
    override = (_PRICING.get("overrides_per_million") or {}).get(model)
    if override:
        return override[0] / 1e6, override[1] / 1e6
    return _catalog().get(model, (0.0, 0.0))


def theoretical_rates(model: str) -> tuple[float, float]:
    """What the call would cost at the equivalent paid rate (for free models)."""
    actual = rates(model)
    if actual != (0.0, 0.0):
        return actual
    paid = _catalog().get(model.removesuffix(":free"))
    if paid and paid != (0.0, 0.0):
        return paid
    per_m = _PRICING.get("theoretical_per_million", [0.5, 1.5])
    return per_m[0] / 1e6, per_m[1] / 1e6


def cost_report(usage_by_node: dict) -> dict:
    """Per-node and total cost: {nodes: [...], total_actual, total_theoretical, tokens}."""
    rows, tot_a, tot_t, tok_in, tok_out = [], 0.0, 0.0, 0, 0
    for node, u in (usage_by_node or {}).items():
        model, i, o = u.get("model", ""), u.get("input_tokens", 0), u.get("output_tokens", 0)
        pa, ca = rates(model)
        pt, ct = theoretical_rates(model)
        actual, theoretical = i * pa + o * ca, i * pt + o * ct
        if u.get("cost_usd") is not None:       # billed amount (includes web-search fees)
            actual = u["cost_usd"]
            theoretical = max(theoretical, actual)
        rows.append({"node": node, "model": model, "input_tokens": i, "output_tokens": o,
                     "cost_usd": actual, "theoretical_cost_usd": theoretical})
        tot_a, tot_t, tok_in, tok_out = tot_a + actual, tot_t + theoretical, tok_in + i, tok_out + o
    return {"nodes": rows, "total_actual": tot_a, "total_theoretical": tot_t,
            "input_tokens": tok_in, "output_tokens": tok_out}
