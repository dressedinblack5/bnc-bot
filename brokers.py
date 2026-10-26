"""Brokers con el mismo contrato: PaperBroker (dry-run) y LiveBroker (real)."""
from __future__ import annotations


class PaperBroker:
    """Dry-run: wallet simulado, precios reales del mercado. No necesita API keys."""

    def __init__(self, exchange, fees: dict, wallet: float):
        self.ex = exchange
        self.fees = fees
        self.cash = float(wallet)
        self.realized = 0.0

    def equity(self, marks: dict[str, float], trades: dict) -> float:
        held = sum(self.ex.price(p) * t.amount for p, t in trades.items())
        return self.cash + held

    def fill_price(self, price: float, side: str) -> float:
        slip = float(self.fees.get("slippage_bps", 0)) / 10_000
        return price * (1 + slip) if side == "buy" else price * (1 - slip)

    def buy(self, pair: str, amount: float, price: float) -> dict:
        fill = self.fill_price(price, "buy")
        cost = amount * fill
        fee = cost * float(self.fees["taker"])
        if cost + fee > self.cash:
            amount *= self.cash / (cost + fee)  # nunca gastar más que el cash
            cost = amount * fill
            fee = cost * float(self.fees["taker"])
        self.cash -= cost + fee
        return {"amount": amount, "price": fill, "fee": fee}

    def sell(self, pair: str, amount: float, price: float) -> dict:
        fill = self.fill_price(price, "sell")
        proceeds = amount * fill
        fee = proceeds * float(self.fees["taker"])
        self.cash += proceeds - fee
        self.realized += proceeds - fee
        return {"amount": amount, "price": fill, "fee": fee}


class LiveBroker:
    """Órdenes reales. Requiere keys con permiso de TRADING (nunca withdrawal)."""

    def __init__(self, exchange, fees: dict):
        self.ex = exchange
        self.fees = fees

    def equity(self, marks: dict[str, float], trades: dict) -> float:
        held = sum(self.ex.price(p) * t.amount for p, t in trades.items())
        return self.ex.balance() + held

    def buy(self, pair: str, amount: float, price: float) -> dict:
        return self.ex.market_buy(pair, amount)

    def sell(self, pair: str, amount: float, price: float) -> dict:
        return self.ex.market_sell(pair, amount)
