"""Read-only Solana RPC client: balances + SPL token accounts.

Only uses public, read-only JSON-RPC methods. Never signs or sends transactions.
"""
from __future__ import annotations

import requests

from .config import Config, STABLE_MINTS
from .models import Portfolio, TokenBalance

TOKEN_PROGRAM_ID = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
LAMPORTS_PER_SOL = 1e9


class SolanaRPCError(Exception):
    pass


class SolanaRPC:
    def __init__(self, config: Config):
        self.config = config
        self.session = requests.Session()

    def _call(self, method: str, params: list) -> dict:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": method,
            "params": params,
        }
        try:
            resp = self.session.post(
                self.config.rpc_url,
                json=payload,
                timeout=self.config.quote_timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as e:
            raise SolanaRPCError(f"RPC {method} failed: {e}") from e
        if "error" in data:
            raise SolanaRPCError(f"RPC {method} error: {data['error']}")
        return data["result"]

    def call(self, method: str, params: list) -> dict:
        """Public read-only JSON-RPC call (used by portfolio tracker too)."""
        return self._call(method, params)

    def get_balance(self, wallet: str) -> int:
        result = self._call("getBalance", [wallet])
        return int(result["value"])

    def get_token_accounts(self, wallet: str) -> list[dict]:
        """Return parsed token accounts for known stable mints."""
        result = self._call(
            "getTokenAccountsByOwner",
            [
                wallet,
                {"programId": TOKEN_PROGRAM_ID},
                {
                    "encoding": "jsonParsed",
                    "commitment": "confirmed",
                },
            ],
        )
        accounts = []
        for acc in result.get("value", []):
            info = acc.get("account", {}).get("data", {}).get("parsed", {}).get("info", {})
            mint = info.get("mint")
            if mint not in STABLE_MINTS:
                continue
            amount_raw = info.get("tokenAmount", {}).get("amount", "0")
            decimals = int(info.get("tokenAmount", {}).get("decimals", 6))
            try:
                amount = int(amount_raw) / (10 ** decimals)
            except ValueError:
                amount = 0.0
            if amount <= 0:
                continue
            accounts.append(
                {
                    "mint": mint,
                    "symbol": STABLE_MINTS[mint],
                    "amount": amount,
                    "decimals": decimals,
                }
            )
        return accounts

    def get_sol_price_usd(self, sol_amount: float) -> float | None:
        """Estimate SOL/USD via the Jupiter price API.

        Returns None when the price API is unreachable so callers can keep
        the last known good price instead of stamping the fallback.
        """
        if sol_amount <= 0:
            return self.config.fallback_sol_price
        try:
            resp = self.session.get(
                "https://lite-api.jup.ag/price/v3",
                params={"ids": "So11111111111111111111111111111111111111112"},
                timeout=self.config.quote_timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
            price = float(data["So11111111111111111111111111111111111111112"]["usdPrice"])
            if price > 0:
                return price
        except (requests.RequestException, KeyError, ValueError, TypeError):
            pass
        return None

    def fetch_portfolio(self, wallet: str) -> Portfolio:
        lamports = self.get_balance(wallet)
        sol = lamports / LAMPORTS_PER_SOL
        sol_price = self.get_sol_price_usd(sol) or self.config.fallback_sol_price
        tokens = []
        for t in self.get_token_accounts(wallet):
            # Stablecoins are treated as $1 for portfolio math.
            tokens.append(
                TokenBalance(
                    mint=t["mint"],
                    symbol=t["symbol"],
                    amount=t["amount"],
                    decimals=t["decimals"],
                    usd_price=1.0,
                )
            )
        return Portfolio(
            wallet=wallet,
            sol_lamports=lamports,
            sol_price_usd=sol_price,
            tokens=tokens,
            source="rpc",
        )
