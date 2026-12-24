"""Phase 0 on live MT5 EURUSDz H1 candles: count quorum entries per 1000 bars."""

import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.domain.strategy.engine import StrategyEngine

DATA = ROOT / "data" / "recorded" / "eurusdz_live_h1_9000.json"
SEGMENT = 1000
WARMUP = 60


def main() -> None:
    payload = json.loads(DATA.read_text())
    point = float(payload.get("point", 1e-5))
    bars = payload["bars"]
    settings = Settings(database_url="sqlite:///:memory:")
    engine = StrategyEngine(settings)
    print(
        "settings: news_sentiment_bias=%s enabled=%s"
        % (settings.news_sentiment_bias, settings.enabled_strategies),
        flush=True,
    )
    print("bars:", len(bars), "segment:", SEGMENT, "warmup:", WARMUP, flush=True)

    total_buy = total_sell = total_eval = 0
    total_contrib = Counter()
    all_entries_fwd = []

    start_seg = max(0, len(bars) - int(sys.argv[1])) if len(sys.argv) > 1 else 0
    seg_index = 0
    for seg_start in range(start_seg, len(bars), SEGMENT):
        seg = bars[seg_start : seg_start + SEGMENT]
        if len(seg) <= WARMUP + 20:
            continue
        data = {
            "opens": [float(b[1]) for b in seg],
            "highs": [float(b[2]) for b in seg],
            "lows": [float(b[3]) for b in seg],
            "closes": [float(b[4]) for b in seg],
            "volumes": [float(b[5]) for b in seg],
        }
        spreads = [
            float(b[6]) * point / float(b[4]) if float(b[4]) > 0 else 0.0 for b in seg
        ]
        buy = sell = 0
        contrib = Counter()
        t0 = time.time()
        for index in range(WARMUP, len(seg)):
            window = {key: values[: index + 1] for key, values in data.items()}
            decision = engine.evaluate(window, "1h", spread_pct=spreads[index - 1])
            if decision.action in ("BUY", "SELL"):
                if decision.action == "BUY":
                    buy += 1
                else:
                    sell += 1
                for signal in decision.selected_strategies:
                    contrib[f"{signal.name}:{signal.action}"] += 1
                # 5-bar forward return for expectancy context.
                if index + 5 < len(seg):
                    ret = (data["closes"][index + 5] / data["closes"][index] - 1.0) * 100.0
                    all_entries_fwd.append(ret)
            if index % 200 == 0:
                print(
                    f"  seg {seg_index} bar {index} t={time.time()-t0:.1f}s",
                    flush=True,
                )
        evaluated = len(seg) - WARMUP
        per_1000_buy = buy * 1000.0 / evaluated
        per_1000_sell = sell * 1000.0 / evaluated
        first_ts = int(seg[WARMUP][0])
        last_ts = int(seg[-1][0])
        print(
            f"seg {seg_index}: bars={len(seg)} eval={evaluated} "
            f"BUY={buy} SELL={sell} per1000 BUY={per_1000_buy:.1f} SELL={per_1000_sell:.1f} "
            f"t={time.time()-t0:.1f}s ts={first_ts}..{last_ts}",
            flush=True,
        )
        if contrib:
            print("  contributors:", dict(contrib.most_common(8)), flush=True)
        total_buy += buy
        total_sell += sell
        total_eval += evaluated
        total_contrib.update(contrib)
        seg_index += 1

    print(
        f"TOTAL eval={total_eval} BUY={total_buy} SELL={total_sell} "
        f"per1000 BUY={total_buy*1000.0/max(1,total_eval):.1f} "
        f"SELL={total_sell*1000.0/max(1,total_eval):.1f}",
        flush=True,
    )
    if total_contrib:
        print("total contributors:", dict(total_contrib.most_common(12)), flush=True)
    if all_entries_fwd:
        avg = sum(all_entries_fwd) / len(all_entries_fwd)
        wins = sum(1 for r in all_entries_fwd if r > 0)
        print(
            f"entries with 5-bar fwd: n={len(all_entries_fwd)} "
            f"avg={avg:+.4f}% win={100.0*wins/len(all_entries_fwd):.1f}%",
            flush=True,
        )


if __name__ == "__main__":
    main()
