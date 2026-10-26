"""Indicadores técnicos en pandas (vectorizados, sin lookahead).

Convención: reciben Series/DataFrame de velas OHLCV y devuelven Series alineadas
con el índice de entrada. Las primeras `n` posiciones son NaN (warmup), igual que
en freqtrade. Nunca usan datos futuros: todo `rolling`/`ewm` mira hacia atrás.

Sin dependencias más allá de pandas (ya presente en el entorno).
"""
from __future__ import annotations

import pandas as pd

__all__ = ["sma", "ema", "rsi", "true_range", "atr", "adx", "bollinger"]


def sma(close: pd.Series, n: int) -> pd.Series:
    return close.rolling(n).mean()


def ema(close: pd.Series, n: int) -> pd.Series:
    return close.ewm(span=n, adjust=False).mean()


def rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """RSI de Wilder (suavizado exponencial alpha=1/n, no SMA)."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / n, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / n, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, float("nan"))
    out = 100 - (100 / (1 + rs))
    # Si no hay pérdidas en toda la ventana, RSI = 100 (no NaN).
    return out.where(avg_loss != 0, 100.0)


def true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    return pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)


def atr(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    return true_range(high, low, close).ewm(alpha=1 / n, adjust=False).mean()


def adx(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    """ADX de Wilder: fuerza de tendencia (sin dirección). 0..100."""
    up = high.diff()
    down = -low.diff()
    plus_dm = pd.Series(0.0, index=high.index)
    minus_dm = pd.Series(0.0, index=high.index)
    plus_dm[(up > down) & (up > 0)] = up[(up > down) & (up > 0)]
    minus_dm[(down > up) & (down > 0)] = down[(down > up) & (down > 0)]

    atr_ = true_range(high, low, close).ewm(alpha=1 / n, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_.replace(0.0, float("nan"))
    minus_di = 100 * minus_dm.ewm(alpha=1 / n, adjust=False).mean() / atr_.replace(0.0, float("nan"))
    denom = (plus_di + minus_di).replace(0.0, float("nan"))
    dx = 100 * (plus_di - minus_di).abs() / denom
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def bollinger(close: pd.Series, n: int = 20, k: float = 2.0):
    mid = close.rolling(n).mean()
    dev = close.rolling(n).std(ddof=0)
    return mid - k * dev, mid, mid + k * dev
