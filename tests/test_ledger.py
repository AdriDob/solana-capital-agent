import json
import os

from capital_agent.config import USDC_MINT, WSOL_MINT
from capital_agent.ledger import Ledger
from capital_agent.models import TradeQuote

from conftest import make_config


def test_ledger_initial_balances(tmp_path):
    cfg = make_config(ledger_path=str(tmp_path / "l.json"),
                      initial_usdc=500.0, initial_sol=2.0)
    ledger = Ledger.load(cfg.ledger_path, cfg)
    p = ledger.portfolio()
    assert abs(p.sol - 2.0) < 1e-9
    assert abs(p.stable_usd - 500.0) < 1e-9
    assert p.total_usd == 500.0 + 2.0 * 150.0


def test_ledger_persistence_roundtrip(tmp_path):
    path = str(tmp_path / "l.json")
    cfg = make_config(ledger_path=path)
    ledger = Ledger.load(path, cfg)
    ledger.apply_quote(TradeQuote(
        input_mint=USDC_MINT, output_mint=WSOL_MINT,
        amount_in=100.0, amount_out=0.66,
        price_usd_in=1.0, price_usd_out=150.0,
        source="simulated", route_summary="simulated-direct",
    ))
    ledger.save(path)

    ledger2 = Ledger.load(path, cfg)
    assert len(ledger2.trades) == 1
    assert abs(ledger2.sol - (1.0 + 0.66)) < 1e-9
    assert abs(ledger2.stables[USDC_MINT] - 900.0) < 1e-9
    assert ledger2.trades[0].quote_source == "simulated"


def test_apply_quote_rejects_insufficient_balance(tmp_path):
    cfg = make_config(ledger_path=str(tmp_path / "l.json"))
    ledger = Ledger.load(cfg.ledger_path, cfg)
    try:
        ledger.apply_quote(TradeQuote(
            input_mint=USDC_MINT, output_mint=WSOL_MINT,
            amount_in=99999.0, amount_out=1.0,
            price_usd_in=1.0, price_usd_out=150.0,
            source="simulated",
        ))
    except ValueError as e:
        assert "insufficient" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_trades_today_counts_only_today(tmp_path):
    cfg = make_config(ledger_path=str(tmp_path / "l.json"))
    ledger = Ledger.load(cfg.ledger_path, cfg)
    assert ledger.trades_today() == 0
    ledger.apply_quote(TradeQuote(
        input_mint=USDC_MINT, output_mint=WSOL_MINT,
        amount_in=50.0, amount_out=0.33,
        price_usd_in=1.0, price_usd_out=150.0,
        source="simulated",
    ))
    assert ledger.trades_today() == 1
