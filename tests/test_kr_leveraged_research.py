"""Korean leveraged ETF study: data splice, signals without look-ahead, lockout. No network."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_kr_leveraged as kr  # noqa: E402

HAS_DATA = (kr.NAVER / "manifest.json").exists()


@pytest.mark.skipif(not HAS_DATA, reason="snapshot missing")
@pytest.mark.parametrize("sym", ["122630.KS", "233740.KS", "069500.KS", "229200.KS"])
def test_spliced_series_has_every_krx_session(sym):
    frame, info = kr.load_kr(sym)
    assert info["missing_sessions"] == [] and info["extra_rows"] == []
    assert frame.index.is_monotonic_increasing and not frame.index.has_duplicates
    assert (frame[["Open", "High", "Low", "Close"]] > 0).all().all()


@pytest.mark.skipif(not HAS_DATA, reason="snapshot missing")
def test_leveraged_prefix_is_unscaled_and_matches_naver_overlap():
    frame, info = kr.load_kr("122630.KS")
    assert info["scale"] == 1.0 and info["yahoo_prefix_rows"] > 1000
    nav = pd.read_csv(kr.NAVER / "122630.csv", index_col="Date", parse_dates=True)
    assert frame.loc[nav.index, "Close"].equals(nav.Close.astype(float))


def bars(close, volume=None):
    close = np.asarray(close, float)
    f = pd.DataFrame({"Open": close, "High": close * 1.01, "Low": close * 0.99, "Close": close,
                      "Volume": volume if volume is not None else np.full(len(close), 1000.0)},
                     index=pd.bdate_range("2020-01-01", periods=len(close)))
    f["Dividends"] = 0.0
    return f


def test_signals_do_not_change_when_future_bars_change():
    rng = np.random.default_rng(5)
    close = 100 * np.exp(np.cumsum(rng.normal(0.001, 0.03, 400)))
    vol = rng.integers(500, 3000, 400).astype(float)
    f = bars(close, vol)
    reg = pd.Series(np.linspace(50, 150, 400), index=f.index)
    g = bars(np.r_[close[:300], close[300:] * 0.3], vol)
    for s, params in kr.STRATEGIES.items():
        for p in params:
            assert (kr.signals(f, reg, s, p)[:300] == kr.signals(g, reg, s, p)[:300]).all()


def test_pullback_requires_uptrend_in_1x_regime():
    rng = np.random.default_rng(6)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, 400)))
    f = bars(close)
    down = pd.Series(np.linspace(150, 50, 400), index=f.index)
    assert not kr.signals(f, down, "uptrend_pullback", 0.5).any()
    assert kr.signals(f, down, "drop_rebound", 0.5).any()


def test_volume_breakout_needs_new_high_and_volume():
    close = [100] * 25 + [105]
    vol = [1000.0] * 25 + [1400.0]
    f = bars(close, np.array(vol))
    assert not kr.signals(f, f.Close, "volume_breakout", 1.5)[-1]
    f.loc[f.index[-1], "Volume"] = 1600.0
    assert kr.signals(f, f.Close, "volume_breakout", 1.5)[-1]


def test_ledger_lockout_and_next_open():
    f = bars(np.linspace(100, 120, 40))
    sig = np.zeros(40, bool)
    sig[[5, 6, 9, 20]] = True
    led = kr.ledger(f, sig, 5, np.full(40, 0.02), kr.BASE)
    assert [e["entry_index"] for e in led] == [6, 21]
    assert led[0]["entry_fill"] == pytest.approx(f.Open.iloc[6] * (1 + kr.BASE.slippage))
