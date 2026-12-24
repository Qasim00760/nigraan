"""List prices in USD per 1M tokens (paid tier, standard, text).

Prices change, so the table is easy to override:
    nigraan.set_price("my-model", input_per_m=0.2, output_per_m=0.8)
or with NIGRAAN_PRICES='{"my-model": [0.2, 0.8]}'.

A model with no known price is recorded with cost 0 and the span is marked "price_unknown", so the
dashboard never shows a made-up cost.

Sources (checked December 2026):
- Gemini: https://aistudio.google.com/docs/pricing
- Groq gpt-oss: Groq pricing page as reported on Dec 1, 2026 (https://groq.com/pricing)
"""

from __future__ import annotations

import json
import os

PRICES_AS_OF = "2026-12"

# model id prefix -> (input $/1M, output $/1M). Longest matching prefix wins.
_PRICES: dict[str, tuple[float, float]] = {
    # introductory price through December 31, 2026; 1.50 / 7.50 from January 1, 2027
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-3.7-flash": (0.75, 3.75),
    "gemini-3.6-flash": (0.75, 3.75),
    "gemini-3.5-flash": (1.50, 9.00),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.1-pro-preview": (2.00, 12.00),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "openai/gpt-oss-120b": (0.33, 0.71),
    "openai/gpt-oss-20b": (0.17, 0.36),
}


def _load_env_overrides() -> None:
    raw = os.getenv("NIGRAAN_PRICES")
    if not raw:
        return
    for model, pair in json.loads(raw).items():
        _PRICES[model] = (float(pair[0]), float(pair[1]))


_load_env_overrides()


def set_price(model: str, input_per_m: float, output_per_m: float) -> None:
    _PRICES[model] = (input_per_m, output_per_m)


def _normalise(model: str) -> str:
    model = model.strip()
    for prefix in ("models/", "gemini/", "groq/"):
        if model.startswith(prefix):
            model = model[len(prefix):]
    return model


def price_for(model: str) -> tuple[float, float] | None:
    name = _normalise(model)
    best = None
    for prefix, price in _PRICES.items():
        if name == prefix or name.startswith(prefix + "-") or name.startswith(prefix + "@"):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, price)
    # Flash-Lite must not pick up the plain Flash price through the shorter prefix.
    if best and "lite" in name and "lite" not in best[0]:
        return None
    return best[1] if best else None


def cost_usd(model: str, tokens_in: int, tokens_out: int) -> float | None:
    price = price_for(model)
    if price is None:
        return None
    return round(tokens_in / 1e6 * price[0] + tokens_out / 1e6 * price[1], 8)
