"""Self-check de bnc-bot: indicadores, prioridad de salida, sizing, backtest.

Corre con:  .venv/bin/pytest -q   (o)   .venv/bin/python tests/test_bot.py
"""
from __future__ import annotations

import math
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backtest import _replay, backtest, walkforward  # noqa: E402
from config import STRATEGIES  # noqa: E402
from indicators import adx, atr, rsi, sma  # noqa: E402
from position import PositionManager  # noqa: E402
from regime import STATES, regime  # noqa: E402
from strategy import TrendATR  # noqa: E402
from strategy_range import RangeRSI  # noqa: E402

PARAMS = TrendATR().params()
RISK = {"risk_per_trade": 0.01, "max_position_pct": 0.30, "max_open_trades": 2,
        "daily_loss_limit": 0.05, "amount_reserve_pct": 0.05, "min_notional_usdt": 10.0}
FEES = {"taker": 0.001, "slippage_bps": 5}


def _df(n: int = 400, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, n)))
    high = close * (1 + rng.uniform(0, 0.01, n))
    low = close * (1 - rng.uniform(0, 0.01, n))
    open_ = np.concatenate([[close[0]], close[:-1]])  # sin lookahead: open = close previo
    idx = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame({"time": idx, "open": open_, "high": high, "low": low,
                         "close": close, "volume": rng.uniform(1, 10, n)})


def _range_df(n: int = 800, seed: int = 2) -> pd.DataFrame:
    """Proceso Ornstein-Uhlenbeck: la serie de rango canónica (revierte a su media)."""
    rng = np.random.default_rng(seed)
    x = np.zeros(n)
    for i in range(1, n):
        x[i] = 0.95 * x[i - 1] + rng.normal(0, 0.5)
    close = 100 + x
    high = close + rng.uniform(0, 0.15, n)
    low = close - rng.uniform(0, 0.15, n)
    open_ = np.concatenate([[close[0]], close[:-1]])
    idx = pd.date_range("2024-01-01", periods=n, freq="1h", tz="UTC")
    return pd.DataFrame({"time": idx, "open": open_, "high": high, "low": low,
                         "close": close, "volume": rng.uniform(1, 10, n)})


def test_indicators_warmup_and_bounds():
    df = _df()
    assert sma(df["close"], 20).iloc[:19].isna().all()      # warmup NaN
    assert (rsi(df["close"], 14).dropna().between(0, 100)).all()
    assert (atr(df["high"], df["low"], df["close"], 14).dropna() > 0).all()
    x = adx(df["high"], df["low"], df["close"], 14).dropna()  # tolerancia por redondeo fp
    assert ((x >= -1e-9) & (x <= 100 + 1e-9)).all()


def test_exit_priority_stop_over_roi_over_signal():
    pm = PositionManager(PARAMS, RISK, FEES)
    t = pm.open_trade("X", 100.0, 2.0, 1.0, 0.0)
    assert pm.exit_reason(t, 101.0, False) is None           # 1% < ROI 2%
    assert pm.exit_reason(t, 100.0, True) == "exit_signal"
    assert pm.exit_reason(t, 103.0, True) == "roi"           # ROI manda sobre señal
    assert pm.exit_reason(t, t.stop_loss, True) == "stop_loss"  # stop manda sobre todo


def test_trailing_only_moves_up():
    pm = PositionManager(PARAMS, RISK, FEES)
    t = pm.open_trade("X", 100.0, 2.0, 1.0, 0.0)
    s0 = t.stop_loss
    pm.update_trailing(t, 100.005, 2.0)                      # < trigger 1%: no mueve
    assert t.stop_loss == s0
    pm.update_trailing(t, 110.0, 2.0)
    s1 = t.stop_loss
    assert s1 > s0
    pm.update_trailing(t, 105.0, 2.0)                        # retroceso: nunca baja
    assert t.stop_loss >= s1


def test_position_size_respects_risk_and_cap():
    pm = PositionManager(PARAMS, RISK, FEES)
    eq, rate = 1000.0, 100.0
    amount = pm.position_size(eq, rate, pm.initial_stop(rate, 2.0))
    assert amount * (rate - pm.initial_stop(rate, 2.0)) <= eq * RISK["risk_per_trade"] + 1e-9
    assert amount * rate <= eq * RISK["max_position_pct"] + 1e-9


def test_no_lookahead_signals_are_stable():
    """Cambiar el futuro no debe alterar señales del pasado (anti-lookahead)."""
    strat = TrendATR()
    df = _df(500)
    a = strat.analyze(df)
    d2 = df.copy()
    d2.loc[d2.index[-1], ["close", "high", "low"]] = [9999.0, 9999.0, 1.0]
    b = strat.analyze(d2)
    assert a["enter_long"].iloc[:-1].equals(b["enter_long"].iloc[:-1])
    assert a["exit_long"].iloc[:-1].equals(b["exit_long"].iloc[:-1])


