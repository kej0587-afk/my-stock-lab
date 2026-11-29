"""Individual-stock study: signals, cause classification without look-ahead, halts, earnings timing. No network."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import research_individual_stocks as rs  # noqa: E402


def frame_from(close, vol=None):
    close = np.asarray(close, float)
    idx = pd.bdate_range("2015-01-01", periods=len(close))
    f = pd.DataFrame(dict(Open=close, High=close * 1.01, Low=close * 0.99, Close=close,
                          Volume=np.full(len(close), 1e6) if vol is None else vol, Dividends=0.0), index=idx)
    return f


def base_path(n=320, seed=0):
    rng = np.random.default_rng(seed)
    m = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, n)))
    s = 50 * np.exp(np.cumsum(rng.normal(0.0003, 0.015, n)) + 1.2 * np.log(m / 100))
    return s, m


def test_market_wide_drop_is_classified_as_market():
    s, m = base_path()
    s, m = s.copy(), m.copy()
    m[-5:] *= 0.88            # market −12% in the window
    s[-5:] *= 0.85            # stock −15%, beta ~1.2 explains more than half
    f = frame_from(s)
    fe = rs.features(f, pd.Series(m, index=f.index))
    cat, _, _ = rs.classify(len(s) - 1, f, fe, np.array([]), f.index[0], True)
    assert cat == "시장 동반 급락"


def test_idiosyncratic_drop_with_and_without_earnings():
    s, m = base_path(seed=1)
    s = s.copy()
    s[-3:] *= 0.75
    f = frame_from(s)
    fe = rs.features(f, pd.Series(m, index=f.index))
    i = len(s) - 1
    react, cover = rs.reaction_sessions(f.index, [(f.index[0], False), (f.index[i - 2], False)])
    assert rs.classify(i, f, fe, react, cover, True)[0] == "실적 관련 하락"
    assert rs.classify(i, f, fe, np.array([]), f.index[0], True)[0] == "기업 고유 하락(실적 외)"
    assert rs.classify(i, f, fe, np.array([]), None, False)[0] == "기업 고유(실적 구분 미연결)"
    # a future earnings date (after the signal day) never changes the class
    later, cover2 = rs.reaction_sessions(f.index, [(f.index[i] + pd.Timedelta(days=3), False)])
    assert rs.classify(i, f, fe, later, f.index[0], True)[0] == "기업 고유 하락(실적 외)"


def test_after_close_earnings_react_next_session():
    idx = pd.bdate_range("2024-01-01", periods=10)
    pos, _ = rs.reaction_sessions(idx, [(idx[3], True), (idx[6], False)])
    assert list(pos) == [4, 6]


def test_features_have_no_look_ahead():
    s, m = base_path(seed=2)
    f = frame_from(s)
    a = rs.features(f, pd.Series(m, index=f.index))
    s2 = s.copy()
    s2[250:] *= 0.5
    f2 = frame_from(s2)
    b = rs.features(f2, pd.Series(m, index=f.index))
    for k in ("sigma", "ref", "up", "sma200"):
        assert np.array_equal(np.asarray(a[k][:250], float), np.asarray(b[k][:250], float), equal_nan=True)


def test_halt_window_blocks_entries():
    s, m = base_path(seed=3)
    f = frame_from(s)
    f["Halt"] = False
    f.iloc[200:205, f.columns.get_loc("Halt")] = True
    fe = rs.features(f, pd.Series(m, index=f.index))
    _, ctrl = rs.run_stock("X", f, fe, rs.COSTS["kr"]["base"], 0.002, np.array([]), None, False)
    c = pd.DataFrame(ctrl)
    for hold in rs.HOLDS:
        days = set(c[c.hold == hold].date)
        for d in f.index[201 - hold:206]:   # entry day = signal day + 1
            assert d not in days


def test_sell_tax_reduces_return():
    s, m = base_path(seed=4)
    f = frame_from(s)
    fe = rs.features(f, pd.Series(m, index=f.index))
    _, c0 = rs.run_stock("X", f, fe, rs.COSTS["kr"]["base"], 0.0, np.array([]), None, False)
    _, c1 = rs.run_stock("X", f, fe, rs.COSTS["kr"]["base"], 0.002, np.array([]), None, False)
    d = np.array([a["r"] - b["r"] for a, b in zip(c0, c1)])
    assert (d > 0.001).all() and (d < 0.003).all()   # 0.20% of sell proceeds
