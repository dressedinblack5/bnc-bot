"""Modelo de posición y reglas de riesgo/salida. Lógica pura: sin exchange ni I/O.

Prioridad de salida (como freqtrade — protege capital primero):
  1) stop-loss (incluye trailing, que solo se mueve a favor)
  2) ROI mínimo
  3) señal de salida de la estrategia
Stop y trailing dimensionados por ATR (passivbot): el riesgo lo fija la
volatilidad, no un % fijo arbitrario.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional


@dataclass
class Trade:
    pair: str
    amount: float
    open_rate: float
    open_time: float
    stop_loss: float
    initial_stop_loss: float
    high_water: float
    entry_fee: float = 0.0
    exit_rate: float | None = None
    exit_time: float | None = None
    exit_reason: str | None = None
    exit_fee: float = 0.0

    def profit_ratio(self, rate: float) -> float:
        if self.open_rate == 0:
            return 0.0
        return (rate - self.open_rate) / self.open_rate

    def profit_usdt(self) -> float:
        if self.exit_rate is None:
            return 0.0
        gross = (self.exit_rate - self.open_rate) * self.amount
        return gross - self.entry_fee - self.exit_fee


class PositionManager:
    """Reglas de riesgo y salida. Mismo objeto en dry-run, live y backtest."""

    def __init__(self, params: dict, risk: dict, fees: dict):
        self.p = params
        self.risk = risk
        self.fees = fees
        self.max_stop_pct = float(risk.get("max_stop_pct", 0.05))

    def initial_stop(self, rate: float, atr: float) -> float:
        stop = rate - atr * float(self.p["atr_stop_mult"])
        floor = rate * (1 - self.max_stop_pct)  # nunca arriesgar más que max_stop_pct
        return max(stop, floor)

    def open_trade(self, pair: str, rate: float, atr: float, amount: float, entry_fee: float) -> Trade:
        stop = self.initial_stop(rate, atr)
        return Trade(
            pair=pair,
            amount=amount,
            open_rate=rate,
            open_time=time.time(),
            stop_loss=stop,
            initial_stop_loss=stop,
            high_water=rate,
            entry_fee=entry_fee,
        )

    def update_trailing(self, trade: Trade, rate: float, atr: float) -> None:
        trade.high_water = max(trade.high_water, rate)
        if trade.profit_ratio(rate) >= float(self.p["trailing_trigger"]):
            new_stop = trade.high_water - atr * float(self.p["atr_trail_mult"])
            if new_stop > trade.stop_loss:
                trade.stop_loss = new_stop

    def exit_reason(self, trade: Trade, rate: float, exit_signal: bool) -> Optional[str]:
        if rate <= trade.stop_loss:
            trailing = trade.stop_loss > trade.initial_stop_loss
            return "trailing_stop_loss" if trailing else "stop_loss"
        if trade.profit_ratio(rate) >= float(self.p["minimal_roi"]):
            return "roi"
        if exit_signal:
            return "exit_signal"
        return None

    def position_size(self, equity: float, rate: float, stop: float) -> float:
        """Tamaño por riesgo: arriesgar risk_per_trade del equity hasta el stop."""
        stop_distance = max(rate - stop, rate * 0.001)  # evita división por ~0
        amount = (equity * float(self.risk["risk_per_trade"])) / stop_distance
        cap = (equity * float(self.risk["max_position_pct"])) / rate
        amount = min(amount, cap)
        amount *= 1 - float(self.risk.get("amount_reserve_pct", 0.0))  # deja margen (freqtrade)
        return max(amount, 0.0)