def test_backtest_runs_and_is_deterministic():
    strat = TrendATR()
    df = _df(1200, seed=3)
    pm = PositionManager(strat.params(), RISK, FEES)
    r1 = backtest(strat, df, pm, 1000.0, FEES, 10.0)
    r2 = backtest(strat, df, pm, 1000.0, FEES, 10.0)
    assert r1 == r2
    assert set(r1) >= {"trades", "winrate_pct", "return_pct", "max_drawdown_pct", "buy_hold_pct"}
    assert 0 <= r1["winrate_pct"] <= 100
    assert r1["max_drawdown_pct"] >= 0


class _Recorder(PositionManager):
    """PositionManager que memoriza el precio de cada entrada."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fills: list[float] = []

    def open_trade(self, pair, rate, atr, amount, entry_fee):
        self.fills.append(rate)
        return super().open_trade(pair, rate, atr, amount, entry_fee)


def test_one_bar_shift_fills_at_next_open():
    """Decidir en la vela i y llenar en el open de i+1: el fill SIEMPRE es un open."""
    df = pd.DataFrame({
        "open": [100.0, 101.0, 102.0, 103.0, 104.0, 105.0],
        "high": [101.0, 102.0, 103.0, 103.0, 104.0, 105.0],
        "low": [99.0, 99.0, 100.0, 101.0, 102.0, 103.0],
        "close": [100.5, 101.5, 103.0, 103.5, 104.5, 105.5],
        "atr": [5.0] * 6,
        "enter_long": [1, 0, 0, 0, 0, 0],   # señal en la vela 0
        "exit_long": [0, 0, 1, 0, 0, 0],    # señal de salida en la vela 2
    })
    pm = _Recorder(PARAMS, RISK, FEES)
    r = _replay(None, df, pm, 1000.0, FEES, 10.0, start=1)
    slip = FEES["slippage_bps"] / 10_000
    assert len(pm.fills) == 1
    assert math.isclose(pm.fills[0], 101.0 * (1 + slip), rel_tol=1e-12)  # open de la vela 1
    assert r["trades"] == 1 and r["reasons"] == {"exit_signal": 1}


def test_walkforward_is_deterministic_and_consistent():
    strat = TrendATR()
    df = _df(2000, seed=5)
    pm = PositionManager(strat.params(), RISK, FEES)
    a = walkforward(strat, df, pm, 1000.0, FEES, 10.0, folds=4)
    b = walkforward(strat, df, pm, 1000.0, FEES, 10.0, folds=4)
    assert a == b
    assert a["folds_run"] == 4
    assert a["trades"] == sum(f["trades"] for f in a["folds"])
    assert 0 <= a["positive_folds"] <= a["folds_run"]
    assert a["std_return_pct"] >= 0


def test_regime_labels_are_bounded():
    df = TrendATR().analyze(_df(1200, seed=13))
    r = regime(df)
    assert set(r.dropna().unique()) <= set(STATES)
    assert len(r) == len(df)


def test_range_strategy_is_registered_and_has_no_lookahead():
    assert {"TrendATR", "RangeRSI"} <= set(STRATEGIES)
    strat = RangeRSI(rsi_buy=40.0)   # 30 apenas dispara: en OU el RSI rara vez baja de 30
    df = _range_df()
    a = strat.analyze(df)
    assert set(a["enter_long"].unique()) <= {0, 1}
    assert a["enter_long"].sum() > 0          # en una serie de rango debe dar alguna señal
    d2 = df.copy()
    d2.loc[d2.index[-1], ["close", "high", "low"]] = [9999.0, 9999.0, 1.0]
    b = strat.analyze(d2)
    assert a["enter_long"].iloc[:-1].equals(b["enter_long"].iloc[:-1])
    assert a["exit_long"].iloc[:-1].equals(b["exit_long"].iloc[:-1])


def test_range_backtest_runs_and_is_deterministic():
    strat = RangeRSI(rsi_buy=40.0)
    df = _range_df(1200, seed=19)
    pm = PositionManager(strat.params(), RISK, FEES)
    r1 = backtest(strat, df, pm, 1000.0, FEES, 10.0)
    r2 = backtest(strat, df, pm, 1000.0, FEES, 10.0)
    assert r1 == r2 and r1["trades"] >= 1


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    for fn in fns:
        fn()
        print(f"ok  {fn.__name__}")
    print(f"\n{len(fns)} chequeos OK")
