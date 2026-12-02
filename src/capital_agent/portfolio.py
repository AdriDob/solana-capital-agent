"""Real portfolio tracker: on-chain holdings via public RPC (read-only).

Fetches native SOL plus ALL SPL token accounts for a wallet — not just
stablecoins — and marks them to market with the Jupiter price API where
possible. Only public read methods are used; nothing is signed or sent.
"""
from __future__ import annotations

import requests

from .config import Config, STABLE_MINTS, USDC_MINT, USDT_MINT, WSOL_MINT
from .models import Portfolio, TokenBalance
from .rpc import LAMPORTS_PER_SOL, SolanaRPC

TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM_ID = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
PRICE_API_URL = "https://lite-api.jup.ag/price/v3"
MAX_PRICED_MINTS = 20

KNOWN_MINTS = {
    WSOL_MINT: ("SOL", 9),
    USDC_MINT: ("USDC", 6),
    USDT_MINT: ("USDT", 6),
}
STABLE_MINT_SET = set(STABLE_MINTS)

# Cap on token rows kept in journals/ledger snapshots. Watched wallets
# (e.g. exchange hot wallets) can hold thousands of dust airdrop accounts;
# the long tail is counted, not stored.
HOLDINGS_SUMMARY_LIMIT = 50


def summarize_tokens(tokens: list[dict], limit: int = HOLDINGS_SUMMARY_LIMIT):
    """Top-`limit` tokens by usd_value (known stables always kept).

    Returns (kept_tokens_sorted_desc, total_token_count).
    """
    ordered = sorted(tokens, key=lambda t: t.get("usd_value", 0.0), reverse=True)
    kept = ordered[:limit]
    have = {t.get("mint") for t in kept}
    kept += [t for t in ordered[limit:] if t.get("mint") in STABLE_MINT_SET
             and t.get("mint") not in have]
    kept.sort(key=lambda t: t.get("usd_value", 0.0), reverse=True)
    return kept, len(tokens)


def parse_token_accounts(value: list[dict]) -> dict[str, dict]:
    """Decode a getTokenAccountsByOwner jsonParsed `value` list.

    Returns {mint: {"mint", "amount", "decimals"}} with amounts summed
    across duplicate token accounts. Zero/empty/malformed entries skipped.
    """
    holdings: dict[str, dict] = {}
    for acc in value or []:
        info = (
            acc.get("account", {})
            .get("data", {})
            .get("parsed", {})
            .get("info", {})
        )
        mint = info.get("mint")
        if not mint:
            continue
        ta = info.get("tokenAmount", {}) or {}
        try:
            decimals = int(ta.get("decimals", 0))
            raw = ta.get("amount", "0")
            amount = int(raw) / (10 ** decimals) if raw else 0.0
        except (TypeError, ValueError):
            continue
        if amount <= 0:
            continue
        slot = holdings.setdefault(
            mint, {"mint": mint, "amount": 0.0, "decimals": decimals}
        )
        slot["amount"] += amount
    return holdings


def portfolio_from_snapshot(snapshot: dict) -> Portfolio:
    """Build a Portfolio view from a fetch_snapshot() result."""
    tokens = [
        TokenBalance(
            mint=t["mint"],
            symbol=t["symbol"],
            amount=t["amount"],
            decimals=t["decimals"],
            usd_price=t.get("usd_price", 0.0),
        )
        for t in snapshot.get("tokens", [])
    ]
    return Portfolio(
        wallet=snapshot["wallet"],
        sol_lamports=int(snapshot.get("sol_lamports", 0)),
        sol_price_usd=float(snapshot.get("sol_price_usd", 0.0)),
        tokens=tokens,
        source="rpc",
    )


class PortfolioTracker:
    """Fetches real on-chain holdings for a Solana address (read-only)."""

    def __init__(self, config: Config, rpc: SolanaRPC | None = None):
        self.config = config
        self.rpc = rpc or SolanaRPC(config)
        self.session = requests.Session()

    def fetch_holdings(self, wallet: str) -> list[dict]:
        """All SPL token balances for `wallet`, merged by mint."""
        merged: dict[str, dict] = {}
        for program in (TOKEN_PROGRAM_ID, TOKEN_2022_PROGRAM_ID):
            result = self.rpc.call(
                "getTokenAccountsByOwner",
                [
                    wallet,
                    {"programId": program},
                    {"encoding": "jsonParsed", "commitment": "confirmed"},
                ],
            )
            for mint, h in parse_token_accounts(result.get("value", [])).items():
                if mint in merged:
                    merged[mint]["amount"] += h["amount"]
                else:
                    merged[mint] = h
        out = []
        for mint, h in merged.items():
            symbol, known_decimals = KNOWN_MINTS.get(mint, (mint[:4], None))
            out.append(
                {
                    "mint": mint,
                    "symbol": symbol,
                    "amount": h["amount"],
                    "decimals": known_decimals or h["decimals"],
                }
            )
        return out

    def price_usd_map(self, mints: list[str]) -> dict[str, float]:
        """Batch USD prices from the Jupiter price API; {} on failure."""
        mints = [m for m in dict.fromkeys(mints) if m][:MAX_PRICED_MINTS]
        if not mints:
            return {}
        try:
            resp = self.session.get(
                PRICE_API_URL,
                params={"ids": ",".join(mints)},
                timeout=self.config.quote_timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError):
            return {}
        prices = {}
        for m in mints:
            try:
                price = float(data[m]["usdPrice"])
            except (KeyError, TypeError, ValueError):
                continue
            if price > 0:
                prices[m] = price
        return prices

    def fetch_snapshot(self, wallet: str) -> dict:
        """Point-in-time holdings: SOL + all SPL tokens, priced where possible."""
        lamports = self.rpc.get_balance(wallet)
        holdings = self.fetch_holdings(wallet)
        prices = self.price_usd_map([WSOL_MINT] + [h["mint"] for h in holdings])
        sol_price = prices.get(WSOL_MINT) or self.config.fallback_sol_price
        for h in holdings:
            if h["mint"] in STABLE_MINT_SET:
                h["usd_price"] = 1.0
            else:
                h["usd_price"] = prices.get(h["mint"], 0.0)
            h["usd_value"] = h["amount"] * h["usd_price"]
        return {
            "wallet": wallet,
            "sol_lamports": lamports,
            "sol": lamports / LAMPORTS_PER_SOL,
            "sol_price_usd": sol_price,
            "tokens": holdings,
        }
