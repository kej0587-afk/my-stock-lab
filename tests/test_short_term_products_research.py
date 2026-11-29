"""Per-product drop-rebound grid: parity with PR #108 and no look-ahead. No network."""

from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import short_term_products_engine as eng  # noqa: E402
from soxl_drawdown_engine import entry_ledger, equity_curve, simulate_trade, DEFAULT  # noqa: E402

SOXL_108 = ROOT / "docs/research/soxl_drawdown_20261127"


def bars(rows):
    frame = pd.DataFrame(rows, columns=["Open", "High", "Low", "Close"], dtype=float,
                         index=pd.bdate_range("2024-01-01", periods=len(rows)))
    frame["Dividends"] = 0.
    frame["Stock Splits"] = 0.
    return frame


@pytest.mark.skipif(not (SOXL_108 / "prices.csv").exists(), reason="#108 snapshot missing")
@pytest.mark.parametrize("lookback,reference", [(1, "previous_close"), (20, "previous_20_highest_close")])
@pytest.mark.parametrize("target", [0.10, 0.20])
def test_reproduces_pr108_close_confirmed_summary(lookback, reference, target):
    frame = pd.read_csv(SOXL_108 / "prices.csv", index_col="Date", parse_dates=True)
    summary = pd.read_csv(SOXL_108 / "summary.csv")
    want = summary[(summary.reference == reference) & (summary["mode"] == "close_confirmed")
                   & np.isclose(summary.target, target)].iloc[0]
    a = eng.arrays(frame)
    ledger = eng.entries(frame, "fixed", 0.20, 10, eng.sigma60(frame.Close), lookback=lookback)
    trades = [eng.simulate(a, e, target, 0.10, 10) for e in ledger]
    got = eng.stats(trades, a)
    assert got["n"] == want.entries
    assert got["mean"] == pytest.approx(want.mean_net_return, abs=1e-10)
    assert got["worst"] == pytest.approx(want.worst_trade, abs=1e-10)
    assert got["win"] == pytest.approx(want.net_win_rate, abs=1e-10)
    assert got["mdd"] == pytest.approx(want.strategy_mdd, abs=1e-10)


def test_trade_and_equity_match_reference_engine_on_synthetic_path():
    rng = np.random.default_rng(7)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.06, 400)))
    open_ = close * np.exp(rng.normal(0, 0.02, 400))
    high = np.maximum(open_, close) * 1.03
    low = np.minimum(open_, close) * 0.97
    frame = bars(list(zip(open_, high, low, close)))
    frame.loc[frame.index[50::40], "Dividends"] = 0.3
    ref_entries, _ = entry_ledger(frame, "previous_20_highest_close", "close_confirmed")
    ours = eng.entries(frame, "fixed", 0.20, 10, eng.sigma60(frame.Close))
    assert [e["entry_index"] for e in ours] == [e["entry_index"] for e in ref_entries]
    a = eng.arrays(frame)
    for target in (0.10, 0.20):
        ref = [simulate_trade(frame, e, target, DEFAULT) for e in ref_entries]
        mine = [eng.simulate(a, e, target, 0.10, 10) for e in ours]
        assert [t["net_return"] for t in mine] == pytest.approx([t["net_return"] for t in ref], abs=1e-12)
        assert [t["exit_reason"] for t in ref] == [t["reason"] for t in mine]
        mdd = float(equity_curve(frame, ref, DEFAULT).drawdown.min())
        assert eng.strategy_mdd(a, mine) == pytest.approx(mdd, abs=1e-12)


def test_sigma_uses_only_closes_up_to_signal_day():
    rng = np.random.default_rng(1)
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 120))))
    base = eng.sigma60(close)
    shocked = close.copy()
    shocked.iloc[100:] *= 0.5            # a future crash must not change earlier sigma
    assert np.allclose(eng.sigma60(shocked)[:100], base[:100], equal_nan=True)
    assert np.isnan(base[59]) and not np.isnan(base[60])


def test_vol_drop_threshold_scales_with_sigma_and_needs_sigma():
    up = [100 * 1.002 ** i * (1.01 if i % 2 else 0.99) for i in range(80)]
    rows = [(c, c * 1.01, c * 0.98, c) for c in up]
    peak = max(up[-20:])
    rows += [(up[-1], up[-1], peak * 0.85, peak * 0.86), (peak * 0.86, peak * 0.9, peak * 0.85, peak * 0.88)]
    frame = bars(rows)
    sig = eng.sigma60(frame.Close)
    assert eng.entries(frame, "vol", 1.0, 10, np.full(len(frame), np.nan)) == []
    got = eng.entries(frame, "vol", 1.0, 10, sig)
    d = 1.0 * sig[80] * np.sqrt(20)
    assert 0 < d < 0.5
    assert (80 in [e["signal_index"] for e in got]) == (peak * 0.86 <= peak * (1 - d))
    assert all(e["drop_used"] == pytest.approx(sig[e["signal_index"]] * np.sqrt(20)) for e in got)


def test_no_stop_and_data_end_are_reported_not_filled():
    frame = bars([(100, 100, 100, 100)] * 21 + [(100, 100, 70, 75), (70, 72, 40, 41), (41, 42, 30, 31)])
    a = eng.arrays(frame)
    led = eng.entries(frame, "fixed", 0.20, 10, eng.sigma60(frame.Close))
    t = eng.simulate(a, led[0], 0.10, None, 10)
    assert t["reason"] == "data_end" and t["net_return"] < -0.5


def test_every_day_control_has_one_entry_per_valid_sigma_day():
    rng = np.random.default_rng(3)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 100)))
    frame = bars([(c, c * 1.01, c * 0.99, c) for c in close])
    sig = eng.sigma60(frame.Close)
    led = eng.every_day_ledger(frame, sig)
    assert len(led) == int(np.isfinite(sig[:-1]).sum())
    assert all(e["entry_index"] == e["signal_index"] + 1 for e in led)
