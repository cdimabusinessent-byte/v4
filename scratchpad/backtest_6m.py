import json, sys, math, os
from collections import Counter, defaultdict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
WARMUP = 60
COST_BPS = 8.0

payload = json.loads(DATA.read_text())
bars = payload["bars"]
point = float(payload["point"])
# bar: [time, open, high, low, close, tick_volume, spread_points]
times = [b[0] for b in bars]
opens = [float(b[1]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
spreads_pts = [int(b[6]) if len(b) > 6 else 0 for b in bars]

# spread as fraction of price
spreads = [ (sp * point / closes[i]) if closes[i] > 0 else 0.0 for i, sp in enumerate(spreads_pts) ]

data = {"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": volumes}

settings = Settings(news_sentiment_bias="-0.6")  # neutral; strategies use own bias param
engine = StrategyEngine(settings)
names = [c["name"] for c in engine.strategy_catalog()]
# all strategies active for eligibility; we evaluate each module individually
engine.apply_governance(names)

# Per-strategy accumulators
stats = {n: {"BUY": 0, "SELL": 0, "HOLD": 0, "trades": [], "open_entry": None,
             "equity": [1.0], "peak": 1.0, "max_dd": 0.0} for n in names}

def regime_at(i):
    window = {k: v[:i+1] for k, v in data.items()}
    rs = engine.regime_classifier.classify(window)
    return rs.label, rs.trend_side, rs.volatility

START_I = int(os.environ.get("BACKTEST_START", WARMUP))
END_I = int(os.environ.get("BACKTEST_END", len(closes)))
for i in range(max(WARMUP, START_I), END_I):
    window = {k: v[:i+1] for k, v in data.items()}
    atr_pct = _atr_pct(highs[:i+1], lows[:i+1], closes[:i+1])
    price = closes[i]
    regime, trend_side, vol = regime_at(i)
    bar_spread = spreads[i-1] if i-1 < len(spreads) else 0.0
    from app.domain.strategy.modules.base import StrategyContext
    ctx = StrategyContext(
        closes=closes[:i+1], highs=highs[:i+1], lows=lows[:i+1],
        volumes=volumes[:i+1], timeframe="1h", atr_pct=atr_pct, price=price,
        opens=opens[:i+1], spread_pct=bar_spread,
        regime_volatility=vol, regime_label=regime, regime_trend_side=trend_side,
        htf_trend="none", macro_bias=0.0, macro_bias_allowed=True, macro_bias_available=False,
    )
    for name in names:
        mod = engine._strategy_modules[name]
        eligible = engine.is_eligible(name, "1h", regime, trend_side)
        if not eligible:
            stats[name]["HOLD"] += 1
            # still simulate exits? no new entries
            continue
        sig = mod.evaluate(ctx)
        action = sig.action
        stats[name][action] += 1
        st = stats[name]
        # simulate round-trips
        if action == "BUY":
            if st["open_entry"] is None:
                st["open_entry"] = (i, price, sig.stop_loss, sig.take_profit)
        elif action == "SELL":
            if st["open_entry"] is not None:
                ei, ep, sl, tp = st["open_entry"]
                # exit at current price
                ret = (price - ep) / ep
                cost = COST_BPS / 10000.0
                net = ret - cost
                st["trades"].append({"entry_i": ei, "exit_i": i, "entry": ep, "exit": price, "ret": ret, "net": net,
                                     "hold_bars": i - ei})
                st["open_entry"] = None
                # update equity
                eq = st["equity"][-1] * (1 + net)
                st["equity"].append(eq)
                if eq > st["peak"]:
                    st["peak"] = eq
                dd = (st["peak"] - eq) / st["peak"]
                if dd > st["max_dd"]:
                    st["max_dd"] = dd
        # stop-loss / take-profit handling: if open position, check bar high/low
        if st["open_entry"] is not None:
            ei, ep, sl, tp = st["open_entry"]
            # check if this bar hit SL or TP
            hit_sl = (sl is not None) and (lows[i] <= sl)
            hit_tp = (tp is not None) and (highs[i] >= tp)
            if hit_sl or hit_tp:
                exit_px = sl if (hit_sl and not hit_tp) else (tp if hit_tp else None)
                if exit_px is None:
                    exit_px = price
                # if both hit same bar, assume SL first (conservative)
                if hit_sl and hit_tp:
                    exit_px = sl
                ret = (exit_px - ep) / ep
                cost = COST_BPS / 10000.0
                net = ret - cost
                st["trades"].append({"entry_i": ei, "exit_i": i, "entry": ep, "exit": exit_px, "ret": ret, "net": net,
                                     "hold_bars": i - ei, "exit_type": "SL" if (hit_sl and not hit_tp) or (hit_sl and hit_tp) else "TP"})
                st["open_entry"] = None
                eq = st["equity"][-1] * (1 + net)
                st["equity"].append(eq)
                if eq > st["peak"]:
                    st["peak"] = eq
                dd = (st["peak"] - eq) / st["peak"]
                if dd > st["max_dd"]:
                    st["max_dd"] = dd

# Close any open positions at end
for name in names:
    st = stats[name]
    if st["open_entry"] is not None:
        ei, ep, sl, tp = st["open_entry"]
        price = closes[-1]
        ret = (price - ep) / ep
        cost = COST_BPS / 10000.0
        net = ret - cost
        st["trades"].append({"entry_i": ei, "exit_i": len(closes)-1, "entry": ep, "exit": price, "ret": ret, "net": net,
                             "hold_bars": len(closes)-1 - ei, "exit_type": "EOD"})
        st["open_entry"] = None
        eq = st["equity"][-1] * (1 + net)
        st["equity"].append(eq)
        if eq > st["peak"]:
            st["peak"] = eq
        dd = (st["peak"] - eq) / st["peak"]
        if dd > st["max_dd"]:
            st["max_dd"] = dd

# Report
print("# 6-Month Backtest: EURUSDz H1 (4500 bars, 8 bp cost)")
print(f"Period: {times[0]} .. {times[-1]}")
print()
print("| Strategy | BUY | SELL | HOLD | Trades | WinRate | AvgWin | AvgLoss | Expectancy | TotalRet | MaxDD |")
print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
for name in names:
    st = stats[name]
    trades = st["trades"]
    n = len(trades)
    wins = [t for t in trades if t["net"] > 0]
    losses = [t for t in trades if t["net"] <= 0]
    wr = len(wins)/n if n else 0.0
    avg_win = (sum(t["net"] for t in wins)/len(wins)) if wins else 0.0
    avg_loss = (sum(t["net"] for t in losses)/len(losses)) if losses else 0.0
    exp = (sum(t["net"] for t in trades)/n) if n else 0.0
    total_ret = st["equity"][-1] - 1.0
    print(f"| {name} | {st['BUY']} | {st['SELL']} | {st['HOLD']} | {n} | {wr:.1%} | {avg_win:.3%} | {avg_loss:.3%} | {exp:.3%} | {total_ret:.2%} | {st['max_dd']:.2%} |")

# Save
out = ROOT / "scratchpad" / os.environ.get("BACKTEST_OUT", "backtest_6m_results.json")
import json as _j
_j.dump({"period": [times[0], times[-1]], "bars": len(closes), "cost_bps": COST_BPS,
         "stats": {n: {"BUY": stats[n]["BUY"], "SELL": stats[n]["SELL"], "HOLD": stats[n]["HOLD"],
                      "trades": len(stats[n]["trades"]), "max_dd": stats[n]["max_dd"],
                      "total_ret": stats[n]["equity"][-1]-1.0,
                      "trade_nets": [t["net"] for t in stats[n]["trades"]] } for n in names}}, open(out, "w"), indent=2)
print("\nsaved", out)
