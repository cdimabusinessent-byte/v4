import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

bars_raw = json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text())
bars = bars_raw[::-1]  # chronological ascending

import app.domain.strategy.modules.breakout as bo
import app.domain.strategy.modules.pivot_breakout as pb
import app.domain.strategy.modules.smart_money_concepts as smc

# Optimized replacement for breakout._volatility_percentile (exact match, faster).
def _fast_volatility_percentile(highs, lows, closes):
    n = len(closes)
    if n < 16:
        return 50.0
    tr = [0.0] * (n - 1)
    for j in range(1, n):
        tr[j - 1] = max(highs[j] - lows[j], abs(highs[j] - closes[j - 1]), abs(lows[j] - closes[j - 1]))
    start = max(15, n - 60)
    history = []
    for index in range(start, n - 1):
        lo = max(0, index - 14)
        seg = tr[lo:index]
        atr = sum(seg) / len(seg) if seg else 0.0
        val = atr / max(closes[index], 1e-9)
        history.append(val)
    if not history:
        return 50.0
    current = history[-1]
    return 100.0 * sum(1 for v in history if v <= current) / len(history)

bo._volatility_percentile = _fast_volatility_percentile
from app.config import Settings
from app.domain.strategy.engine import PaperStrategyEngine

H = 24
WINDOWS = [(0, 7000, "W2"), (7000, 14000, "W1"), (14000, 21000, "W0")]

def _fb_impl(closes, level, action, bars_n):
    recent = closes[-bars_n - 1:]
    saw = False
    for c in recent:
        beyond = c > level if action == "BUY" else c < level
        inside = c <= level if action == "BUY" else c >= level
        if beyond:
            saw = True
        elif saw and inside:
            return True
    return False


def set_guards(x, n, enabled):
    mods = (bo, pb, smc)
    for mod in mods:
        if enabled:
            mod.NO_CHASE_ATR = x
            mod.FALSE_BREAK_BARS = n
            _x = x
            _n = n
            mod._no_chase = lambda price, ref, atr, _x=_x: abs(price - ref) / max(atr, 1e-12) > _x
            mod._false_break = lambda closes, level, action, _n=_n: _fb_impl(closes, level, action, _n)
        else:
            mod.NO_CHASE_ATR = 1e9
            mod.FALSE_BREAK_BARS = 0
            mod._no_chase = lambda price, ref, atr: False
            mod._false_break = lambda closes, level, action: False


def series_upto(i):
    sl = bars[:i + 1]
    return {
        "opens": [b[1] for b in sl],
        "highs": [b[2] for b in sl],
        "lows": [b[3] for b in sl],
        "closes": [b[4] for b in sl],
        "volumes": [b[5] for b in sl],
    }


def run(strategy_name, x, n, enabled):
    set_guards(x, n, enabled)
    settings = Settings(enabled_strategies=strategy_name)
    engine = PaperStrategyEngine(settings)
    results = {name: {"n": 0, "sum": 0.0, "wins": 0} for _, _, name in WINDOWS}
    entries = []
    for i in range(60, len(bars)):
        if i % 2000 == 0:
            print(f"  {strategy_name} x={x} n={n} en={enabled} progress {i}", flush=True)
        s = series_upto(i)
        try:
            dec = engine.evaluate(s, "1h")
        except Exception as e:
            continue
        if dec.action not in ("BUY", "SELL"):
            continue
        entry_bar = i - 1
        if entry_bar + H >= len(bars):
            continue
        wname = None
        for a, b, name in WINDOWS:
            if a <= entry_bar < b:
                wname = name
                break
        if wname is None:
            continue
        entry_price = bars[entry_bar][4]
        future_price = bars[entry_bar + H][4]
        if dec.action == "BUY":
            ret = (future_price / entry_price - 1.0) * 100.0
        else:
            ret = (entry_price / future_price - 1.0) * 100.0 if future_price else 0.0
            ret = (entry_price - future_price) / entry_price * 100.0
        results[wname]["n"] += 1
        results[wname]["sum"] += ret
        if ret > 0:
            results[wname]["wins"] += 1
        entries.append({"entry_bar": entry_bar, "action": dec.action, "ret": ret, "window": wname})
    # save entries
    import json as _j
    outp = Path(__file__).resolve().parent / f"entries_{strategy_name if False else ''}".replace('__','')
    # build filename from args not available here; save via global-ish
    try:
        tag = f"{strategy_name}_{('on' if enabled else 'off')}_x{x}_n{n}"
        (Path(__file__).resolve().parent / f"entries_{tag}.json").write_text(_j.dumps(entries))
    except Exception:
        pass
    return results


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", required=True)
    ap.add_argument("--x", type=float, default=3.0)
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--mode", choices=["on", "off"], default="on")
    args = ap.parse_args()
    en = args.mode == "on"
    t0 = time.time()
    res = run(args.strategy, args.x, args.n, en)
    print(f"strategy={args.strategy} x={args.x} n={args.n} mode={args.mode} elapsed={time.time()-t0:.1f}s")
    for a, b, name in WINDOWS:
        r = res[name]
        n = r["n"]
        avg = r["sum"] / n if n else 0.0
        win = r["wins"] / n * 100 if n else 0.0
        net = avg - 0.08
        print(f"  {name}: n={n} win={win:.1f}% avg={avg:+.4f}% net={net:+.4f}%")
    tot_n = sum(res[nm]["n"] for _, _, nm in WINDOWS)
    tot_sum = sum(res[nm]["sum"] for _, _, nm in WINDOWS)
    tot_w = sum(res[nm]["wins"] for _, _, nm in WINDOWS)
    print(f"  TOTAL: n={tot_n} win={tot_w/tot_n*100 if tot_n else 0:.1f}% avg={tot_sum/tot_n if tot_n else 0:+.4f}% net={tot_sum/tot_n-0.08 if tot_n else 0:+.4f}%")
