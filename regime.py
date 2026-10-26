"""Clasificador de régimen de mercado.

Por qué existe: la investigación de 2026 es unánime en que el régimen manda más
que la estrategia. Un trend-follower muere en rango, una reversión muere en
expansión de volatilidad, y una grilla muere en tendencia. Clasificar el régimen
permite NO operar cuando no corresponde, que es la mitad del trabajo.

Todo mira hacia atrás (rolling): la etiqueta de la vela i usa solo velas <= i.

Estados (los 4 operables de la taxonomía de 5; "transition" no se distingue
porque en la práctica se responde igual que a `range`: no operar tendencia):
  bull        tendencia confirmada por ADX y precio sobre su EMA larga
  bear        tendencia confirmada por ADX y precio bajo su EMA larga
  range       sin tendencia y volatilidad normal  -> lo importante: NO es tendencia
  volatility  sin tendencia y ATR en percentil alto -> acá no se opera nada
"""
from __future__ import annotations

import pandas as pd

import indicators as ind

STATES = ("bull", "bear", "range", "volatility", "unknown")


def regime(df: pd.DataFrame, adx_period: int = 14, adx_min: float = 20.0,
           atr_period: int = 14, vol_window: int = 200, vol_high: float = 0.8,
           ema_period: int = 200) -> pd.Series:
    """Etiqueta cada vela con uno de `STATES`."""
    atr = df["atr"] if "atr" in df else ind.atr(df["high"], df["low"], df["close"], atr_period)
    adx = df["adx"] if "adx" in df else ind.adx(df["high"], df["low"], df["close"], adx_period)
    ema_long = ind.ema(df["close"], ema_period)

    # Percentil por posición en el rango min-max de la ventana: vectorizado y barato.
    # ponytail: min-max en vez de rank real; alcanza para umbral 0.8, cambiar a
    # `rolling().rank(pct=True)` solo si se necesitan percentiles exactos.
    lo = atr.rolling(vol_window).min()
    hi = atr.rolling(vol_window).max()
    vol_pct = (atr - lo) / (hi - lo).replace(0.0, float("nan"))

    trending = adx > adx_min
    out = pd.Series("range", index=df.index, dtype=object)
    out[trending & (df["close"] > ema_long)] = "bull"
    out[trending & (df["close"] <= ema_long)] = "bear"
    out[~trending & (vol_pct >= vol_high)] = "volatility"
    return out.where(vol_pct.notna() & adx.notna(), "unknown")
