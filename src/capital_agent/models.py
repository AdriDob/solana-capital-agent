"""Core data types shared across modules."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class TokenBalance:
    mint: str
    symbol: str
    amount: float  # human units
    decimals: int
    usd_price: float = 0.0

    @property
    def usd_value(self) -> float:
        return self.amount * self.usd_price


@dataclass
class Portfolio:
    """A point-in-time view of holdings."""
    wallet: str
    sol_lamports: int
    sol_price_usd: float
    tokens: list[TokenBalance] = field(default_factory=list)
    source: str = "paper"  # "paper" | "rpc"

    @property
    def sol(self) -> float:
        return self.sol_lamports / 1e9

    @property
    def sol_usd(self) -> float:
        return self.sol * self.sol_price_usd

    @property
    def stable_usd(self) -> float:
        return sum(t.usd_value for t in self.tokens)

    @property
    def total_usd(self) -> float:
        return self.sol_usd + self.stable_usd

    @property
    def stable_pct(self) -> float:
        if self.total_usd <= 0:
            return 0.0
        return self.stable_usd / self.total_usd

    @property
    def spendable_sol(self) -> float:
        """SOL above the gas reserve."""
        return max(0.0, self.sol - 0.0)  # reserve enforced by strategy


@dataclass
class TradeQuote:
    """Result of a simulated/live quote lookup."""
    input_mint: str
    output_mint: str
    amount_in: float          # human units of input
    amount_out: float         # human units of output
    price_usd_in: float
    price_usd_out: float
    price_impact_pct: float = 0.0
    route_summary: str = ""
    source: str = "simulated"  # "jupiter" | "simulated"
    raw: dict | None = None

    @property
    def usd_value_in(self) -> float:
        return self.amount_in * self.price_usd_in

    @property
    def usd_value_out(self) -> float:
        return self.amount_out * self.price_usd_out

    def to_dict(self) -> dict:
        return {
            "input_mint": self.input_mint,
            "output_mint": self.output_mint,
            "amount_in": self.amount_in,
            "amount_out": self.amount_out,
            "price_usd_in": self.price_usd_in,
            "price_usd_out": self.price_usd_out,
            "price_impact_pct": self.price_impact_pct,
            "route_summary": self.route_summary,
            "source": self.source,
        }


@dataclass
class Action:
    """A decision produced by the strategy engine."""
    kind: str                 # "swap" | "hold" | "rebalance"
    reason: str
    input_mint: str | None = None
    output_mint: str | None = None
    amount_in: float = 0.0
    usd_value: float = 0.0
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "reason": self.reason,
            "input_mint": self.input_mint,
            "output_mint": self.output_mint,
            "amount_in": self.amount_in,
            "usd_value": self.usd_value,
            "metadata": self.metadata,
        }
