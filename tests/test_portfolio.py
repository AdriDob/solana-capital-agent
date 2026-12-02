"""Portfolio tracker tests with mocked RPC/price responses (no network)."""
import json

import pytest

import capital_agent.cli as cli
from capital_agent.agent import AgentDeps, CapitalAgent
from capital_agent.config import USDC_MINT, USDT_MINT, WSOL_MINT
from capital_agent.jupiter import JupiterClient
from capital_agent.ledger import Ledger
from capital_agent.models import TradeQuote
from capital_agent.portfolio import (
    PortfolioTracker,
    parse_token_accounts,
    portfolio_from_snapshot,
)
from capital_agent.rpc import SolanaRPCError
from capital_agent.strategy import StrategyEngine

from conftest import make_config

RAND_MINT = "RandMint1111111111111111111111111111111111"


def token_account(mint: str, amount_raw: str, decimals: int) -> dict:
    """Fabricate one jsonParsed getTokenAccountsByOwner entry."""
    return {
        "account": {
            "data": {
                "parsed": {
                    "info": {
                        "mint": mint,
                        "tokenAmount": {
                            "amount": amount_raw,
                            "decimals": decimals,
                            "uiAmount": int(amount_raw) / (10 ** decimals),
                        },
                    }
                }
            }
        }
    }


# ---- parsing ---------------------------------------------------------------


def test_parse_token_accounts_decodes_amounts():
    value = [
        token_account(USDC_MINT, "2500000", 6),   # 2.5 USDC
        token_account(RAND_MINT, "42000000", 6),  # 42 RAND
    ]
    holdings = parse_token_accounts(value)
    assert holdings[USDC_MINT]["amount"] == pytest.approx(2.5)
    assert holdings[USDC_MINT]["decimals"] == 6
    assert holdings[RAND_MINT]["amount"] == pytest.approx(42.0)


def test_parse_token_accounts_sums_duplicate_mints():
    value = [
        token_account(USDC_MINT, "1000000", 6),
        token_account(USDC_MINT, "500000", 6),
    ]
    holdings = parse_token_accounts(value)
    assert holdings[USDC_MINT]["amount"] == pytest.approx(1.5)


def test_parse_token_accounts_skips_zero_and_malformed():
    value = [
        token_account(USDC_MINT, "0", 6),
        {"account": {"data": {"parsed": {"info": {}}}}},
        {"account": {"data": {"parsed": {"info": {"mint": USDT_MINT,
                                               "tokenAmount": {"amount": "bad"}}}}}},
        token_account(USDT_MINT, "1000000", 6),
    ]
    holdings = parse_token_accounts(value)
    assert list(holdings) == [USDT_MINT]
    assert holdings[USDT_MINT]["amount"] == pytest.approx(1.0)


# ---- tracker with fake RPC -------------------------------------------------


class FakeRPC:
    """Stands in for SolanaRPC: canned balance + token accounts."""

    def __init__(self, lamports: int, accounts: list[dict]):
        self._lamports = lamports
        self._accounts = accounts
        self.calls = []

    def get_balance(self, wallet: str) -> int:
        return self._lamports

    def call(self, method: str, params: list) -> dict:
        self.calls.append((method, params))
        if method == "getTokenAccountsByOwner":
            # Serve accounts on first call, empty on second (Token-2022).
            if len([c for c in self.calls if c[0] == method]) == 1:
                return {"value": self._accounts}
            return {"value": []}
        return {}


class FakeTracker(PortfolioTracker):
    """PortfolioTracker with canned prices — never hits the network."""

    def __init__(self, config, rpc):
        super().__init__(config, rpc=rpc)
        self.snapshots = []

    def price_usd_map(self, mints):
        return {WSOL_MINT: 200.0, USDC_MINT: 1.0, USDT_MINT: 1.0}

    def fetch_snapshot(self, wallet):
        snap = super().fetch_snapshot(wallet)
        self.snapshots.append(snap)
        return snap


