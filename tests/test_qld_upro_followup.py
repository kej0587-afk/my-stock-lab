"""QLD·UPRO follow-up helpers: synthetic leverage, regime, cycles. No network."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import research_qld_upro_followup as fu  # noqa: E402


def idx_frame(close, intraday=0.01):
    close = np.asarray(close, float)
    return pd.DataFrame({"Open": close, "High": close * (1 + intraday), "Low": close * (1 - intraday), "Close": close},
                        index=pd.bdate_range("2000-01-03", periods=len(close)))


def test_synthetic_one_x_without_cost_tracks_index():
    f = idx_frame([100, 101, 99, 103, 102])
    s = fu.synthetic(f, pd.Series(0.0, index=f.index), 1)
    old = fu.FEE
    try:
        fu.FEE = 0.0
        s = fu.synthetic(f, pd.Series(0.0, index=f.index), 1)
    finally:
        fu.FEE = old
    assert np.allclose(s.Close / s.Close.iloc[0], f.Close / f.Close.iloc[0])


def test_synthetic_three_x_daily_reset_and_costs():
    f = idx_frame([100, 110, 99])
    s = fu.synthetic(f, pd.Series(4.0, index=f.index), 3)
    cost = (fu.FEE + 2 * 0.04) / 252
    assert np.isclose(s.Close.iloc[1], 100 * 1.30 * (1 - cost))
    assert np.isclose(s.Close.iloc[2], s.Close.iloc[1] * (1 + 3 * (99 / 110 - 1)) * (1 - cost))
    assert (s.High >= s[["Open", "Close"]].max(axis=1)).all() and (s.Low <= s[["Open", "Close"]].min(axis=1)).all()


def test_regime_uses_only_past_and_needs_200_days():
    close = pd.Series(np.linspace(100, 200, 300), index=pd.bdate_range("2001-01-01", periods=300))
    r = fu.regime_series(close)
    assert r.iloc[:219].isna().all() and r.iloc[219] == "상승장" and r.iloc[-1] == "상승장"
    crash = close.copy()
    crash.iloc[250:] = 50
    c = fu.regime_series(crash)
    assert c.iloc[:250].equals(r.iloc[:250])
    assert c.iloc[-1] in ("하락장", "횡보장")


def test_cycle_groups_repeats_until_recovery_above_minus_10pct():
    close = [100] * 21 + [79, 78, 77, 95, 70, 69]
    f = idx_frame(close)
    trades = [dict(signal_index=21), dict(signal_index=23), dict(signal_index=25)]
    assert fu.cycles(f, trades) == [0, 0, 1]
