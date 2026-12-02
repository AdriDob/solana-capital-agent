"""CLI entry point.

Usage:
  python -m capital_agent --cycles 3 --interval 5
  python -m capital_agent --wallet <SOLANA_ADDR> --cycles 1   # read-only observe
  python -m capital_agent --reset                              # fresh paper wallet
  python -m capital_agent --report                             # print ledger summary
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .agent import AgentDeps, CapitalAgent
from .config import Config
from .jupiter import JupiterClient
from .ledger import Ledger
from .portfolio import PortfolioTracker
from .rpc import SolanaRPC
from .strategy import StrategyEngine


def build_agent(config: Config) -> CapitalAgent:
    ledger = Ledger.load(config.ledger_path, config)
    rpc = SolanaRPC(config) if config.wallet else None
    deps = AgentDeps(
        config=config,
        ledger=ledger,
        strategy=StrategyEngine(config),
        jupiter=JupiterClient(config),
        rpc=rpc,
        tracker=PortfolioTracker(config, rpc=rpc) if config.wallet else None,
    )
    return CapitalAgent(deps)


def print_report(config: Config) -> None:
    ledger = Ledger.load(config.ledger_path, config)
    p = ledger.portfolio()
    latest_holdings = ledger.holdings[-1] if ledger.holdings else None
    recent_decisions = []
    for d in ledger.decisions[-5:]:
        recent_decisions.append(
            {
                "ts": d.get("ts"),
                "mode": d.get("mode"),
                "actions": [
                    {"kind": a.get("kind"), "reason": a.get("reason")}
                    for a in d.get("actions", [])
                ],
                "executed": [
                    {
                        "status": e.get("status"),
                        "quote_source": (e.get("quote") or {}).get("source"),
                    }
                    for e in d.get("executed", [])
                ],
            }
        )
    print(
        json.dumps(
            {
                "wallet": p.wallet,
                "mode": p.source,
                "total_usd": round(p.total_usd, 2),
                "sol": round(p.sol, 6),
                "sol_price_usd": round(p.sol_price_usd, 2),
                "stable_usd": round(p.stable_usd, 2),
                "stable_pct": round(p.stable_pct, 4),
                "trades": len(ledger.trades),
                "decisions_logged": len(ledger.decisions),
                "holdings_snapshots": len(ledger.holdings),
                "latest_holdings": latest_holdings,
                "recent_decisions": recent_decisions,
                "recent_trades": [t.to_dict() for t in ledger.trades[-5:]],
            },
            indent=2,
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="capital-agent")
    parser.add_argument("--cycles", type=int, default=None,
                        help="number of agent cycles (default: run forever)")
    parser.add_argument("--interval", type=float, default=60.0,
                        help="seconds between cycles (default 60)")
    parser.add_argument("--wallet", type=str, default=None,
                        help="Solana address to observe read-only (overrides env)")
    parser.add_argument("--watch", type=str, default=None, metavar="ADDRESS",
                        help="watch a Solana address read-only: fetch real "
                             "on-chain holdings each cycle and record them "
                             "in the ledger (no keys, no signing)")
    parser.add_argument("--ledger", type=str, default=None,
                        help="path to paper ledger JSON (overrides env)")
    parser.add_argument("--target-stable-pct", type=float, default=None)
    parser.add_argument("--max-trade-pct", type=float, default=None)
    parser.add_argument("--initial-usdc", type=float, default=None)
    parser.add_argument("--initial-sol", type=float, default=None)
    parser.add_argument("--reset", action="store_true",
                        help="delete ledger and start fresh")
    parser.add_argument("--report", action="store_true",
                        help="print ledger summary and exit")
    args = parser.parse_args(argv)

    if args.reset and args.ledger:
        if os.path.exists(args.ledger):
            os.remove(args.ledger)
    elif args.reset:
        path = os.environ.get("LEDGER_PATH", "state/ledger.json")
        if os.path.exists(path):
            os.remove(path)

    config = Config.from_env()
    watch = args.watch or args.wallet
    if watch:
        config.wallet = watch
    if args.ledger:
        config.ledger_path = args.ledger
    if args.target_stable_pct is not None:
        config.target_stable_pct = args.target_stable_pct
    if args.max_trade_pct is not None:
        config.max_trade_pct = args.max_trade_pct
    if args.initial_usdc is not None:
        config.initial_usdc = args.initial_usdc
    if args.initial_sol is not None:
        config.initial_sol = args.initial_sol

    if args.report:
        print_report(config)
        return 0

    agent = build_agent(config)
    agent.run(cycles=args.cycles, interval_s=args.interval)
    return 0


if __name__ == "__main__":
    sys.exit(main())
