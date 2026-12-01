# Demo walkthrough

A text/asciinema-style walkthrough of the agent running end-to-end.
All commands assume `pip install -e ".[dev]"` has been run.

## 1. Fresh paper wallet, single cycle

```console
$ capital-agent --reset --cycles 1 --interval 0
{
  "ts": "2026-12-01T15:09:02+00:00",
  "mode": "paper",
  "portfolio": {
    "total_usd": 1150.0,
    "sol": 1.0,
    "stable_usd": 1000.0,
    "stable_pct": 0.8696,
    "sol_price_usd": 150.0
  },
  "trades_today": 0,
  "actions": [
    {
      "kind": "swap",
      "reason": "stable allocation 87.0% above target 75.0%; DCA $13.75 of USDC into SOL",
      "input_mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
      "output_mint": "So11111111111111111111111111111111111111112",
      "amount_in": 13.75,
      "usd_value": 13.75,
      "metadata": {"stable_pct": 0.8696, "target_stable_pct": 0.75, "mode": "dca_into_sol"}
    }
  ],
  "executed": [
    {
      "status": "filled(simulated)",
      "trade": {
        "ts": "2026-12-01T15:09:03+00:00",
        "input_mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "output_mint": "So11111111111111111111111111111111111111112",
        "amount_in": 13.75,
        "amount_out": 0.09139166666666666,
        "usd_in": 13.75,
        "usd_out": 13.70875,
        "quote_source": "simulated",
        "price_impact_pct": 0.3,
        "route": "simulated-direct"
      }
    }
  ]
}
```

What happened: the agent observed the paper portfolio ($1000 USDC + 1 SOL ≈
$1150 NAV, 87% stable vs 75% target), decided to DCA 10% of the $193.75
surplus into SOL, fetched a quote (live Jupiter if reachable, otherwise the
conservative simulated quote), applied the fill to the ledger, and logged
the whole decision.

## 2. Multi-cycle run — convergence toward target

```console
$ capital-agent --cycles 3 --interval 0
```

```text
cycle 1: stable_pct 0.8696 -> swap  $13.75 USDC -> SOL   (filled)
cycle 2: stable_pct 0.8576 -> swap  $12.38 USDC -> SOL   (filled)
cycle 3: stable_pct 0.8469 -> swap  $11.14 USDC -> SOL   (filled)
```

Each tranche is `surplus × DCA_FRACTION`, so the stable share decays
toward the 75% target asymptotically — classic DCA behavior, fully
deterministic and auditable.

## 3. Ledger inspection

```console
$ capital-agent --report
{
  "wallet": "paper-wallet",
  "mode": "paper",
  "total_usd": 1149.92,
  "sol": 1.173665,
  "stable_usd": 973.87,
  "stable_pct": 0.8469,
  "trades": 3,
  "decisions_logged": 3,
  "recent_trades": [ ... ]
}
```

`state/ledger.json` persists balances and the append-only trade log, so the
run survives restarts.

## 4. Read-only mainnet observation

```console
$ capital-agent --wallet <SOLANA_ADDRESS> --cycles 2 --interval 10
```

The agent reads real SOL + SPL token balances over public RPC
(`getBalance`, `getTokenAccountsByOwner`), marks SOL to market via the
Jupiter price API, and logs the portfolio snapshot with `"mode":
"live-readonly"`. It still settles paper fills only — nothing is signed or
broadcast.

## 5. Test suite

```console
$ pytest -q
..................                                    [100%]
18 passed in 0.09s
```

Covers: hold/swap decision boundaries, DCA tranche math, max-trade cap,
gas-reserve protection, daily trade cap, minimum trade size, ledger
persistence round-trips, insufficient-balance rejection, and multi-cycle
agent runs with a mocked Jupiter client.
