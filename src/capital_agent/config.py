"""Runtime configuration. Everything has a safe default for simulated mode."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

# Well-known Solana mainnet token mints.
WSOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"

STABLE_MINTS = {USDC_MINT: "USDC", USDT_MINT: "USDT"}


def _load_dotenv() -> None:
    """Minimal .env loader (no third-party dependency)."""
    env_path = os.path.join(os.getcwd(), ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, val = line.partition("=")
                os.environ.setdefault(key.strip(), val.strip())


@dataclass
class Config:
    rpc_url: str = field(
        default_factory=lambda: os.environ.get(
            "SOLANA_RPC_URL", "https://api.mainnet-beta.solana.com"
        )
    )
    jupiter_quote_url: str = field(
        default_factory=lambda: os.environ.get(
            "JUPITER_QUOTE_URL", "https://quote-api.jup.ag/v6/quote"
        )
    )
    ledger_path: str = field(
        default_factory=lambda: os.environ.get("LEDGER_PATH", "state/ledger.json")
    )
    # Wallet to observe (read-only). If unset, agent uses the paper-trading wallet.
    wallet: str | None = field(default_factory=lambda: os.environ.get("WALLET"))
    # Agent parameters (overridable via env or CLI).
    initial_usdc: float = field(
        default_factory=lambda: float(os.environ.get("INITIAL_USDC", "1000.0"))
    )
    initial_sol: float = field(
        default_factory=lambda: float(os.environ.get("INITIAL_SOL", "1.0"))
    )
    target_stable_pct: float = field(
        default_factory=lambda: float(os.environ.get("TARGET_STABLE_PCT", "0.75"))
    )
    max_trade_pct: float = field(
        default_factory=lambda: float(os.environ.get("MAX_TRADE_PCT", "0.25"))
    )
    min_swap_usd: float = field(
        default_factory=lambda: float(os.environ.get("MIN_SWAP_USD", "10.0"))
    )
    sol_reserve: float = field(
        default_factory=lambda: float(os.environ.get("SOL_RESERVE", "0.05"))
    )
    slippage_bps: int = field(
        default_factory=lambda: int(os.environ.get("SLIPPAGE_BPS", "50"))
    )
    max_trades_per_day: int = field(
        default_factory=lambda: int(os.environ.get("MAX_TRADES_PER_DAY", "10"))
    )
    quote_timeout_s: float = field(
        default_factory=lambda: float(os.environ.get("QUOTE_TIMEOUT_S", "10"))
    )
    # Simulated SOL price (USD) used only when live quotes are unavailable.
    fallback_sol_price: float = field(
        default_factory=lambda: float(os.environ.get("FALLBACK_SOL_PRICE", "150.0"))
    )
    # DCA: fraction of "excess" stable balance swapped into SOL each cycle.
    dca_fraction: float = field(
        default_factory=lambda: float(os.environ.get("DCA_FRACTION", "0.10"))
    )

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv()
        return cls()
