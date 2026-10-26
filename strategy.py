"""Interfaz de estrategia + estrategia por defecto.

Inspirado en `IStrategy` de freqtrade (la mejor arquitectura del ecosistema):
  - señales en columnas `enter_long` / `exit_long` (1/0), no en `if` dispersos;
  - parámetros como atributos de clase, sobreescribibles por config;
  - un único `analyze(df)` que agrega columnas de indicadores y señales;
  - `startup_candles` declara cuántas velas necesita para estabilizar indicadores
    (freqtrade: `startup_candle_count`) — evita operar con indicadores NaN.

La estrategia NO ejecuta órdenes ni conoce el exchange. Solo mira velas cerradas.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

import indicators as ind
import regime as rg

REQUIRED_COLUMNS = ("open", "high", "low", "close", "volume")


class Strategy:
    """Contrato mínimo que cualquier estrategia propia debe cumplir."""

    name = "base"
    timeframe = "1h"
    startup_candles = 250
    can_short = False

    def populate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        raise NotImplementedError

    def populate_entry_trend(self, df: pd.DataFrame) -> pd.DataFrame:
        raise NotImplementedError

    def populate_exit_trend(self, df: pd.DataFrame) -> pd.DataFrame:
        raise NotImplementedError

    def analyze(self, df: pd.DataFrame) -> pd.DataFrame:
        """Devuelve el df con indicadores y señales. Único punto de entrada."""
        missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
        if missing:
            raise ValueError(f"faltan columnas OHLCV: {missing}")
        df = df.copy().reset_index(drop=True)  # índice 0..n-1: `warm` y el backtest lo asumen
        for col in REQUIRED_COLUMNS:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = self.populate_indicators(df)
        df = self.populate_entry_trend(df)
        df = self.populate_exit_trend(df)
        df["enter_long"] = df["enter_long"].fillna(0).astype(int)
        df["exit_long"] = df["exit_long"].fillna(0).astype(int)
        return df


@dataclass
class TrendATR(Strategy):
    """Trend-following con filtro de régimen y riesgo por ATR.

    Por qué esta y no un scalper: casi todo bot "rentable" de GitHub es un
    scalper que muere con las comisiones. Esta estrategia toma pocas decisiones,
    opera a favor de tendencia en temporalidad alta y arriesga una fracción fija
    del capital vía ATR. Es lo que de verdad sobrevive al fee + slippage.

    Entrada (long): cruce EMA rápida sobre lenta  AND  precio sobre EMA de
                    régimen  AND  ADX confirma tendencia  AND  RSI no sobrecomprado
                    AND (opcional) el régimen es operable.
    Salida: según `exit_mode` — el resto (stop, trailing, ROI) lo maneja el bot.

    `exit_mode` decide qué tan rápido se suelta un ganador, que es el parámetro
    que más cambia el resultado en un trend-follower:
      ema_cross     cruce inverso EMA rápida/lenta (default: corta antes)
      regime        solo cuando el precio pierde la EMA larga (deja correr más)
      trailing_only nunca por señal: solo ATR trailing / ROI / stop
    `regime_filter` bloquea entradas fuera de `bull` (incluye bloquear `volatility`).
    Están apagados por defecto: el baseline se mantiene idéntico y se comparan midiendo.
    """

    name = "TrendATR"
    timeframe: str = "1h"
    can_short: bool = False

    ema_fast: int = 20
    ema_slow: int = 50
    ema_regime: int = 200
    rsi_period: int = 14
    rsi_max: float = 70.0
    adx_period: int = 14
    adx_min: float = 20.0
    atr_period: int = 14
    atr_stop_mult: float = 2.0      # stop inicial = precio - ATR * mult
    atr_trail_mult: float = 3.0     # trailing = precio_max - ATR * mult
    minimal_roi: float = 0.02       # 2% take-profit base (freqtrade minimal_roi)
    trailing_trigger: float = 0.01  # activa trailing al +1%
    exit_mode: str = "ema_cross"    # ema_cross | regime | trailing_only
    regime_filter: bool = False     # True: solo entrar en régimen bull
    vol_window: int = 200           # ventana del percentil de ATR (regime.py)
    vol_high: float = 0.8           # percentil de ATR que define "volatility"

    startup_candles: int = field(init=False, default=0)

    def __post_init__(self):
        self.startup_candles = max(
            self.ema_regime, self.ema_slow, self.adx_period, self.atr_period,
            self.rsi_period, self.vol_window,
        ) + 5

    def populate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        close, high, low = df["close"], df["high"], df["low"]
        df["ema_fast"] = ind.ema(close, self.ema_fast)
        df["ema_slow"] = ind.ema(close, self.ema_slow)
        df["ema_regime"] = ind.ema(close, self.ema_regime)
        df["rsi"] = ind.rsi(close, self.rsi_period)
        df["adx"] = ind.adx(high, low, close, self.adx_period)
        df["atr"] = ind.atr(high, low, close, self.atr_period)
        df["regime"] = rg.regime(df, self.adx_period, self.adx_min, self.atr_period,
                                 self.vol_window, self.vol_high, self.ema_regime)
        return df

    def populate_entry_trend(self, df: pd.DataFrame) -> pd.DataFrame:
        cross_up = (df["ema_fast"] > df["ema_slow"]) & (
            df["ema_fast"].shift(1) <= df["ema_slow"].shift(1)
        )
        regime = df["close"] > df["ema_regime"]
        trending = df["adx"] > self.adx_min
        not_overbought = df["rsi"] < self.rsi_max
        warm = df.index >= self.startup_candles
        operable = df["regime"] == "bull" if self.regime_filter else pd.Series(True, index=df.index)
        df["enter_long"] = (cross_up & regime & trending & not_overbought & operable & warm).astype(int)
        df["enter_short"] = 0  # spot: sin shorts (passivbot-style queda para futuros)
        return df

    def populate_exit_trend(self, df: pd.DataFrame) -> pd.DataFrame:
        if self.exit_mode == "trailing_only":
            df["exit_long"] = 0
            return df
        if self.exit_mode == "regime":
            df["exit_long"] = (
                (df["close"] < df["ema_regime"]) & (df["close"].shift(1) >= df["ema_regime"].shift(1))
            ).astype(int)
            return df
        cross_down = (df["ema_fast"] < df["ema_slow"]) & (
            df["ema_fast"].shift(1) >= df["ema_slow"].shift(1)
        )
        df["exit_long"] = cross_down.astype(int)
        return df

    def params(self) -> dict:
        return {
            "ema_fast": self.ema_fast,
            "ema_slow": self.ema_slow,
            "ema_regime": self.ema_regime,
            "adx_min": self.adx_min,
            "rsi_max": self.rsi_max,
            "atr_stop_mult": self.atr_stop_mult,
            "atr_trail_mult": self.atr_trail_mult,
            "minimal_roi": self.minimal_roi,
            "trailing_trigger": self.trailing_trigger,
            "exit_mode": self.exit_mode,
            "regime_filter": self.regime_filter,
        }


STRATEGIES = {"TrendATR": TrendATR}