def make_tracker(tmp_path, lamports=5 * 10**9, accounts=None):
    cfg = make_config(ledger_path=str(tmp_path / "l.json"), wallet="WatchAddr")
    rpc = FakeRPC(lamports, accounts if accounts is not None else [
        token_account(USDC_MINT, "10000000", 6),  # 10 USDC
        token_account(RAND_MINT, "5000000", 6),   # 5 RAND
    ])
    return FakeTracker(cfg, rpc), cfg, rpc


def test_fetch_snapshot_real_holdings(tmp_path):
    tracker, cfg, rpc = make_tracker(tmp_path)
    snap = tracker.fetch_snapshot("WatchAddr")
    assert snap["wallet"] == "WatchAddr"
    assert snap["sol_lamports"] == 5 * 10**9
    assert snap["sol"] == pytest.approx(5.0)
    assert snap["sol_price_usd"] == 200.0
    by_mint = {t["mint"]: t for t in snap["tokens"]}
    assert by_mint[USDC_MINT]["symbol"] == "USDC"
    assert by_mint[USDC_MINT]["usd_price"] == 1.0
    assert by_mint[RAND_MINT]["symbol"] == RAND_MINT[:4]
    assert by_mint[RAND_MINT]["usd_price"] == 0.0  # unpriced -> raw mint kept
    # Both token programs queried
    programs = {c[1][1]["programId"] for c in rpc.calls if c[0] == "getTokenAccountsByOwner"}
    assert len(programs) == 2


def test_portfolio_from_snapshot(tmp_path):
    tracker, cfg, _ = make_tracker(tmp_path)
    snap = tracker.fetch_snapshot("WatchAddr")
    p = portfolio_from_snapshot(snap)
    assert p.source == "rpc"
    assert p.sol == pytest.approx(5.0)
    assert p.sol_usd == pytest.approx(1000.0)
    assert p.stable_usd == pytest.approx(10.0)


# ---- agent --watch flow -----------------------------------------------------


class FakeJupiter(JupiterClient):
    def __init__(self, config):
        super().__init__(config)

    def quote(self, input_mint, output_mint, amount_in, slippage_bps=None):
        return TradeQuote(
            input_mint=input_mint, output_mint=output_mint,
            amount_in=amount_in, amount_out=amount_in * 0.997,
            price_usd_in=1.0, price_usd_out=1.0,
            price_impact_pct=0.3, route_summary="fake",
            source="jupiter",
        )


def build_watch_agent(tmp_path, **cfg_overrides):
    tracker, cfg, _ = make_tracker(tmp_path, **cfg_overrides.pop("tracker_args", {}))
    for k, v in cfg_overrides.items():
        setattr(cfg, k, v)
    ledger = Ledger.load(cfg.ledger_path, cfg)
    deps = AgentDeps(
        config=cfg, ledger=ledger, strategy=StrategyEngine(cfg),
        jupiter=FakeJupiter(cfg), rpc=None, tracker=tracker,
    )
    return CapitalAgent(deps), ledger, tracker


def test_watch_cycle_records_holdings_and_journal(tmp_path):
    # 5 SOL @ $200 = $1000, 10 USDC -> stable ~1% -> de-risk SOL -> USDC.
    agent, ledger, tracker = build_watch_agent(
        tmp_path, tracker_args={"lamports": 5 * 10**9,
                                "accounts": [token_account(USDC_MINT, "10000000", 6)]},
    )
    entry = agent.step()
    assert entry["mode"] == "live-readonly"
    # Paper wallet adopted the observed on-chain balances (then traded).
    assert ledger.wallet == "WatchAddr"
    assert ledger.holdings[0]["sol_lamports"] == 5 * 10**9
    assert ledger.sol == pytest.approx(3.7375)  # 5.0 minus simulated sale
    assert ledger.stables[USDC_MINT] > 10.0     # USDC output landed
    # Holdings snapshot recorded.
    assert len(ledger.holdings) == 1
    assert ledger.holdings[0]["wallet"] == "WatchAddr"
    assert ledger.holdings[0]["tokens"][0]["mint"] == USDC_MINT
    # Journal structure: observed -> decision -> quote -> fill -> resulting.
    obs = entry["observed_state"]
    assert obs["source"] == "rpc" and obs["wallet"] == "WatchAddr"
    assert obs["sol"] == pytest.approx(5.0)
    assert obs["holdings"][0]["symbol"] == "USDC"
    assert entry["decision"]["actions"] == entry["actions"]
    ex = entry["executed"][0]
    assert ex["status"] == "filled(simulated)"
    assert ex["quote"]["source"] == "jupiter"
    assert ex["trade"]["quote_source"] == "jupiter"
    rs = entry["resulting_state"]
    assert rs["wallet"] == "WatchAddr"
    assert rs["sol"] < 5.0  # SOL was sold into USDC
    assert rs["total_usd"] > 0
    assert rs["trades"] == 1


