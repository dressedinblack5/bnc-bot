"""Capa de exchange vía ccxt. La estrategia NO la conoce (jesse-style).

Solo entrega velas CERRADAS: descarta la última vela de ccxt porque todavía
está en curso y su cierre cambia (anti-lookahead, igual que freqtrade).
"""
from __future__ import annotations

import logging
import time

import pandas as pd

LOG = logging.getLogger("bnc-bot")


class Exchange:
    # ccxt/Binance entrega 1000 velas por request: para más historia hay que paginar.
    _TF_MS = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000,
              "4h": 14_400_000, "1d": 86_400_000}

    def __init__(self, name: str, market_type: str = "spot", testnet: bool = True,
                 api_key: str = "", secret: str = ""):
        import ccxt

        if not hasattr(ccxt, name):
            raise ValueError(f"exchange desconocido en ccxt: {name}")
        self.mt = market_type
        self.testnet = testnet
        self.ex = getattr(ccxt, name)({
            "apiKey": api_key,
            "secret": secret,
            "enableRateLimit": True,
            "options": {"defaultType": market_type},
        })
        if testnet:
            self.ex.set_sandbox_mode(True)
        self.ex.load_markets()

    def candles(self, pair: str, timeframe: str, limit: int) -> pd.DataFrame:
        step = self._TF_MS[timeframe]
        per = min(limit, 1000)
        since = self.ex.milliseconds() - limit * step
        rows: list[list] = []
        while len(rows) < limit:
            batch = self._retry(self.ex.fetch_ohlcv, pair, timeframe, since, per)
            if not batch:
                break
            rows.extend(batch)
            since = batch[-1][0] + step
            if len(batch) < per:
                break
        dedup = {r[0]: r for r in rows}  # los tramos se solapan en el borde
        raw = [dedup[k] for k in sorted(dedup)]
        df = pd.DataFrame(raw, columns=["ts", "open", "high", "low", "close", "volume"])
        df["time"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
        return df.iloc[:-1].reset_index(drop=True)  # solo velas cerradas

    def price(self, pair: str) -> float:
        return float(self._retry(self.ex.fetch_ticker, pair)["last"])

    def balance(self) -> float:
        bal = self._retry(self.ex.fetch_balance)
        free = (bal.get("free") or {}).get("USDT")
        return float(free if free is not None else (bal.get("total") or {}).get("USDT", 0.0))

    def market_buy(self, pair: str, amount: float) -> dict:
        amount = float(self.ex.amount_to_precision(pair, amount))
        o = self._retry(self.ex.create_market_buy_order, pair, amount)
        fill = float(o.get("average") or o.get("price") or self.price(pair))
        return {"amount": float(o.get("amount") or amount), "price": fill,
                "fee": float((o.get("fee") or {}).get("cost") or 0.0)}

    def market_sell(self, pair: str, amount: float) -> dict:
        amount = float(self.ex.amount_to_precision(pair, amount))
        o = self._retry(self.ex.create_market_sell_order, pair, amount)
        fill = float(o.get("average") or o.get("price") or self.price(pair))
        return {"amount": float(o.get("amount") or amount), "price": fill,
                "fee": float((o.get("fee") or {}).get("cost") or 0.0)}

    def _retry(self, fn, *args, attempts: int = 3):
        last = None
        for i in range(attempts):
            try:
                return fn(*args)
            except Exception as e:  # noqa: BLE001 - red/rate-limit: reintenta con backoff
                last = e
                LOG.warning("fallo de red (%s/%s): %s", i + 1, attempts, e)
                time.sleep(2 * (i + 1))
        raise last  # type: ignore[misc]
