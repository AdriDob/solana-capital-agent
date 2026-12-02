"""Paper-trading ledger with JSON persistence.

Tracks simulated balances and an append-only trade log. Every 'trade' records
the quote used (Jupiter or simulated fallback) so results are auditable.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .config import Config, STABLE_MINTS, USDC_MINT, USDT_MINT, WSOL_MINT
from .models import Portfolio, TokenBalance, TradeQuote, utcnow_iso
from .portfolio import summarize_tokens

DECIMALS = {WSOL_MINT: 9, USDC_MINT: 6, USDT_MINT: 6}
SYMBOLS = {WSOL_MINT: "SOL", **{m: s for m, s in STABLE_MINTS.items()}}
STABLE_MINT_SET = set(STABLE_MINTS)


@dataclass
class Trade:
    ts: str
    input_mint: str
    output_mint: str
    amount_in: float
    amount_out: float
    usd_in: float
    usd_out: float
    quote_source: str
    price_impact_pct: float
    route: str

    def to_dict(self) -> dict:
        return self.__dict__.copy()

    @classmethod
    def from_dict(cls, d: dict) -> "Trade":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__})


@dataclass
class Ledger:
    wallet: str = "paper-wallet"
    sol: float = 0.0
    stables: dict[str, float] = field(default_factory=dict)  # mint -> amount
    sol_price_usd: float = 150.0
    trades: list[Trade] = field(default_factory=list)
    decisions: list[dict] = field(default_factory=list)
    holdings: list[dict] = field(default_factory=list)  # on-chain snapshots

    # ---- persistence --------------------------------------------------------

    @classmethod
    def load(cls, path: str, config: Config) -> "Ledger":
        if os.path.exists(path):
            with open(path) as f:
                data = json.load(f)
            ledger = cls(
                wallet=data.get("wallet", "paper-wallet"),
                sol=float(data.get("sol", 0.0)),
                stables={k: float(v) for k, v in data.get("stables", {}).items()},
                sol_price_usd=float(data.get("sol_price_usd", config.fallback_sol_price)),
                trades=[Trade.from_dict(t) for t in data.get("trades", [])],
                decisions=data.get("decisions", []),
                holdings=data.get("holdings", []),
            )
            return ledger
        return cls(
            wallet="paper-wallet",
            sol=config.initial_sol,
            stables={USDC_MINT: config.initial_usdc},
            sol_price_usd=config.fallback_sol_price,
        )

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        data = {
            "wallet": self.wallet,
            "sol": self.sol,
            "stables": self.stables,
            "sol_price_usd": self.sol_price_usd,
            "trades": [t.to_dict() for t in self.trades],
            "decisions": self.decisions[-500:],  # cap log size
            "holdings": self.holdings[-500:],
        }
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)

    # ---- views --------------------------------------------------------------

    def portfolio(self) -> Portfolio:
        tokens = []
        for mint, amount in self.stables.items():
            if amount <= 0:
                continue
            tokens.append(
                TokenBalance(
                    mint=mint,
                    symbol=SYMBOLS.get(mint, mint[:4]),
                    amount=amount,
                    decimals=DECIMALS.get(mint, 6),
                    usd_price=1.0,
                )
            )
        return Portfolio(
            wallet=self.wallet,
            sol_lamports=int(self.sol * 1e9),
            sol_price_usd=self.sol_price_usd,
            tokens=tokens,
            source="paper",
        )

    def trades_today(self) -> int:
        today = datetime.now(timezone.utc).date().isoformat()
        return sum(1 for t in self.trades if t.ts.startswith(today))

    def total_usd(self) -> float:
        p = self.portfolio()
        return p.total_usd

    # ---- mutations ----------------------------------------------------------

    def record_decision(self, entry: dict) -> None:
        entry = dict(entry)
        entry.setdefault("ts", utcnow_iso())
        self.decisions.append(entry)

    def record_holdings(self, snapshot: dict) -> None:
        """Append an on-chain holdings snapshot (from PortfolioTracker).

        Keeps the top holdings by USD value plus all stablecoin mints;
        `holdings_total` records how many token accounts were seen on-chain.
        """
        tokens, total = summarize_tokens(snapshot.get("tokens", []))
        self.holdings.append(
            {
                "ts": utcnow_iso(),
                "wallet": snapshot.get("wallet"),
                "sol_lamports": snapshot.get("sol_lamports", 0),
                "sol_price_usd": snapshot.get("sol_price_usd", 0.0),
                "holdings_total": total,
                "tokens": tokens,
            }
        )

    def is_fresh(self) -> bool:
        """True when the paper wallet has never traded or been adopted."""
        return (
            self.wallet == "paper-wallet"
            and not self.trades
            and not self.decisions
        )

    def adopt_holdings(self, snapshot: dict) -> None:
        """Seed paper balances from an observed on-chain snapshot.

        Used on the first --watch cycle so simulated fills settle against a
        paper wallet that mirrors the watched address (SOL + known stables).
        """
        self.wallet = snapshot.get("wallet") or self.wallet
        self.sol = snapshot.get("sol_lamports", 0) / 1e9
        self.stables = {
            t["mint"]: float(t["amount"])
            for t in snapshot.get("tokens", [])
            if t.get("mint") in STABLE_MINT_SET and float(t.get("amount", 0)) > 0
        }
        if snapshot.get("sol_price_usd"):
            self.sol_price_usd = float(snapshot["sol_price_usd"])

    def apply_quote(self, quote: TradeQuote) -> Trade:
        """Apply a simulated fill at quoted amounts and record the trade."""
        # Validate we hold enough input.
        if quote.input_mint == WSOL_MINT:
            if self.sol + 1e-12 < quote.amount_in:
                raise ValueError("insufficient simulated SOL")
            self.sol -= quote.amount_in
        elif quote.input_mint in self.stables:
            if self.stables.get(quote.input_mint, 0.0) + 1e-12 < quote.amount_in:
                raise ValueError(f"insufficient simulated {quote.input_mint}")
            self.stables[quote.input_mint] -= quote.amount_in
        else:
            raise ValueError(f"unsupported input mint {quote.input_mint}")

        if quote.output_mint == WSOL_MINT:
            self.sol += quote.amount_out
        elif quote.output_mint in STABLE_MINT_SET:
            self.stables[quote.output_mint] = (
                self.stables.get(quote.output_mint, 0.0) + quote.amount_out
            )
        else:
            raise ValueError(f"unsupported output mint {quote.output_mint}")

        # Trim dust.
        for m in list(self.stables):
            if abs(self.stables[m]) < 1e-9:
                del self.stables[m]

        trade = Trade(
            ts=utcnow_iso(),
            input_mint=quote.input_mint,
            output_mint=quote.output_mint,
            amount_in=quote.amount_in,
            amount_out=quote.amount_out,
            usd_in=quote.usd_value_in,
            usd_out=quote.usd_value_out,
            quote_source=quote.source,
            price_impact_pct=quote.price_impact_pct,
            route=quote.route_summary,
        )
        self.trades.append(trade)
        return trade

    def update_sol_price(self, price: float) -> None:
        if price > 0:
            self.sol_price_usd = price
