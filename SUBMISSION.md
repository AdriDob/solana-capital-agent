# Submission guide — Superteam Earn

Bounty: **Build an Autonomous Capital Agent on Solana & Compete for $500 in
Rewards** (OOBE Protocol)
Listing: <https://earn.superteam.fun/listings/build-an-autonomous-capital-agent-on-solana-and-compete-for-dollar500-in-rewards>
Deadline: **2026-12-24** · Reward: **500 USDC**

This repo is the complete entry. Follow these steps to submit.

## Step 1 — Push the repo to GitHub (public)

```bash
cd solana-capital-agent   # this directory
git init
git add -A
git commit -m "Autonomous capital agent for Solana — simulated-first MVP"
git branch -M main
git remote add origin https://github.com/<YOUR_USERNAME>/solana-capital-agent.git
git push -u origin main
```

Make sure the repo is **public** — judges need to read the code.

## Step 2 — Verify it runs (optional but recommended)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                                        # expect: 30 passed
capital-agent --reset --cycles 3 --interval 5    # live demo
capital-agent --watch <SOLANA_ADDR> --cycles 3   # real on-chain read-only
capital-agent --report                           # ledger summary
```

## Step 3 — Submit on earn.superteam.fun

1. Go to the listing URL above and click **"Apply"** / **"Submit"**.
2. Sign in / create a **Superteam Earn account** (email or wallet login —
   whichever the site offers).
3. When asked for project details, paste:

   - **Project name:** `Solana Capital Agent`
   - **GitHub repo URL:** `https://github.com/<YOUR_USERNAME>/solana-capital-agent`
   - **Live demo / video:** optional — a 1–2 min screen recording of
     `capital-agent --cycles 5` plus `--report` is plenty (see `DEMO.md`
     for the exact commands and expected output to record).
   - **Description** (paste/adapt):

     > An autonomous capital-management agent for Solana. It runs a
     > transparent treasury policy — stablecoin-first allocation with a
     > bounded SOL accumulator — observes real on-chain state (SOL + all
     > SPL token accounts) over public RPC, fetches live Jupiter swap quotes, enforces risk limits (per-trade
     > cap, daily trade cap, gas reserve), and settles simulated fills into
     > an auditable paper-trading ledger with a full JSON decision journal
     > (observed state → decision → real Jupiter quote → simulated fill →
     > resulting state). `--watch` tracks any Solana address read-only and
     > records holdings snapshots each cycle.
     > Simulated-first by design: it never signs transactions or asks for
     > keys. 30 passing tests cover the strategy engine, agent loop,
     > portfolio parsing, and the decision journal.

4. For **payout**, the form will ask you to connect a **Solana wallet**
   (Phantom/Solflare — the standard Superteam Earn flow). This is only for
   receiving the USDC reward; the agent itself never touches it.
5. Review and submit before **2026-12-24**.

## What the judges will see

- `README.md` — architecture diagram, module table, full config reference
- `src/capital_agent/` — clean, typed, documented Python package
- `tests/` — 30 passing tests (`pytest -q`)
- `DEMO.md` — exact commands + expected output for a reproducible demo
- `DEMO_RUN.md` + `state/demo_ledger.json` — a real run against a live exchange
  hot wallet: real balances, real prices, real Jupiter quotes, full journal
- `state/ledger.json` — generated when you run it; demonstrates the audit trail

## Notes

- No private keys, secrets, or funded wallets are required anywhere in this
  project — by design.
- If the listing asks for a specific track or sponsor (OOBE Protocol)
  question, answer truthfully based on the README; do not fabricate
  integrations that don't exist.
