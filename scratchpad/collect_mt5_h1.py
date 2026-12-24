from __future__ import annotations

import json
import time
from pathlib import Path

import MetaTrader5 as mt5

OUT = Path("data/recorded/mt5_h1")
OUT.mkdir(parents=True, exist_ok=True)
BARS = 3000


CRYPTO_BASES = {
    "BTC", "ETH", "ADA", "XRP", "SOL", "DOGE", "LTC", "DOT", "LINK", "AVAX",
    "MATIC", "SHIB", "UNI", "AAVE", "ATOM", "XLM", "ALGO", "NEAR", "FTM",
    "SAND", "MANA", "AXS", "GALA", "APE", "CRV", "MKR", "COMP", "SNX",
    "YFI", "SUSHI", "BAT", "ZEC", "DASH", "XMR", "ETC", "BCH", "EOS", "TRX",
    "XTZ", "ICP", "FIL", "THETA", "VET", "HBAR", "EGLD", "FLOW", "MINA",
    "KLAY", "WAVES", "NEO", "QTUM", "ONT", "ZIL", "IOST", "CELO", "KSM",
    "KAVA", "BAND", "RLC", "OCEAN", "NMR", "STORJ", "SKL", "GRT", "LPT",
    "ENS", "IMX", "OP", "ARB", "SUI", "APT", "SEI", "TIA", "INJ", "RUNE",
    "CAKE", "DYDX", "GMX", "LDO", "RPL", "FXS", "CVX", "BAL", "BNB",
}
INDEX_TOKENS = ("US30", "US500", "NAS100", "GER40", "UK100", "JP225", "AUS200", "HK50", "FRA40", "SPA35", "EU50", "CHINA50", "VIX", "DAX", "DOW", "SPX", "NDX", "RUSSELL", "FTSE", "NIKKEI")


def asset_class(info) -> str:
    path = (getattr(info, "path", "") or "").lower()
    name = (getattr(info, "name", "") or "").upper()
    # Path-based (broker folders).
    if "crypto" in path:
        return "crypto"
    if "metal" in path:
        return "metals"
    if "index" in path or "indices" in path:
        return "indices"
    if "stock" in path or "share" in path:
        return "stocks"
    if "energy" in path or "oil" in path:
        return "energy"
    # Name-based metals.
    if name.startswith(("XAU", "XAG", "XPT", "XPD")) or "GOLD" in name or "SILVER" in name or "PLATINUM" in name or "PALLADIUM" in name:
        return "metals"
    # Name-based crypto: stablecoin quotes or known base tokens.
    if "USDT" in name or "USDC" in name or "BUSD" in name or "USDP" in name:
        return "crypto"
    base = name
    for suf in ("USDZ", "USD", "USDT", "USDC", "EUR", "GBP", "JPY", "Z"):
        if base.endswith(suf) and len(base) > len(suf):
            base = base[: -len(suf)]
            break
    if base in CRYPTO_BASES:
        return "crypto"
    if any(name.startswith(cb) for cb in CRYPTO_BASES):
        return "crypto"
    # Indices.
    if any(tok in name for tok in INDEX_TOKENS):
        return "indices"
    # Energy.
    if "OIL" in name or "BRENT" in name or "WTI" in name or "GAS" in name:
        return "energy"
    return "fx"


def main():
    if not mt5.initialize():
        raise SystemExit(f"MT5 init failed: {mt5.last_error()}")
    syms = mt5.symbols_get()
    print("symbols", len(syms))
    done = 0
    for info in syms:
        name = info.name
        out_file = OUT / f"{name}.json"
        if out_file.exists():
            done += 1
            continue
        try:
            mt5.symbol_select(name, True)
            rates = mt5.copy_rates_from_pos(name, mt5.TIMEFRAME_H1, 0, BARS)
            if rates is None or len(rates) < 200:
                print("skip", name, None if rates is None else len(rates), flush=True)
                continue
            bars = [[int(r["time"]), float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]), float(r["tick_volume"])] for r in rates]
            out_file.write_text(json.dumps({"symbol": name, "asset_class": asset_class(info), "bars": bars}))
            done += 1
            if done % 25 == 0:
                print("done", done, "/", len(syms), flush=True)
        except Exception as exc:
            print("ERROR", name, repr(exc), flush=True)
    mt5.shutdown()
    print("finished", done)


if __name__ == "__main__":
    main()
