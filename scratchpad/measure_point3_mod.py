import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

bars_raw = json.loads(Path(__file__).resolve().parent.joinpath("bars.json").read_text())
bars = bars_raw[::-1]  # chronological ascending

import app.domain.strategy.modules.breakout as bo
import app.domain.strategy.modules.pivot_breakout as pb
import app.domain.strategy.modules.smart_money_concepts as smc
from app.domain.strategy.modules.base import StrategyContext
from app.domain.strategy.modules.utils import _atr_pct, _ema
from app.services.indicators import calculate_rsi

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

MODS = {"breakout": bo, "pivot-breakout": pb, "smart-money-concepts": smc}

def set_guards(x, n, enabled, disable_nc=False, disable_fb=False):
    for name, mod in MODS.items():
        if enabled:
            mod.NO_CHASE_ATR = x
            mod.FALSE_BREAK_BARS = n
            _x, _n = x, n
            if disable_nc:
                mod._no_chase = lambda price, ref, atr: False
            else:
                mod._no_chase = lambda price, ref, atr, _x=_x: abs(price - ref) / max(atr, 1e-12) > _x
            if disable_fb:
                mod._false_break = lambda closes, level, action: False
            else:
                mod._false_break = lambda closes, level, action, _n=_n: _fb_impl(closes, level, action, _n)
        else:
            mod.NO_CHASE_ATR = 1e9
            mod.FALSE_BREAK_BARS = 0
            mod._no_chase = lambda price, ref, atr: False
            mod._false_break = lambda closes, level, action: False

def make_context(sl):
    closes = [b[4] for b in sl]
    highs = [b[2] for b in sl]
    lows = [b[3] for b in sl]
    volumes = [b[5] for b in sl]
    opens = [b[1] for b in sl]
    atr_pct = _atr_pct(highs, lows, closes)
    price = closes[-1]
    return StrategyContext(
        closes=closes, highs=highs, lows=lows, volumes=volumes,
        timeframe="1h", atr_pct=atr_pct, price=price, opens=opens,
    )

def run(strategy_name, x, n, enabled, disable_nc=False, disable_fb=False):
    set_guards(x, n, enabled, disable_nc=disable_nc, disable_fb=disable_fb)
    mod = MODS[strategy_name]
    create = {"breakout": bo.create_module, "pivot-breakout": pb.create_module, "smart-money-concepts": smc.create_module}[strategy_name]
    module = create()
    results = {name: {"n": 0, "sum": 0.0, "wins": 0} for _, _, name in WINDOWS}
    entries = []
    for i in range(60, len(bars)):
        if i % 5000 == 0:
            print(f"  {strategy_name} x={x} n={n} en={enabled} progress {i}", flush=True)
        sl = bars[:i + 1]
        ctx = make_context(sl)
        try:
            sig = module.evaluate(ctx)
        except Exception as e:
            continue
        if sig.action not in ("BUY", "SELL"):
            continue
        entry_bar = i  # use i as entry (module evaluated on bars[:i+1], entry price closes[-1]=bars[i])
        # forward return uses bar i+H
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
        if sig.action == "BUY":
            ret = (future_price / entry_price - 1.0) * 100.0
        else:
            ret = (entry_price - future_price) / entry_price * 100.0
        results[wname]["n"] += 1
        results[wname]["sum"] += ret
        if ret > 0:
            results[wname]["wins"] += 1
        entries.append({"entry_bar": entry_bar, "action": sig.action, "ret": ret, "window": wname})
    extra = ("_noNC" if disable_nc else "") + ("_noFB" if disable_fb else "")
    tag = f"{strategy_name}_{('on' if enabled else 'off')}_x{x}_n{n}{extra}".replace(".", "p")
    (Path(__file__).resolve().parent / f"entries_{tag}.json").write_text(json.dumps(entries))
    return results

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", required=True)
    ap.add_argument("--x", type=float, default=3.0)
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--mode", choices=["on", "off"], default="on")
    ap.add_argument("--disable-nc", action="store_true")
    ap.add_argument("--disable-fb", action="store_true")
    args = ap.parse_args()
    en = args.mode == "on"
    t0 = time.time()
    res = run(args.strategy, args.x, args.n, en, disable_nc=args.disable_nc, disable_fb=args.disable_fb)
    tag = 'nc' if not args.disable_nc else 'noNC'
    tag2 = 'fb' if not args.disable_fb else 'noFB'
    print(f"strategy={args.strategy} x={args.x} n={args.n} mode={args.mode} {tag} {tag2} elapsed={time.time()-t0:.1f}s")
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
