"""Jupiter quote client (read-only quote endpoint — no transactions).

`quote` only fetches a route; it never builds or sends a transaction.
"""
from __future__ import annotations

import requests

from .config import Config
from .models import TradeQuote

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
WSOL_MINT = "So11111111111111111111111111111111111111112"
MINT_DECIMALS = {USDC_MINT: 6, WSOL_MINT: 9}


class JupiterError(Exception):
    pass


class JupiterClient:
    def __init__(self, config: Config):
        self.config = config
        self.session = requests.Session()

    def quote(
        self,
        input_mint: str,
        output_mint: str,
        amount_in: float,
        slippage_bps: int | None = None,
    ) -> TradeQuote | None:
        """Fetch a quote. Returns None on any failure (caller falls back to sim)."""
        decimals_in = MINT_DECIMALS.get(input_mint)
        if decimals_in is None:
            return None
        amount_raw = int(amount_in * (10 ** decimals_in))
        if amount_raw <= 0:
            return None
        try:
            resp = self.session.get(
                self.config.jupiter_quote_url,
                params={
                    "inputMint": input_mint,
                    "outputMint": output_mint,
                    "amount": str(amount_raw),
                    "slippageBps": str(slippage_bps or self.config.slippage_bps),
                    "onlyDirectRoutes": "false",
                },
                timeout=self.config.quote_timeout_s,
            )
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError):
            return None
        if "error" in data or "outAmount" not in data:
            return None
        try:
            out_amount = int(data["outAmount"]) / (10 ** MINT_DECIMALS.get(output_mint, 6))
        except (KeyError, ValueError):
            return None
        return TradeQuote(
            input_mint=input_mint,
            output_mint=output_mint,
            amount_in=amount_in,
            amount_out=out_amount,
            price_usd_in=0.0,   # filled by caller
            price_usd_out=0.0,
            price_impact_pct=float(data.get("priceImpactPct", 0) or 0) * 100,
            route_summary=data.get("routePlan", [{}])[0].get("swapInfo", {}).get("label", "")
            if data.get("routePlan")
            else "",
            source="jupiter",
            raw=data,
        )
