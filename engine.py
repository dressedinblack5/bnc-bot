"""Motor: estado persistido, circuit breaker y ciclo manage -> enter."""
from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Optional

import pandas as pd

from brokers import LiveBroker, PaperBroker
from config import build_strategy
from exchange import Exchange
from position import PositionManager, Trade

LOG = logging.getLogger("bnc-bot")


class Bot:
    def __init__(self, cfg: dict, live: bool = False):
        self.cfg = cfg
        self.live = live
        self.pairs = list(cfg["pairs"])
        self.timeframe = cfg["timeframe"]
        risk, fees = cfg["risk"], cfg["fees"]

        self.strategy = build_strategy(cfg)
        params = self.strategy.params()
        params.update(cfg.get("strategy_params", {}))  # config pisa estrategia
        self.pm = PositionManager(params, risk, fees)

        use_live = live and not cfg.get("dry_run", True)
        self.exchange = Exchange(
            cfg["exchange"], cfg.get("market_type", "spot"),
            bool(cfg.get("testnet", True)) and not use_live,
            cfg.get("api_key", ""), cfg.get("api_secret", ""),
        )
        # Datos públicos de producción: el sandbox solo sirve ~300 velas.
        self.data = Exchange(cfg["exchange"], cfg.get("market_type", "spot"), False)
        self.broker = (LiveBroker(self.exchange, fees) if use_live
                       else PaperBroker(self.data, fees, cfg.get("dry_run_wallet", 1000.0)))
        self.trades: dict[str, Trade] = {}
        self.closed: list[Trade] = []
        self.last_candle: dict[str, pd.Timestamp] = {}
        self.day_anchor_equity: Optional[float] = None
        self.day_anchor_date: Optional[str] = None
        self.halted = False
        self._load_state()

    # -- estado -------------------------------------------------------------
    @property
    def state_file(self) -> str:
        return self.cfg.get("state_file", "state.json")

    def _load_state(self) -> None:
        if not os.path.exists(self.state_file):
            return
        try:
            with open(self.state_file) as f:
                s = json.load(f)
            self.trades = {p: Trade(**t) for p, t in s.get("trades", {}).items()}
            self.day_anchor_equity = s.get("day_anchor_equity")
            self.day_anchor_date = s.get("day_anchor_date")
            if self.trades:
                LOG.info("estado recuperado: %s posición(es) abierta(s)", len(self.trades))
        except Exception as e:  # noqa: BLE001 - estado corrupto no debe tumbar el bot
            LOG.warning("no se pudo leer %s (%s); arranco sin estado", self.state_file, e)

    def _save_state(self) -> None:
        tmp = self.state_file + ".tmp"
        with open(tmp, "w") as f:
            json.dump({
                "trades": {p: asdict(t) for p, t in self.trades.items()},
                "day_anchor_equity": self.day_anchor_equity,
                "day_anchor_date": self.day_anchor_date,
            }, f, indent=2, default=str)
        os.replace(tmp, self.state_file)  # escritura atómica

    # -- riesgo global ------------------------------------------------------
    def _check_circuit_breaker(self, equity: float) -> None:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.day_anchor_date != today or self.day_anchor_equity is None:
            self.day_anchor_date, self.day_anchor_equity = today, equity
            self.halted = False
            return
        limit = float(self.cfg["risk"]["daily_loss_limit"])
        if equity <= self.day_anchor_equity * (1 - limit):
            if not self.halted:
                LOG.error("CIRCUIT BREAKER: pérdida diaria > %.1f%% — no abro más posiciones", limit * 100)
            self.halted = True

    # -- un ciclo -----------------------------------------------------------
    def _analyze(self, pair: str) -> pd.DataFrame:
        limit = max(self.strategy.startup_candles + 60, 300)
        df = self.data.candles(pair, self.timeframe, limit)
        if len(df) < self.strategy.startup_candles:
            raise RuntimeError(f"{pair}: solo {len(df)} velas, necesito {self.strategy.startup_candles}")
        return self.strategy.analyze(df)

    def _manage(self, pair: str, row: pd.Series, atr: float) -> None:
        trade = self.trades.get(pair)
        if trade is None:
            return
        price = float(row["close"])
        self.pm.update_trailing(trade, price, atr)
        reason = self.pm.exit_reason(trade, price, bool(row["exit_long"]))
        if reason is None:
            return
        res = self.broker.sell(pair, trade.amount, price)
        trade.exit_rate = res["price"]
        trade.exit_fee = res["fee"]
        trade.exit_time = time.time()
        trade.exit_reason = reason
        LOG.info("CIERRE %s %.6f->%.6f pnl=%+.2f%% (%s)", pair, trade.open_rate, trade.exit_rate,
                 trade.profit_ratio(trade.exit_rate) * 100, reason)
        self.closed.append(trade)
        del self.trades[pair]

    def _maybe_enter(self, pair: str, row: pd.Series, atr: float, equity: float) -> None:
        if self.halted or pair in self.trades:
            return
        if len(self.trades) >= int(self.cfg["risk"]["max_open_trades"]):
            return
        if not bool(row["enter_long"]) or not math.isfinite(atr) or atr <= 0:
            return
        price = float(row["close"])
        stop = self.pm.initial_stop(price, atr)
        amount = self.pm.position_size(equity, price, stop)
        if amount * price < float(self.cfg["risk"]["min_notional_usdt"]):
            LOG.debug("%s: tamaño %.2f USDT bajo el mínimo, salto", pair, amount * price)
            return
        res = self.broker.buy(pair, amount, price)
        self.trades[pair] = self.pm.open_trade(pair, res["price"], atr, res["amount"], res["fee"])
        t = self.trades[pair]
        LOG.info("APERTURA %s amount=%.6f rate=%.6f stop=%.6f (%.2f%%)", pair, t.amount, t.open_rate,
                 t.stop_loss, (t.stop_loss / t.open_rate - 1) * 100)

    def cycle(self) -> None:
        equity = self.broker.equity({}, self.trades)
        self._check_circuit_breaker(equity)
        for pair in self.pairs:
            try:
                df = self._analyze(pair)
            except Exception as e:  # noqa: BLE001 - un par caído no corta el resto
                LOG.error("%s: %s", pair, e)
                continue
            row = df.iloc[-1]
            candle_ts = row["time"]
            if self.last_candle.get(pair) == candle_ts:
                continue  # ya procesé esta vela cerrada
            self.last_candle[pair] = candle_ts
            atr = float(row["atr"])
            self._manage(pair, row, atr)
            self._maybe_enter(pair, row, atr, equity)
        self._save_state()
        LOG.info("ciclo ok | equity=%.2f | abiertas=%d | cerradas=%d | halt=%s",
                 equity, len(self.trades), len(self.closed), self.halted)

    def run(self, once: bool = False) -> None:
        mode = "LIVE (dinero real)" if self.live and not self.cfg.get("dry_run", True) else "DRY-RUN"
        LOG.info("bot en modo %s | exchange=%s testnet=%s | pares=%s", mode, self.cfg["exchange"],
                 self.cfg.get("testnet"), self.pairs)
        while True:
            self.cycle()
            if once:
                break
            time.sleep(float(self.cfg.get("poll_seconds", 30)))

    # -- informe ------------------------------------------------------------
    def report(self) -> dict:
        closed = [t for t in self.closed if t.exit_rate is not None]
        wins = [t for t in closed if t.profit_usdt() > 0]
        pnl = sum(t.profit_usdt() for t in closed)
        wallet = self.cfg.get("dry_run_wallet", 1000.0)
        return {
            "trades": len(closed),
            "winrate": (len(wins) / len(closed) * 100) if closed else 0.0,
            "pnl_usdt": pnl,
            "pnl_pct": (pnl / wallet * 100) if closed else 0.0,
            "open": len(self.trades),
        }
