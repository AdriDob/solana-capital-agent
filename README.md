# Solana Capital Agent

An **autonomous capital-management agent for Solana** — simulated-first,
with real on-chain observation. It runs a transparent treasury policy
(stablecoin yield routing + bounded SOL DCA), reads **real wallet
holdings** over public RPC, fetches real Jupiter swap quotes, maintains
an auditable paper-trading ledger, and logs every decision as a complete
JSON journal (observed state → decision → quote → fill → resulting state).

> **Safety:** this agent **never sends on-chain transactions and never asks
> for private keys.** In paper mode it simulates fills against live Jupiter
> quotes. In `--watch` mode it only *reads* public balances via RPC — no
> keys, no signing, nothing broadcast.

## Features

- **Agent loop**: observe → decide → quote → execute (simulated) → log → repeat
- **Real portfolio tracker** (`--watch`): fetches native SOL + *all* SPL
  token accounts for any Solana address via `getTokenAccountsByOwner`
  (both token programs), decodes amounts, maps mint→symbol, marks holdings
  to market with the Jupiter price API, and records a `holdings` snapshot
  in the ledger every cycle
- **Decision journal**: every cycle logs `observed_state` (real balances +
  prices) → `decision` (policy actions + reasons) → `executed` (the real
  Jupiter quote used) → `resulting_state` (ledger after the simulated fill)
- **Transparent strategy engine**: stablecoin-first treasury targeting
  `TARGET_STABLE_PCT` of NAV in USDC/USDT; surplus stables are DCA'd into SOL;
  underweight stables trigger de-risking SOL→USDC; SOL gas reserve always kept
- **Risk limits**: per-trade cap (`MAX_TRADE_PCT` of NAV), minimum trade size,
  daily trade cap, SOL reserve floor, Jupiter slippage bound
- **Real quotes**: uses the Jupiter swap quote API (`api.jup.ag/swap/v1`) —
  read-only; falls back to a conservative simulated quote (30 bps haircut)
  when the API is unreachable
- **Paper-trading ledger**: JSON-persisted balances + append-only trade log
  + holdings snapshots, with quote source, route, and price impact for
  every fill
- **Fully tested**: 30 pytest cases covering strategy math, risk gates,
  ledger persistence, portfolio parsing, the decision journal, and the
  `--watch` flow — all offline with mocked RPC/quotes

## Architecture

```
┌────────────┐   portfolio    ┌──────────────────┐   Action[]    ┌─────────────┐
│  Observer  │ ─────────────► │  StrategyEngine  │ ────────────► │   Quoter    │
│ (ledger or │  Portfolio     │  (deterministic  │               │ (Jupiter →  │
│  SolanaRPC │                │   policy + risk  │               │  simulated) │
│  read-only)│                │   gates)         │               └──────┬──────┘
└────────────┘                └──────────────────┘                      │ TradeQuote
                                                                        ▼
                                                              ┌──────────────────┐
                                                              │  Paper Ledger    │
                                                              │  (balances +     │
                                                              │   trade log)     │
                                                              └──────────────────┘
                                                                        │
                                                                        ▼
                                                              JSON decision log ──► stdout + state/ledger.json
```

| Module | Responsibility |
|---|---|
| `config.py` | Env-driven config; safe defaults for simulation |
| `models.py` | `Portfolio`, `TokenBalance`, `TradeQuote`, `Action` |
| `rpc.py` | Read-only Solana JSON-RPC: `getBalance`, token accounts, SOL price |
| `portfolio.py` | `PortfolioTracker`: all SPL holdings + batch USD prices → snapshots |
| `jupiter.py` | Jupiter `/quote` client (quotes only — never `/swap` or `/build`) |
| `strategy.py` | Deterministic policy + risk gates → `Action`s |
| `ledger.py` | Paper balances, trade log, holdings snapshots, JSON persistence |
| `agent.py` | The observe-decide-execute-log loop + decision journal |
| `cli.py` | `capital-agent` entrypoint |

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 3 simulated cycles, 5s apart (fresh $1000 USDC + 1 SOL paper wallet)
capital-agent --reset --cycles 3 --interval 5

# Watch it run continuously
capital-agent --interval 60

