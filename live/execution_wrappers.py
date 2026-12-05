# -*- coding: utf-8 -*-
"""Strict execution wrappers for the Helix engine.

Only LiveKernel's verified order/fill methods are allowed. No raw REST,
generic order-method fallback, fabricated order IDs, or zero-fee fill records.
"""
from __future__ import annotations

import json
import math
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional


def get_live_price(kernel_obj: Any, symbol: str) -> float:
    for method_name in ("mark", "get_price", "get_mark_price", "ticker", "price"):
        method = getattr(kernel_obj, method_name, None)
        if callable(method):
            try:
                value = float(method(symbol))
                if math.isfinite(value) and value > 0:
                    return value
            except Exception:
                continue

    venue_map = getattr(kernel_obj, "v", None)
    base_url = venue_map.get("rest") if isinstance(venue_map, dict) else None
    if not isinstance(base_url, str) or not base_url.startswith("https://"):
        raise RuntimeError("Selected execution mode has no valid Binance REST base URL")

    venue = str(getattr(kernel_obj, "venue", "usdt")).lower()
    path = "/dapi/v1/ticker/price" if venue == "coin" else "/fapi/v1/ticker/price"
    query = urllib.parse.urlencode({"symbol": symbol.upper()})
    request = urllib.request.Request(
        base_url.rstrip("/") + path + "?" + query,
        headers={"User-Agent": "Honeycomb-LiveKernel/1.0"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            payload = json.loads(response.read().decode("utf-8"))
        value = float(payload.get("price", 0))
        if not math.isfinite(value) or value <= 0:
            raise RuntimeError("Binance returned an invalid market price")
        return value
    except Exception as exc:
        raise RuntimeError("Market price unavailable from the selected Binance endpoint") from exc


def safe_open_market(
    kernel_obj: Any,
    symbol: str,
    side: str,
    risk_pct: float,
    lev: int,
    tp_pct: float,
    sl_pct: float,
    max_notional: float,
) -> Dict[str, Any]:
    method = getattr(kernel_obj, "open_market", None)
    if not callable(method):
        raise TypeError("LiveKernel.open_market is required; raw order fallback is disabled")
    return method(
        symbol, side, risk_pct, lev, tp_pct, sl_pct,
        max_notional=max_notional,
    )


def safe_close_market(
    kernel_obj: Any,
    symbol: str,
    side: str,
    qty: float,
    pos_side: Optional[str] = None,
) -> Dict[str, Any]:
    method = getattr(kernel_obj, "close_market", None)
    if not callable(method):
        raise TypeError("LiveKernel.close_market is required; raw order fallback is disabled")
    return method(symbol, side, qty, pos_side)


def legacy_auto_qty_disabled(local_vars: Dict[str, Any], self_obj: Any, symbol: str) -> float:
    raise RuntimeError(
        "Legacy auto-quantity fallback is disabled. Use LiveKernel.open_market "
        "with exchange filters and explicit risk inputs."
    )
