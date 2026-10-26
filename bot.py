"""bnc-bot — bot de trading SPOT para Binance. SOLO CRIPTO.

Lo mejor de cada repo open-source del ecosistema:
  freqtrade -> prioridad de salida, dry-run, reserve %, operar solo velas cerradas
  passivbot -> stop y trailing dimensionados por ATR
  jesse     -> la estrategia no conoce el exchange
  ccxt      -> única dependencia de exchange (la que usan freqtrade y hummingbot)

Modos:
  check    -> lee velas públicas y muestra la última señal (sin API keys)
  backtest -> replay histórico con la misma lógica de salida que live
  trade    -> bucle; DRY-RUN por defecto, live requiere --live + dry_run:false

Uso:
  python bot.py check    --pairs BTC/USDT ETH/USDT --timeframe 1h
  python bot.py backtest --pairs BTC/USDT --limit 3000
  python bot.py trade --once
"""
from __future__ import annotations

import argparse
import logging
import sys
from typing import Optional

from backtest import backtest, walkforward
from config import build_strategy, load_config
from engine import Bot
from exchange import Exchange
from position import PositionManager

LOG = logging.getLogger("bnc-bot")


def cmd_check(cfg: dict) -> int:
    # testnet=False: velas públicas de producción (solo lectura, sin keys)
    ex = Exchange(cfg["exchange"], cfg.get("market_type", "spot"), testnet=False)
    strat = build_strategy(cfg)
    for pair in cfg["pairs"]:
        df = strat.analyze(ex.candles(pair, strat.timeframe, strat.startup_candles + 60))
        r = df.iloc[-1]
        extra = " ".join(f"{c}={r[c]:.2f}" for c in
                         ("ema_fast", "ema_slow", "bb_dn", "bb_mid", "adx", "rsi", "atr")
                         if c in df.columns)
        print(f"{pair:<12} close={r['close']:.4f} {extra} regime={r.get('regime')} "
              f"enter={int(r['enter_long'])} exit={int(r['exit_long'])}")
    return 0


def cmd_backtest(cfg: dict, limit: int) -> int:
    ex = Exchange(cfg["exchange"], cfg.get("market_type", "spot"), testnet=False)
    strat = build_strategy(cfg)
    params = strat.params()
    params.update(cfg.get("strategy_params", {}))
    pm = PositionManager(params, cfg["risk"], cfg["fees"])
    for pair in cfg["pairs"]:
        df = ex.candles(pair, strat.timeframe, limit)
        res = backtest(strat, df, pm, cfg.get("dry_run_wallet", 1000.0), cfg["fees"],
                       cfg["risk"]["min_notional_usdt"])
        print(f"\n=== {pair} {strat.timeframe} ({len(df)} velas) ===")
        for k, v in res.items():
            print(f"  {k:<20} {v if isinstance(v, dict) else round(v, 3)}")
    return 0


def cmd_walkforward(cfg: dict, limit: int, folds: int) -> int:
    ex = Exchange(cfg["exchange"], cfg.get("market_type", "spot"), testnet=False)
    strat = build_strategy(cfg)
    params = strat.params()
    params.update(cfg.get("strategy_params", {}))
    pm = PositionManager(params, cfg["risk"], cfg["fees"])
    for pair in cfg["pairs"]:
        df = ex.candles(pair, strat.timeframe, limit)
        res = walkforward(strat, df, pm, cfg.get("dry_run_wallet", 1000.0), cfg["fees"],
                          cfg["risk"]["min_notional_usdt"], folds)
        print(f"\n=== {pair} {strat.timeframe} — walk-forward {res['folds_run']} tramos ===")
        for f in res["folds"]:
            print(f"  tramo {f['fold']}: {f['trades']:>3} trades  retorno={f['return_pct']:>7.2f}%  "
                  f"dd={f['max_drawdown_pct']:>6.2f}%  buy&hold={f['buy_hold_pct']:>7.2f}%")
        print(f"  --> media={res['mean_return_pct']:.2f}%  desvio={res['std_return_pct']:.2f}%  "
              f"tramos positivos={res['positive_folds']}/{res['folds_run']}  trades={res['trades']}")
    return 0


def cmd_trade(cfg: dict, live: bool, once: bool) -> int:
    if live and cfg.get("dry_run", True):
        LOG.error("--live con dry_run=true: pon \"dry_run\": false en config. Abortado.")
        return 2
    if live and not cfg.get("api_key"):
        LOG.error("--live sin api_key/api_secret. Abortado.")
        return 2
    if live and cfg.get("testnet", True):
        LOG.warning("testnet=true: --live opera en testnet, no en producción.")
    Bot(cfg, live=live).run(once=once)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="bnc-bot — bot Binance spot (cripto)")
    p.add_argument("mode", choices=["check", "backtest", "walkforward", "trade"])
    p.add_argument("--config", default="config.json")
    p.add_argument("--pairs", nargs="*", help="sobreescribe pares, ej: BTC/USDT ETH/USDT")
    p.add_argument("--timeframe", help="sobreescribe temporalidad, ej: 1h")
    p.add_argument("--limit", type=int, default=3000, help="velas para backtest")
    p.add_argument("--folds", type=int, default=4, help="tramos del walkforward")
    p.add_argument("--strategy", help="sobreescribe la estrategia, ej: RangeRSI")
    p.add_argument("--exit-mode", choices=["ema_cross", "regime", "trailing_only"],
                   help="sobreescribe exit_mode de la estrategia")
    p.add_argument("--regime-filter", action="store_true", help="solo entrar en régimen bull")
    p.add_argument("--once", action="store_true", help="trade: un solo ciclo")
    p.add_argument("--live", action="store_true", help="trade: habilita órdenes reales")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config(a.config, a.pairs, a.timeframe)
    overrides = cfg.setdefault("strategy_params", {})
    if a.strategy:
        cfg["strategy"] = a.strategy
    if a.exit_mode:
        overrides["exit_mode"] = a.exit_mode
    if a.regime_filter:
        overrides["regime_filter"] = True
    return {"check": lambda: cmd_check(cfg),
            "backtest": lambda: cmd_backtest(cfg, a.limit),
            "walkforward": lambda: cmd_walkforward(cfg, a.limit, a.folds),
            "trade": lambda: cmd_trade(cfg, a.live, a.once)}[a.mode]()


if __name__ == "__main__":
    sys.exit(main())