def test_watch_cycle_hold_journals_quote_free_decision(tmp_path):
    # Balanced book: 3 SOL ($600) + $1900 USDC -> stable ~76% inside band.
    accounts = [token_account(USDC_MINT, "1900000000", 6)]
    agent, ledger, _ = build_watch_agent(
        tmp_path,
        tracker_args={"lamports": 3 * 10**9, "accounts": accounts},
    )
    entry = agent.step()
    assert entry["actions"][0]["kind"] == "hold"
    assert entry["executed"] == []
    assert entry["observed_state"]["holdings"][0]["amount"] == pytest.approx(1900.0)
    assert entry["resulting_state"]["trades"] == 0
    assert len(ledger.holdings) == 1


def test_paper_mode_journal_has_holdings_and_resulting_state(tmp_path):
    cfg = make_config(ledger_path=str(tmp_path / "l.json"),
                      initial_usdc=1000.0, initial_sol=0.5)
    ledger = Ledger.load(cfg.ledger_path, cfg)
    deps = AgentDeps(config=cfg, ledger=ledger, strategy=StrategyEngine(cfg),
                     jupiter=FakeJupiter(cfg), rpc=None, tracker=None)
    entry = CapitalAgent(deps).step()
    assert entry["mode"] == "paper"
    assert entry["observed_state"]["holdings"][0]["symbol"] == "USDC"
    assert entry["executed"][0]["quote"]["source"] == "jupiter"
    assert "resulting_state" in entry


def test_tracker_rpc_failure_falls_back(tmp_path):
    class FailingRPC(FakeRPC):
        def get_balance(self, wallet):
            raise SolanaRPCError("boom")

    cfg = make_config(ledger_path=str(tmp_path / "l.json"), wallet="WatchAddr")
    tracker = FakeTracker(cfg, FailingRPC(0, []))
    ledger = Ledger.load(cfg.ledger_path, cfg)
    deps = AgentDeps(config=cfg, ledger=ledger, strategy=StrategyEngine(cfg),
                     jupiter=FakeJupiter(cfg), rpc=None, tracker=tracker)
    entry = CapitalAgent(deps).step()
    assert entry["mode"] == "paper"
    assert ledger.decisions[-2].get("event") == "rpc_fallback" or any(
        d.get("event") == "rpc_fallback" for d in ledger.decisions
    )


# ---- CLI --watch ------------------------------------------------------------


def test_watch_flag_sets_wallet(monkeypatch, tmp_path):
    captured = {}

    class StubAgent:
        def run(self, cycles=None, interval_s=60.0, max_cycles=None):
            captured["cycles"] = cycles

    def fake_build(config):
        captured["wallet"] = config.wallet
        captured["ledger"] = config.ledger_path
        return StubAgent()

    monkeypatch.setattr(cli, "build_agent", fake_build)
    rc = cli.main([
        "--watch", "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM",
        "--cycles", "2", "--ledger", str(tmp_path / "demo.json"),
    ])
    assert rc == 0
    assert captured["wallet"] == "9WzDXwBbmkg8ZTbNMqUxvQRAyrZzDsGYdLVL9zYtAWWM"
    assert captured["cycles"] == 2
