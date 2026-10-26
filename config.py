"""Carga de configuración y construcción de la estrategia."""
from __future__ import annotations

import json
import os
from typing import Optional

from strategy import STRATEGIES as TREND_STRATEGIES
from strategy import Strategy
from strategy_range import RANGE_STRATEGIES

STRATEGIES = {**TREND_STRATEGIES, **RANGE_STRATEGIES}


def load_config(path: str = "config.json", pairs: Optional[list[str]] = None,
                timeframe: Optional[str] = None) -> dict:
    with open(path) as f:
        cfg = json.load(f)
    if pairs:
        cfg["pairs"] = pairs
    if timeframe:
        cfg["timeframe"] = timeframe
    # Las claves pueden venir de config o del entorno (ver .env.example).
    cfg["api_key"] = cfg.get("api_key") or os.environ.get("BINANCE_API_KEY", "")
    cfg["api_secret"] = cfg.get("api_secret") or os.environ.get("BINANCE_API_SECRET", "")
    # Pagar comisión con BNB: -25% en spot / -10% en futuros (política de Binance).
    fees = cfg.setdefault("fees", {})
    if fees.get("bnb_discount"):
        factor = 0.9 if cfg.get("market_type") == "futures" else 0.75
        fees["taker"] = float(fees.get("taker", 0.001)) * factor
    return cfg


def build_strategy(cfg: dict) -> Strategy:
    cls = STRATEGIES[cfg.get("strategy", "TrendATR")]
    s = cls(**cfg.get("strategy_params", {}))
    s.timeframe = cfg.get("timeframe", s.timeframe)
    return s
