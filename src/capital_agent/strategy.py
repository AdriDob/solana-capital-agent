"""Transparent, deterministic strategy engine.

Policy: "stablecoin-first treasury with a bounded SOL accumulator".

- Maintain `target_stable_pct` of portfolio value in stablecoins (USDC/USDT,
  valued at $1). The remainder is held as SOL.
- Always keep `sol_reserve` SOL untouched for gas.
- When stables are OVERWEIGHT, the surplus is dollar-cost-averaged into SOL:
  each cycle swaps `dca_fraction` of the surplus (capped by `max_trade_pct`
  of NAV and `min_swap_usd`).
- When stables are UNDERWEIGHT, the agent de-risks immediately: it sells
  excess SOL down toward the reserve until the band is restored.
- Risk gates: per-trade size cap, minimum trade size, daily trade cap
  (enforced via the ledger's trade count).
"""
from __future__ import annotations

from .config import Config, USDC_MINT, USDT_MINT, WSOL_MINT
from .models import Action, Portfolio

REBALANCE_TOLERANCE = 0.05  # 5 percentage points of NAV


class StrategyEngine:
    def __init__(self, config: Config):
        self.config = config

    # ---- portfolio helpers -------------------------------------------------

    def _sol_usd_excess(self, portfolio: Portfolio) -> float:
        """USD value of SOL above the reserve, available to sell."""
        sellable_sol = max(0.0, portfolio.sol - self.config.sol_reserve)
        return sellable_sol * portfolio.sol_price_usd

    def _max_trade_usd(self, portfolio: Portfolio) -> float:
        return portfolio.total_usd * self.config.max_trade_pct

    def _largest_stable(self, portfolio: Portfolio):
        if not portfolio.tokens:
            return None
        return max(portfolio.tokens, key=lambda t: t.usd_value)

    # ---- decision ----------------------------------------------------------

    def decide(self, portfolio: Portfolio, trades_today: int) -> list[Action]:
        cfg = self.config
        nav = portfolio.total_usd

        if nav <= 0:
            return [Action(kind="hold", reason="empty portfolio")]

        if trades_today >= cfg.max_trades_per_day:
            return [
                Action(
                    kind="hold",
                    reason=f"daily trade cap reached ({trades_today}/{cfg.max_trades_per_day})",
                    metadata={"trades_today": trades_today},
                )
            ]

        stable_pct = portfolio.stable_pct
        target = cfg.target_stable_pct
        max_trade = self._max_trade_usd(portfolio)
        stable_usd = portfolio.stable_usd

        # --- Case 1: stables OVERWEIGHT -> DCA surplus into SOL ---------------
        if stable_pct > target + REBALANCE_TOLERANCE:
            surplus_usd = stable_usd - target * nav
            tranche_usd = min(
                surplus_usd * cfg.dca_fraction,
                stable_usd,
                max_trade,
            )
            best = self._largest_stable(portfolio)
            if best is None:
                return [Action(kind="hold", reason="no stable balance to deploy")]
            amount_in = min(tranche_usd / 1.0, best.amount)  # stables ~$1
            usd_value = amount_in * best.usd_price
            if usd_value >= cfg.min_swap_usd and usd_value <= max_trade + 1e-9:
                return [
                    Action(
                        kind="swap",
                        reason=(
                            f"stable allocation {stable_pct:.1%} above target "
                            f"{target:.1%}; DCA ${usd_value:.2f} of "
                            f"{best.symbol} into SOL"
                        ),
                        input_mint=best.mint,
                        output_mint=WSOL_MINT,
                        amount_in=amount_in,
                        usd_value=usd_value,
                        metadata={
                            "stable_pct": round(stable_pct, 4),
                            "target_stable_pct": target,
                            "mode": "dca_into_sol",
                        },
                    )
                ]
            return [
                Action(
                    kind="hold",
                    reason=(
                        f"stable allocation {stable_pct:.1%} above target "
                        f"{target:.1%} but tranche ${usd_value:.2f} outside "
                        f"trade limits"
                    ),
                    metadata={"stable_pct": round(stable_pct, 4)},
                )
            ]

        # --- Case 2: stables UNDERWEIGHT -> de-risk SOL into stables -----------
        if stable_pct < target - REBALANCE_TOLERANCE:
            deficit_usd = target * nav - stable_usd
            sellable_usd = self._sol_usd_excess(portfolio)
            sell_usd = min(deficit_usd, sellable_usd, max_trade)
            if sell_usd >= cfg.min_swap_usd and portfolio.sol_price_usd > 0:
                sol_to_sell = sell_usd / portfolio.sol_price_usd
                sol_to_sell = min(
                    sol_to_sell, max(0.0, portfolio.sol - cfg.sol_reserve)
                )
                usd_value = sol_to_sell * portfolio.sol_price_usd
                if cfg.min_swap_usd <= usd_value <= max_trade + 1e-9:
                    return [
                        Action(
                            kind="swap",
                            reason=(
                                f"stable allocation {stable_pct:.1%} below target "
                                f"{target:.1%}; de-risk ${usd_value:.2f} of SOL "
                                f"into USDC"
                            ),
                            input_mint=WSOL_MINT,
                            output_mint=USDC_MINT,
                            amount_in=sol_to_sell,
                            usd_value=usd_value,
                            metadata={
                                "stable_pct": round(stable_pct, 4),
                                "target_stable_pct": target,
                                "mode": "de_risk_to_stable",
                            },
                        )
                    ]
            return [
                Action(
                    kind="hold",
                    reason=(
                        f"stable allocation {stable_pct:.1%} below target "
                        f"{target:.1%} but sellable SOL ${sellable_usd:.2f} "
                        f"cannot cover minimum trade"
                    ),
                    metadata={"stable_pct": round(stable_pct, 4)},
                )
            ]

        # --- Case 3: inside band -> hold --------------------------------------
        return [
            Action(
                kind="hold",
                reason=(
                    f"stable allocation {stable_pct:.1%} within band of target "
                    f"{target:.1%}"
                ),
                metadata={
                    "stable_pct": round(stable_pct, 4),
                    "target_stable_pct": target,
                },
            )
        ]
