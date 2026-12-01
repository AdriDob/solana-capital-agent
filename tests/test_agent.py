"""Agent-loop tests with mocked Jupiter + no network."""
import json

from capital_agent.agent import AgentDeps, CapitalAgent
from capital_agent.config import USDC_MINT, WSOL_MINT
from capital_agent.jupiter import JupiterClient
from capital_agent.ledger import Ledger
from capital_agent.strategy import StrategyEngine

from conftest import make_config


class FakeJupiter(JupiterClient):
    """Returns a deterministic quote or None; never hits network."""

    def __init__(self, config, fail=False):
        super().__init__(config)
        self.fail = fail
        self.calls = []

    def quote(self, input_mint, output_mint, amount_in, slippage_bps=None):
        self.calls.append((input_mint, output_mint, amount_in))
        if self.fail:
            return None
        from capital_agent.models import TradeQuote
        price_in = 1.0 if input_mint != WSOL_MINT else 150.0
        price_out = 150.0 if output_mint == WSOL_MINT else 1.0
        usd_in = amount_in * price_in
        amount_out = usd_in * 0.997 / price_out  # ~30bps haircut like sim
        return TradeQuote(
            input_mint=input_mint, output_mint=output_mint,
            amount_in=amount_in, amount_out=amount_out,
            price_usd_in=price_in, price_usd_out=price_out,
            price_impact_pct=0.3, route_summary="fake-route",
            source="jupiter",
        )


def build_agent(tmp_path, **cfg_overrides):
    cfg = make_config(ledger_path=str(tmp_path / "ledger.json"), **cfg_overrides)
    ledger = Ledger.load(cfg.ledger_path, cfg)
    jup = FakeJupiter(cfg)
    deps = AgentDeps(
        config=cfg,
        ledger=ledger,
        strategy=StrategyEngine(cfg),
        jupiter=jup,
        rpc=None,
    )
    return CapitalAgent(deps), ledger, jup


def test_step_holds_when_in_band(tmp_path):
    agent, ledger, jup = build_agent(tmp_path, initial_usdc=750.0, initial_sol=2.0)
    entry = agent.step()
    assert entry["mode"] == "paper"
    assert entry["actions"][0]["kind"] == "hold"
    assert jup.calls == []
    assert ledger.trades == []


def test_step_executes_dca_swap(tmp_path):
    agent, ledger, jup = build_agent(tmp_path, initial_usdc=1000.0, initial_sol=0.5)
    entry = agent.step()
    assert entry["actions"][0]["kind"] == "swap"
    assert len(entry["executed"]) == 1
    ex = entry["executed"][0]
    assert ex["status"] == "filled(simulated)"
    assert ex["trade"]["quote_source"] == "jupiter"
    assert len(ledger.trades) == 1
    # USDC decreased, SOL increased
    assert ledger.stables[USDC_MINT] < 1000.0
    assert ledger.sol > 0.5
    # Decision was persisted
    assert ledger.decisions[-1]["ts"] == entry["ts"]


def test_step_falls_back_to_simulated_quote(tmp_path):
    cfg_over = dict(initial_usdc=1000.0, initial_sol=0.5)
    cfg = make_config(ledger_path=str(tmp_path / "ledger.json"), **cfg_over)
    ledger = Ledger.load(cfg.ledger_path, cfg)
    jup = FakeJupiter(cfg, fail=True)
    deps = AgentDeps(config=cfg, ledger=ledger,
                     strategy=StrategyEngine(cfg), jupiter=jup, rpc=None)
    agent = CapitalAgent(deps)
    entry = agent.step()
    ex = entry["executed"][0]
    assert ex["status"] == "filled(simulated)"
    assert ex["trade"]["quote_source"] == "simulated"


def test_run_multiple_cycles(tmp_path):
    agent, ledger, jup = build_agent(tmp_path, initial_usdc=1000.0, initial_sol=0.5)
    agent.run(cycles=3, interval_s=0)
    assert len(ledger.decisions) == 3
    # Each cycle DCA's; stable_pct should drift toward target.
    p = ledger.portfolio()
    assert p.stable_pct < 0.95  # moved off the starting ~93%


def test_ledger_file_written(tmp_path):
    path = tmp_path / "ledger.json"
    agent, ledger, jup = build_agent(tmp_path, initial_usdc=1000.0, initial_sol=0.5)
    agent.step()
    assert path.exists()
    data = json.loads(path.read_text())
    assert "trades" in data and "decisions" in data
