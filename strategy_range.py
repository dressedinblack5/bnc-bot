"""Estrategia de reversión a la media para régimen de rango.

Por qué existe: `TrendATR` compra rupturas de tendencia y por eso pierde en rango
(el cruce EMA 20/50 es whipsaw cuando el precio está encerrado entre soporte y
resistencia). BTC pasa ~40% del tiempo en rango, así que tener una segunda
estrategia para ese régimen no es un adorno: es donde el trend-follower no opera.

La lógica es la vieja y aburrida (y por eso medible): en rango el precio vuelve a
su media. Se compra cuando el precio se sale de la banda inferior de Bollinger con
RSI bajo, y se sale cuando vuelve a la media. Nada de "predicción": se apuesta a
que la media manda mientras el ADX diga que NO hay tendencia.

Parámetros tuneables (los que importan, <=4 como manda la regla anti-overfitting):
  rsi_buy        umbral de sobreventa para entrar (30)
  bb_k           ancho de la banda en desvíos estándar (2.0)
  adx_max        techo de ADX para considerar que NO hay tendencia (25)
  atr_stop_mult  stop inicial = precio - ATR * mult (2.0)
El resto son convenciones (períodos 14/20) que no se optimizan a propósito.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

import indicators as ind
import regime as rg
from strategy import Strategy


@dataclass
class RangeRSI(Strategy):
    name = "RangeRSI"
    timeframe: str = "1h"
    can_short: bool = False

    rsi_period: int = 14
    rsi_buy: float = 30.0
    rsi_sell: float = 70.0
    bb_period: int = 20
    bb_k: float = 2.0
    adx_period: int = 14
    adx_max: float = 25.0
    atr_period: int = 14
    atr_stop_mult: float = 2.0
    atr_trail_mult: float = 3.0
    minimal_roi: float = 0.02
    trailing_trigger: float = 0.01
    vol_window: int = 200
    vol_high: float = 0.8
    only_range: bool = True   # True: no entra si el régimen no es `range`

    startup_candles: int = field(init=False, default=0)

    def __post_init__(self):
        self.startup_candles = max(
            self.bb_period, self.rsi_period, self.atr_period, self.adx_period, self.vol_window,
        ) + 5

    def populate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        close, high, low = df["close"], df["high"], df["low"]
        df["rsi"] = ind.rsi(close, self.rsi_period)
        df["adx"] = ind.adx(high, low, close, self.adx_period)
        df["atr"] = ind.atr(high, low, close, self.atr_period)
        df["bb_dn"], df["bb_mid"], df["bb_up"] = ind.bollinger(close, self.bb_period, self.bb_k)
        df["regime"] = rg.regime(df, self.adx_period, self.adx_max, self.atr_period,
                                 self.vol_window, self.vol_high, 200)
        return df

    def populate_entry_trend(self, df: pd.DataFrame) -> pd.DataFrame:
        # Precio estirado bajo la banda inferior + RSI sobrevendido: se agotó la caída.
        stretched = df["close"] < df["bb_dn"]
        oversold = df["rsi"] < self.rsi_buy
        not_trending = df["adx"] < self.adx_max
        in_range = df["regime"] == "range" if self.only_range else pd.Series(True, index=df.index)
        warm = df.index >= self.startup_candles
        df["enter_long"] = (stretched & oversold & not_trending & in_range & warm).astype(int)
        df["enter_short"] = 0  # spot: sin shorts
        return df

    def populate_exit_trend(self, df: pd.DataFrame) -> pd.DataFrame:
        # Vuelve a la media (o se pone sobrecomprado): el rango hizo su trabajo.
        df["exit_long"] = ((df["close"] >= df["bb_mid"]) | (df["rsi"] > self.rsi_sell)).astype(int)
        return df

    def params(self) -> dict:
        return {
            "rsi_buy": self.rsi_buy,
            "rsi_sell": self.rsi_sell,
            "bb_k": self.bb_k,
            "adx_max": self.adx_max,
            "atr_stop_mult": self.atr_stop_mult,
            "atr_trail_mult": self.atr_trail_mult,
            "minimal_roi": self.minimal_roi,
            "trailing_trigger": self.trailing_trigger,
            "only_range": self.only_range,
        }


RANGE_STRATEGIES = {"RangeRSI": RangeRSI}
