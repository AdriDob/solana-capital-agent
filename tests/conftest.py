import pytest

from capital_agent.config import Config
from capital_agent.models import Portfolio, TokenBalance

WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


def make_config(**overrides) -> Config:
    cfg = Config(
        target_stable_pct=0.75,
        max_trade_pct=0.25,
        min_swap_usd=10.0,
        sol_reserve=0.05,
        dca_fraction=0.10,
        max_trades_per_day=10,
        fallback_sol_price=150.0,
        initial_usdc=1000.0,
        initial_sol=1.0,
        ledger_path="state/test-ledger.json",
    )
    for k, v in overrides.items():
        setattr(cfg, k, v)
    return cfg


def portfolio(sol: float, usdc: float, sol_price: float = 150.0) -> Portfolio:
    tokens = []
    if usdc > 0:
        tokens.append(
            TokenBalance(mint=USDC, symbol="USDC", amount=usdc, decimals=6, usd_price=1.0)
        )
    return Portfolio(
        wallet="paper-wallet",
        sol_lamports=int(sol * 1e9),
        sol_price_usd=sol_price,
        tokens=tokens,
        source="paper",
    )
