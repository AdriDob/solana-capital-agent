"""The agent loop: observe -> decide -> quote -> simulate -> log -> repeat."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass

from .config import Config, USDC_MINT, USDT_MINT, WSOL_MINT
from .jupiter import JupiterClient
from .ledger import Ledger
from .models import TradeQuote, utcnow_iso
from .portfolio import (
    PortfolioTracker,
    portfolio_from_snapshot,
    summarize_tokens,
)
from .rpc import SolanaRPC, SolanaRPCError
from .strategy import StrategyEngine

MINT_PRICES_USD = {USDC_MINT: 1.0, USDT_MINT: 1.0}


@dataclass
class AgentDeps:
    config: Config
    ledger: Ledger
    strategy: StrategyEngine
    jupiter: JupiterClient
    rpc: SolanaRPC | None = None
    tracker: PortfolioTracker | None = None


class CapitalAgent:
    def __init__(self, deps: AgentDeps):
        self.deps = deps

    # ---- observation ---------------------------------------------------------

    def _observe(self) -> tuple:
        """Return (portfolio, trades_today, snapshot).

        With a PortfolioTracker + watched wallet, reads REAL on-chain
        holdings, records a holdings snapshot in the ledger, and adopts the
        observed balances into the fresh paper wallet. Otherwise falls back
        to the legacy RPC portfolio or the paper ledger.
        """
        cfg = self.deps.config
        snapshot = None
        if self.deps.tracker is not None and cfg.wallet:
            try:
                snapshot = self.deps.tracker.fetch_snapshot(cfg.wallet)
                if self.deps.ledger.is_fresh():
                    self.deps.ledger.adopt_holdings(snapshot)
                self.deps.ledger.record_holdings(snapshot)
                portfolio = portfolio_from_snapshot(snapshot)
            except SolanaRPCError as e:
                snapshot = None
                portfolio = self.deps.ledger.portfolio()
                self.deps.ledger.record_decision(
                    {"event": "rpc_fallback", "error": str(e)}
                )
        elif cfg.wallet and self.deps.rpc is not None:
            try:
                portfolio = self.deps.rpc.fetch_portfolio(cfg.wallet)
            except SolanaRPCError as e:
                portfolio = self.deps.ledger.portfolio()
                self.deps.ledger.record_decision(
                    {"event": "rpc_fallback", "error": str(e)}
                )
        else:
            portfolio = self.deps.ledger.portfolio()
        return portfolio, self.deps.ledger.trades_today(), snapshot

    # ---- quoting ------------------------------------------------------------

    def _quote(self, action) -> TradeQuote | None:
        """Try Jupiter; on failure produce a simulated quote at fallback price."""
        cfg = self.deps.config
        jup = self.deps.jupiter.quote(
            action.input_mint, action.output_mint, action.amount_in, cfg.slippage_bps
        )
        if jup is not None:
            jup.price_usd_in = self._price_usd(action.input_mint)
            jup.price_usd_out = self._price_usd(action.output_mint)
            return jup
        return self._simulated_quote(action)

    def _price_usd(self, mint: str) -> float:
        if mint == WSOL_MINT:
            return self.deps.ledger.sol_price_usd
        return MINT_PRICES_USD.get(mint, 1.0)

    def _simulated_quote(self, action) -> TradeQuote:
        """Deterministic simulated fill: stablecoins <-> SOL at ledger price,
        with a small fixed slippage haircut to keep results conservative."""
        cfg = self.deps.config
        price_in = self._price_usd(action.input_mint)
        price_out = self._price_usd(action.output_mint)
        usd_in = action.amount_in * price_in
        haircut = 0.003  # 30 bps simulated cost
        # out_amount such that usd_out = usd_in * (1 - haircut).
        amount_out = (usd_in * (1 - haircut)) / price_out if price_out else 0.0
        return TradeQuote(
            input_mint=action.input_mint,
            output_mint=action.output_mint,
            amount_in=action.amount_in,
            amount_out=amount_out,
            price_usd_in=price_in,
            price_usd_out=price_out,
            price_impact_pct=haircut * 100,
            route_summary="simulated-direct",
            source="simulated",
        )

    # ---- one cycle ----------------------------------------------------------

    def step(self) -> dict:
        """Run one observe-decide-execute-log cycle. Returns a log entry."""
        cfg = self.deps.config
        portfolio, trades_today, snapshot = self._observe()

        # Refresh SOL mark price from RPC when available (read-only).
        if cfg.wallet and self.deps.rpc is not None:
            try:
                price = self.deps.rpc.get_sol_price_usd(portfolio.sol)
                if price is not None:
                    self.deps.ledger.update_sol_price(price)
                    portfolio.sol_price_usd = price
            except SolanaRPCError:
                pass

        actions = self.deps.strategy.decide(portfolio, trades_today)

        # Full decision journal: observed_state -> decision -> quote -> fill
        # -> resulting ledger state, so judges can trace reasoning end-to-end.
        if snapshot is not None:
            holdings = [
                {
                    "mint": t["mint"],
                    "symbol": t["symbol"],
                    "amount": t["amount"],
                    "decimals": t["decimals"],
                    "usd_price": t.get("usd_price", 0.0),
                    "usd_value": round(t.get("usd_value", 0.0), 2),
                }
                for t in snapshot.get("tokens", [])
            ]
        else:
            holdings = [
                {
                    "mint": t.mint,
                    "symbol": t.symbol,
                    "amount": t.amount,
                    "decimals": t.decimals,
                    "usd_price": t.usd_price,
                    "usd_value": round(t.usd_value, 2),
                }
                for t in portfolio.tokens
            ]
        holdings, holdings_total = summarize_tokens(holdings)
        entry = {
            "ts": utcnow_iso(),
            "mode": "live-readonly" if portfolio.source == "rpc" else "paper",
            "observed_state": {
                "source": portfolio.source,
                "wallet": portfolio.wallet,
                "sol_lamports": portfolio.sol_lamports,
                "sol": round(portfolio.sol, 6),
                "sol_price_usd": round(portfolio.sol_price_usd, 2),
                "total_usd": round(portfolio.total_usd, 2),
                "stable_usd": round(portfolio.stable_usd, 2),
                "stable_pct": round(portfolio.stable_pct, 4),
                "holdings": holdings,
                "holdings_total": holdings_total,
            },
            "portfolio": {
                "total_usd": round(portfolio.total_usd, 2),
                "sol": round(portfolio.sol, 6),
                "stable_usd": round(portfolio.stable_usd, 2),
                "stable_pct": round(portfolio.stable_pct, 4),
                "sol_price_usd": round(portfolio.sol_price_usd, 2),
            },
            "trades_today": trades_today,
            "decision": {"trades_today": trades_today, "actions": []},
            "actions": [a.to_dict() for a in actions],
            "executed": [],
        }
        entry["decision"]["actions"] = entry["actions"]

        for action in actions:
            if action.kind != "swap":
                continue
            quote = self._quote(action)
            if quote is None or quote.amount_out <= 0:
                entry["executed"].append(
                    {
                        "action": action.to_dict(),
                        "status": "quote_failed",
                        "quote": quote.to_dict() if quote else None,
                    }
                )
                continue
            try:
                trade = self.deps.ledger.apply_quote(quote)
            except ValueError as e:
                entry["executed"].append(
                    {
                        "action": action.to_dict(),
                        "status": f"rejected: {e}",
                        "quote": quote.to_dict(),
                    }
                )
                continue
            entry["executed"].append(
                {
                    "status": "filled(simulated)",
                    "action": action.to_dict(),
                    "quote": quote.to_dict(),
                    "trade": trade.to_dict(),
                }
            )

        post = self.deps.ledger.portfolio()
        entry["resulting_state"] = {
            "wallet": post.wallet,
            "sol": round(post.sol, 6),
            "sol_lamports": post.sol_lamports,
            "sol_price_usd": round(post.sol_price_usd, 2),
            "stables": {k: round(v, 6) for k, v in self.deps.ledger.stables.items()},
            "stable_usd": round(post.stable_usd, 2),
            "total_usd": round(post.total_usd, 2),
            "trades": len(self.deps.ledger.trades),
        }

        self.deps.ledger.record_decision(entry)
        self.deps.ledger.save(cfg.ledger_path)
        return entry

    # ---- main loop ----------------------------------------------------------

    def run(self, cycles: int | None = None, interval_s: float = 60.0,
            max_cycles: int | None = None) -> None:
        """Run the agent loop. `cycles=None` runs forever (Ctrl-C to stop)."""
        count = 0
        limit = cycles if cycles is not None else max_cycles
        try:
            while limit is None or count < limit:
                entry = self.step()
                print(json.dumps(entry, indent=2))
                count += 1
                if limit is None or count < limit:
                    time.sleep(interval_s)
        except KeyboardInterrupt:
            print("\nAgent stopped by user.")
