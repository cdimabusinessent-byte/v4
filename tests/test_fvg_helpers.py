from app.domain.strategy.fvg_sell_setup import untested_4h_sell_fvgs, new_15m_sell_fvg_near


def make_candle(high, low):
    return {"high": high, "low": low, "open": (high+low)/2, "close": (high+low)/2}


def test_untested_4h_no_setup():
    # no FVG gap
    candles = [make_candle(10, 9) for _ in range(6)]
    assert untested_4h_sell_fvgs(candles) == []


def test_untested_4h_setup():
    # bearish FVG at i=2: high[0]=5 < low[2]=8
    candles = [
        make_candle(5, 4),   # i0
        make_candle(6, 5.5), # i1
        make_candle(9, 8),   # i2 -> gap (5,8)
        make_candle(6, 5.5), # i3 no gap, no break
    ]
    zones = untested_4h_sell_fvgs(candles)
    assert len(zones) == 1
    assert zones[0] == (5.0, 8.0)


def test_untested_4h_broken():
    candles = [
        make_candle(5, 4),
        make_candle(6, 5.5),
        make_candle(9, 8),
        make_candle(7, 6),  # breaks into gap (low<=top 7<=5? no; high>=bottom 6>=8? no) hmm
    ]
    # make break: candle low <= top(5)? no; need low<=5 and high>=8? Actually broken if low<=top and high>=bottom
    candles = [
        make_candle(5, 4),
        make_candle(6, 5.5),
        make_candle(9, 8),
        make_candle(6, 5),  # low=5 <= top=5, high=6? need high>=8 false -> not broken. Adjust:
    ]
    candles[3] = make_candle(9, 5)  # low=5<=5, high=9>=8 -> broken
    assert untested_4h_sell_fvgs(candles) == []


def test_15m_near_no_setup():
    zone = (5.0, 8.0)
    candles = [make_candle(10, 9) for _ in range(3)]
    assert new_15m_sell_fvg_near(candles, zone) is False


def test_15m_near_setup():
    # bearish FVG at last index inside zone: high[i-2]=6 < low[i]=7; zone (5,8)
    candles = [
        make_candle(6, 5.5),
        make_candle(6.5, 6),
        make_candle(8, 7),
    ]
    zone = (5.0, 8.0)
    assert new_15m_sell_fvg_near(candles, zone) is True
