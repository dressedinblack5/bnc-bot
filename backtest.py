"""Backtest sin lookahead + validación walk-forward.

Reglas de honestidad (son las que hacen que un backtest sirva de algo):
  - la señal de la vela previa se ejecuta en la apertura de la vela actual
    (el test "one-bar shift" — decidir en i, llenar en el open de i+1);
  - el stop se evalúa con el `low` y el ROI con el `high` de cada vela;
  - ningún indicador mira hacia adelante (todo rolling/ewm);
  - comisión + slippage se aplican en cada operación.
La lógica de salida es la MISMA que en live: el mismo `PositionManager`.
"""
from __future__ import annotations

import math
from typing import Optional

from position import PositionManager, Trade
from strategy import Strategy


def _replay(strategy: Strategy, df, pm: PositionManager, wallet: float, fees: dict,
            min_notional: float, start: int, end: Optional[int] = None) -> dict:
    end = len(df) if end is None else min(end, len(df))
    start = max(start, 1)
    cash = float(wallet)
    trade: Optional[Trade] = None
    closed: list[Trade] = []
    equity_curve: list[float] = []
    slip = float(fees.get("slippage_bps", 0)) / 10_000
    taker = float(fees["taker"])
    roi = float(pm.p["minimal_roi"])

    for i in range(start, end):
        row, prev = df.iloc[i], df.iloc[i - 1]
        o, h, lo, c = (float(row[k]) for k in ("open", "high", "low", "close"))
        atr = float(row["atr"])
        if not math.isfinite(atr) or atr <= 0:
            equity_curve.append(cash + (trade.amount * c if trade else 0.0))
            continue

        if trade is not None:
            pm.update_trailing(trade, h, atr)
            reason = exit_rate = None
            if lo <= trade.stop_loss:
                reason = "trailing_stop_loss" if trade.stop_loss > trade.initial_stop_loss else "stop_loss"
                exit_rate = trade.stop_loss
            elif h >= trade.open_rate * (1 + roi):
                reason, exit_rate = "roi", trade.open_rate * (1 + roi)
            elif bool(prev["exit_long"]):
                reason, exit_rate = "exit_signal", o
            if reason is not None:
                exit_rate *= 1 - slip
                fee = exit_rate * trade.amount * taker
                cash += exit_rate * trade.amount - fee
                trade.exit_rate, trade.exit_fee, trade.exit_reason = exit_rate, fee, reason
                closed.append(trade)
                trade = None

        elif bool(prev["enter_long"]):
            stop = pm.initial_stop(o, atr)
            amount = pm.position_size(cash, o, stop)
            if amount * o >= min_notional:
                fill = o * (1 + slip)
                cost = amount * fill
                fee = cost * taker
                if cost + fee <= cash:
                    cash -= cost + fee
                    trade = pm.open_trade("BT", fill, atr, amount, fee)

        equity_curve.append(cash + (trade.amount * c if trade else 0.0))

    if trade is not None:  # cierra a mercado al final de los datos
        exit_rate = float(df.iloc[end - 1]["close"])
        fee = exit_rate * trade.amount * taker
        cash += exit_rate * trade.amount - fee
        trade.exit_rate, trade.exit_fee, trade.exit_reason = exit_rate, fee, "end_of_data"
        closed.append(trade)

    peak, max_dd = float(wallet), 0.0
    for eq in equity_curve:
        peak = max(peak, eq)
        max_dd = max(max_dd, (peak - eq) / peak if peak else 0.0)
    wins = [t for t in closed if t.profit_usdt() > 0]
    pnl = cash - float(wallet)
    base = float(df.iloc[start]["close"])
    return {
        "trades": len(closed),
        "winrate_pct": (len(wins) / len(closed) * 100) if closed else 0.0,
        "pnl_usdt": pnl,
        "return_pct": pnl / float(wallet) * 100,
        "max_drawdown_pct": max_dd * 100,
        "avg_trade_pct": (sum(t.profit_ratio(t.exit_rate or 0) for t in closed) / len(closed) * 100)
        if closed else 0.0,
        "buy_hold_pct": (float(df.iloc[end - 1]["close"]) / base - 1) * 100 if base else 0.0,
        "reasons": {r: sum(1 for t in closed if t.exit_reason == r)
                    for r in {t.exit_reason for t in closed}},
    }


def backtest(strategy: Strategy, df, pm: PositionManager, wallet: float,
             fees: dict, min_notional: float) -> dict:
    return _replay(strategy, strategy.analyze(df), pm, wallet, fees, min_notional,
                   start=strategy.startup_candles)


def walkforward(strategy: Strategy, df, pm: PositionManager, wallet: float, fees: dict,
                min_notional: float, folds: int = 4) -> dict:
    """Corre el replay en `folds` tramos contiguos y mide consistencia.

    No hay búsqueda de parámetros, así que no hay nada que "reentrenar": lo que
    se mide es si la MISMA estrategia funciona en TODOS los tramos o solo en uno.
    Un solo tramo bueno y tres malos es la firma clásica del overfitting; el
    desvío entre tramos (`std_return_pct`) es la métrica que importa.
    """
    df = strategy.analyze(df)
    n = len(df)
    step = max(n // max(folds, 1), 1)
    out: list[dict] = []
    for k in range(max(folds, 1)):
        start = max(k * step, strategy.startup_candles + 1)
        end = n if k == folds - 1 else min((k + 1) * step, n)
        if end - start < 10:
            continue
        r = _replay(strategy, df, pm, wallet, fees, min_notional, start=start, end=end)
        r["fold"] = k + 1
        out.append(r)

    rets = [r["return_pct"] for r in out]
    mean = sum(rets) / len(rets) if rets else 0.0
    var = sum((x - mean) ** 2 for x in rets) / len(rets) if rets else 0.0
    return {
        "folds": out,
        "folds_run": len(out),
        "mean_return_pct": mean,
        "std_return_pct": math.sqrt(var),
        "positive_folds": sum(1 for x in rets if x > 0),
        "trades": sum(r["trades"] for r in out),
    }
