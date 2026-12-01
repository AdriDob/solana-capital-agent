"""The agent loop: observe -> decide -> quote -> simulate -> log -> repeat."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass

from .config import Config, USDC_MINT, USDT_MINT, WSOL_MINT
from .jupiter import JupiterClient
from .ledger import Ledger
from .models import TradeQuote, utcnow_iso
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


class CapitalAgent:
    def __init__(self, deps: AgentDeps):
        self.deps = deps

    # ---- observation ---------------------------------------------------------

    def _observe(self) -> tuple:
        """Return (portfolio, trades_today). Uses RPC read-only if a wallet
        is configured, otherwise the paper ledger."""
        cfg = self.deps.config
        if cfg.wallet and self.deps.rpc is not None:
            try:
                portfolio = self.deps.rpc.fetch_portfolio(cfg.wallet)
            except SolanaRPCError as e:
                portfolio = self.deps.ledger.portfolio()
                self.deps.ledger.record_decision(
                    {"event": "rpc_fallback", "error": str(e)}
                )
        else:
            portfolio = self.deps.ledger.portfolio()
        return portfolio, self.deps.ledger.trades_today()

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
        portfolio, trades_today = self._observe()

        # Refresh SOL mark price from RPC when available (read-only).
        if cfg.wallet and self.deps.rpc is not None:
            try:
                price = self.deps.rpc.get_sol_price_usd(portfolio.sol)
                self.deps.ledger.update_sol_price(price)
                portfolio.sol_price_usd = price
            except SolanaRPCError:
                pass

        actions = self.deps.strategy.decide(portfolio, trades_today)
        entry = {
            "ts": utcnow_iso(),
            "mode": "live-readonly" if portfolio.source == "rpc" else "paper",
            "portfolio": {
                "total_usd": round(portfolio.total_usd, 2),
                "sol": round(portfolio.sol, 6),
                "stable_usd": round(portfolio.stable_usd, 2),
                "stable_pct": round(portfolio.stable_pct, 4),
                "sol_price_usd": round(portfolio.sol_price_usd, 2),
            },
            "trades_today": trades_today,
            "actions": [a.to_dict() for a in actions],
            "executed": [],
        }

        for action in actions:
            if action.kind != "swap":
                continue
            quote = self._quote(action)
            if quote is None or quote.amount_out <= 0:
                entry["executed"].append(
                    {"action": action.to_dict(), "status": "quote_failed"}
                )
                continue
            try:
                trade = self.deps.ledger.apply_quote(quote)
            except ValueError as e:
                entry["executed"].append(
                    {"action": action.to_dict(), "status": f"rejected: {e}"}
                )
                continue
            entry["executed"].append(
                {
                    "status": "filled(simulated)",
                    "trade": trade.to_dict(),
                }
            )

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