# Inspect the ledger
capital-agent --report
```

### Watch a real wallet (read-only)

```bash
capital-agent --watch <ANY_SOLANA_ADDRESS> --cycles 5 --interval 30
```

`--watch` (alias for the same thing as `--wallet`) runs the full agent
loop against **real on-chain state**: every cycle fetches the address's
actual SOL + SPL token balances, records a `holdings` snapshot in the
ledger, marks everything to market with live prices, and journals the
decision trace. On the first cycle the fresh paper wallet adopts the
observed SOL/stable balances so simulated fills settle realistically.
Nothing is signed or broadcast — see [`DEMO_RUN.md`](DEMO_RUN.md) for a
real run against a live exchange hot wallet and the committed
[`state/demo_ledger.json`](state/demo_ledger.json) it produced.

### Configuration

Copy `.env.example` to `.env` or use env vars / CLI flags:

| Variable | Default | Meaning |
|---|---|---|
| `SOLANA_RPC_URL` | `https://api.mainnet-beta.solana.com` | Public RPC endpoint |
| `JUPITER_QUOTE_URL` | `https://api.jup.ag/swap/v1/quote` | Jupiter quote API |
| `LEDGER_PATH` | `state/ledger.json` | Paper ledger location |
| `WALLET` | — | Solana address for read-only observation |
| `INITIAL_USDC` / `INITIAL_SOL` | `1000` / `1` | Paper wallet starting balances |
| `TARGET_STABLE_PCT` | `0.75` | Target stablecoin share of NAV |
| `MAX_TRADE_PCT` | `0.25` | Max single trade as fraction of NAV |
| `MIN_SWAP_USD` | `10` | Minimum trade size (USD) |
| `SOL_RESERVE` | `0.05` | SOL never touched (gas reserve) |
| `SLIPPAGE_BPS` | `50` | Jupiter quote slippage tolerance |
| `MAX_TRADES_PER_DAY` | `10` | Daily trade cap |
| `DCA_FRACTION` | `0.10` | Fraction of stable surplus DCA'd per cycle |
| `FALLBACK_SOL_PRICE` | `150` | SOL/USD used when price API is down |

### Read-only mainnet observation

```bash
capital-agent --wallet <ANY_SOLANA_ADDRESS> --cycles 5 --interval 30
# or equivalently:
capital-agent --watch <ANY_SOLANA_ADDRESS> --cycles 5 --interval 30
```

The agent fetches real SOL and **all** SPL token balances over public RPC
(`getBalance`, `getTokenAccountsByOwner` on both token programs), decodes
mint→amount, prices holdings via the Jupiter price API, and logs a full
`observed_state → decision → quote → fill → resulting_state` journal with
`"mode": "live-readonly"`. Holdings snapshots accumulate under
`holdings[]` in the ledger. Paper fills still settle against the paper
ledger — no funds move.

## Strategy policy (transparent)

Each cycle the engine computes `stable_pct = stable_usd / NAV`:

- **`stable_pct > target + 5%`** → surplus stables are DCA'd into SOL:
  `min(surplus × DCA_FRACTION, NAV × MAX_TRADE_PCT, stable balance)`,
  skipped if below `MIN_SWAP_USD`.
- **`stable_pct < target − 5%`** → de-risk: sell SOL above `SOL_RESERVE`
  into USDC until the band is restored (capped by `MAX_TRADE_PCT`).
- **Inside the band** → `hold`.
- **Any time** → `hold` if the daily trade cap is reached.

Every decision — including holds — is logged with the full portfolio
snapshot and reasoning, so the policy is fully auditable. Each journal
entry chains: `observed_state` (real on-chain holdings + prices) →
`decision` (actions + reasons) → `executed` (real Jupiter quote +
simulated fill) → `resulting_state` (ledger after settlement).

## Tests

```bash
pytest -q        # 30 tests: strategy math, risk gates, ledger, agent
                 # loop, portfolio parsing, decision journal, --watch flow
```

## Project layout

```
├── pyproject.toml
├── pytest.ini
├── requirements.txt
├── .env.example
├── src/capital_agent/     # agent package
├── tests/                 # pytest suite
├── state/                 # ledger output (gitignored)
├── README.md
├── DEMO.md
├── DEMO_RUN.md            # real-data run walkthrough
├── state/demo_ledger.json # committed ledger from that run
└── SUBMISSION.md
```

## Disclaimer

This is a simulation/decision-support tool for the Superteam Earn bounty.
It is not financial advice and is not configured to move real funds.
