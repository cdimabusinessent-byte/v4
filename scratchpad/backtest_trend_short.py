"""Trend-following only backtest with long+short support (6 months)."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "recorded" / "eurusdz_6m_h1.json"
payload = json.loads(DATA.read_text())
bars = payload["bars"]
opens = [float(b[1]) for b in bars]
highs = [float(b[2]) for b in bars]
lows = [float(b[3]) for b in bars]
closes = [float(b[4]) for b in bars]
volumes = [float(b[5]) for b in bars]
times = [b[0] for b in bars]
WARMUP = 60
COST_BPS = 8.0

settings = Settings(news_sentiment_bias="-0.6")
engine = StrategyEngine(settings)
engine.apply_governance(["trend-following"])
mod = engine._strategy_modules["trend-following"]

trades = []
open_pos = None  # (i, price, sl, tp, side)
equity = 1.0
peak = 1.0
maxdd = 0.0
sig_counts = {"BUY": 0, "SELL": 0, "HOLD": 0}

for i in range(WARMUP, len(closes)):
    window = {"opens": opens[:i+1], "highs": highs[:i+1], "lows": lows[:i+1], "closes": closes[:i+1], "volumes": volumes[:i+1]}
    atr_pct = _atr_pct(highs[:i+1], lows[:i+1], closes[:i+1])
    price = closes[i]
    rs = engine.regime_classifier.classify(window)
    ctx = StrategyContext(
        closes=closes[:i+1], highs=highs[:i+1], lows=lows[:i+1], volumes=volumes[:i+1],
        timeframe="1h", atr_pct=atr_pct, price=price, opens=opens[:i+1], spread_pct=0.0,
        regime_volatility=rs.volatility, regime_label=rs.label, regime_trend_side=rs.trend_side,
        htf_trend="none", macro_bias=0.0, macro_bias_allowed=True, macro_bias_available=False,
    )
    eligible = engine.is_eligible("trend-following", "1h", rs.label, rs.trend_side)
    if not eligible:
        sig_counts["HOLD"] += 1
        # still manage open position exits
        if open_pos is not None:
            pass
        # SL/TP below
        if open_pos is not None:
            ei, ep, sl, tp, side = open_pos
            if side == "long":
                hit_sl = sl is not None and lows[i] <= sl
                hit_tp = tp is not None and highs[i] >= tp
            else:
                hit_sl = sl is not None and highs[i] >= sl
                hit_tp = tp is not None and lows[i] <= tp
            if hit_sl or hit_tp:
                exit_px = sl if hit_sl else tp
                if hit_sl and hit_tp:
                    exit_px = sl
                if exit_px is None:
                    exit_px = price
                ret = (exit_px - ep) / ep if side == "long" else (ep - exit_px) / ep
                net = ret - COST_BPS / 10000.0
                trades.append({"entry_i": ei, "exit_i": i, "entry": ep, "exit": exit_px, "net": net, "side": side, "exit_type": "SL" if hit_sl else "TP"})
                open_pos = None
                equity *= (1 + net)
                peak = max(peak, equity)
                maxdd = max(maxdd, (peak - equity) / peak)
        continue
    sig = mod.evaluate(ctx)
    action = sig.action
    sig_counts[action] += 1
    st = None
    # manage position on signal
    if action == "BUY" and open_pos is None:
        open_pos = (i, price, sig.stop_loss, sig.take_profit, "long")
    elif action == "SELL" and open_pos is None:
        open_pos = (i, price, sig.stop_loss, sig.take_profit, "short")
    # SL/TP handling
    if open_pos is not None:
        ei, ep, sl, tp, side = open_pos
        if side == "long":
            hit_sl = sl is not None and lows[i] <= sl
            hit_tp = tp is not None and highs[i] >= tp
        else:
            hit_sl = sl is not None and highs[i] >= sl
            hit_tp = tp is not None and lows[i] <= tp
        if hit_sl or hit_tp:
            exit_px = sl if hit_sl else tp
            if hit_sl and hit_tp:
                exit_px = sl
            if exit_px is None:
                exit_px = price
            ret = (exit_px - ep) / ep if side == "long" else (ep - exit_px) / ep
            net = ret - COST_BPS / 10000.0
            trades.append({"entry_i": ei, "exit_i": i, "entry": ep, "exit": exit_px, "net": net, "side": side, "exit_type": "SL" if hit_sl else "TP"})
            open_pos = None
            equity *= (1 + net)
            peak = max(peak, equity)
            maxdd = max(maxdd, (peak - equity) / peak)

# close open at end
if open_pos is not None:
    ei, ep, sl, tp, side = open_pos
    price = closes[-1]
    ret = (price - ep) / ep if side == "long" else (ep - price) / ep
    net = ret - COST_BPS / 10000.0
    trades.append({"entry_i": ei, "exit_i": len(closes)-1, "entry": ep, "exit": price, "net": net, "side": side, "exit_type": "EOD"})
    open_pos = None
    equity *= (1 + net)
    peak = max(peak, equity)
    maxdd = max(maxdd, (peak - equity) / peak)

n = len(trades)
wins = [t for t in trades if t["net"] > 0]
losses = [t for t in trades if t["net"] <= 0]
wr = len(wins) / n if n else 0.0
exp = (sum(t["net"] for t in trades) / n) if n else 0.0
avg_win = (sum(t["net"] for t in wins) / len(wins)) if wins else 0.0
avg_loss = (sum(t["net"] for t in losses) / len(losses)) if losses else 0.0
longs = [t for t in trades if t["side"] == "long"]
shorts = [t for t in trades if t["side"] == "short"]
print(f"Trend-following (long+short) 6m: trades={n} winrate={wr:.1%} expectancy={exp:.3%} total_ret={equity-1:.2%} maxdd={maxdd:.2%}")
print(f"  longs={len(longs)} shorts={len(shorts)}")
print(f"  long winrate={ (sum(1 for t in longs if t['net']>0)/len(longs) if longs else 0):.1%}  short winrate={ (sum(1 for t in shorts if t['net']>0)/len(shorts) if shorts else 0):.1%}")
print(f"  avg_win={avg_win:.3%} avg_loss={avg_loss:.3%}")
print("  signals:", sig_counts)
print("  exit types:", {t: sum(1 for x in trades if x['exit_type']==t) for t in set(x['exit_type'] for x in trades)})
