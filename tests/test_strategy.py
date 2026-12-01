from capital_agent.config import USDC_MINT, WSOL_MINT
from capital_agent.strategy import StrategyEngine

from conftest import make_config, portfolio


def test_hold_when_empty():
    engine = StrategyEngine(make_config())
    p = portfolio(sol=0.0, usdc=0.0)
    actions = engine.decide(p, trades_today=0)
    assert actions[0].kind == "hold"


def test_hold_within_band():
    # 1000 USDC + 1 SOL @ $150 = $1150 NAV; stable = 87% -> above band actually.
    # Use 3 SOL ($450) + $600 USDC = $1050, stable 57% -> below band.
    # For inside band: $750 USDC + 2 SOL ($300) = $1050, stable 71.4% -> inside.
    engine = StrategyEngine(make_config())
    p = portfolio(sol=2.0, usdc=750.0)
    actions = engine.decide(p, trades_today=0)
    assert actions[0].kind == "hold"
    assert "within band" in actions[0].reason


def test_dca_into_sol_when_stables_overweight():
    # $1000 USDC + 0.5 SOL ($75) = $1075; stable 93% >> 80% band edge.
    engine = StrategyEngine(make_config())
    p = portfolio(sol=0.5, usdc=1000.0)
    actions = engine.decide(p, trades_today=0)
    assert len(actions) == 1
    a = actions[0]
    assert a.kind == "swap"
    assert a.input_mint == USDC_MINT
    assert a.output_mint == WSOL_MINT
    assert a.metadata["mode"] == "dca_into_sol"
    # tranche = min(surplus*0.10, stable, max_trade=268.75)
    # surplus = 1000 - 0.75*1075 = 193.75 -> tranche = 19.375
    assert abs(a.usd_value - 19.375) < 0.01


def test_dca_respects_max_trade_cap():
    # Tighten max_trade_pct so the cap binds before surplus*dca_fraction.
    engine = StrategyEngine(make_config(max_trade_pct=0.01))
    p = portfolio(sol=0.5, usdc=10000.0)
    actions = engine.decide(p, trades_today=0)
    a = actions[0]
    assert a.kind == "swap"
    # NAV = 10075; max_trade = 100.75; surplus*0.1 = 244.4 -> capped.
    assert abs(a.usd_value - 100.75) < 0.01


def test_de_risk_when_stables_underweight():
    # $200 USDC + 5 SOL ($750) = $950; stable 21% << 70% band edge.
    engine = StrategyEngine(make_config())
    p = portfolio(sol=5.0, usdc=200.0)
    actions = engine.decide(p, trades_today=0)
    a = actions[0]
    assert a.kind == "swap"
    assert a.input_mint == WSOL_MINT
    assert a.output_mint == USDC_MINT
    assert a.metadata["mode"] == "de_risk_to_stable"
    # deficit = 0.75*950 - 200 = 512.5; sellable = (5-0.05)*150 = 742.5
    # max_trade = 237.5 -> sell 237.5 USD -> 1.5833 SOL
    assert abs(a.usd_value - 237.5) < 0.01
    assert a.amount_in <= 5.0 - 0.05 + 1e-9


def test_never_sells_gas_reserve():
    engine = StrategyEngine(make_config(sol_reserve=0.5))
    p = portfolio(sol=0.6, usdc=10.0)  # almost all SOL, stables ~5.5%
    actions = engine.decide(p, trades_today=0)
    a = actions[0]
    if a.kind == "swap" and a.input_mint == WSOL_MINT:
        assert a.amount_in <= 0.1 + 1e-9


def test_daily_trade_cap_blocks_trading():
    engine = StrategyEngine(make_config())
    p = portfolio(sol=0.5, usdc=1000.0)  # would DCA
    actions = engine.decide(p, trades_today=10)
    assert actions[0].kind == "hold"
    assert "daily trade cap" in actions[0].reason


def test_min_swap_blocks_tiny_trades():
    # Stable overweight but surplus*0.1 < $10.
    # NAV ~ $1000: need surplus < $100 while stable_pct > 80%.
    # $850 USDC + ~1 SOL ($150) = $1000; stable 85%; surplus=100 -> tranche=10 boundary.
    # Use $840 + $160 sol -> stable 84%, surplus 90 -> tranche 9 < 10.
    engine = StrategyEngine(make_config())
    p = portfolio(sol=160.0 / 150.0, usdc=840.0)
    actions = engine.decide(p, trades_today=0)
    assert actions[0].kind == "hold"


def test_empty_stables_hold_when_overweight():
    engine = StrategyEngine(make_config())
    p = portfolio(sol=0.0, usdc=0.0)
    actions = engine.decide(p, trades_today=0)
    assert actions[0].kind == "hold"
