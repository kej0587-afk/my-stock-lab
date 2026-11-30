"""KOSDAQ150 2x pullback mock ledger: report rule reproduced, statuses, failure writes nothing, idempotent. No network."""

from pathlib import Path
import sys

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import mock_kr_pullback_ledger as ml  # noqa: E402


@pytest.fixture(scope="module")
def data():
    frame, regime, _ = ml.load(offline=True)
    return frame, regime


def test_rule_is_the_report_pick():
    assert ml.RULE == dict(strategy="uptrend_pullback", k=0.75, lookback=20, tp_kind="vol", tp_m=1.0, stop=None,
                           hold=5, commission=0.00015, slippage=0.0005)


def test_history_reproduces_report(data):
    res = ml.build(*data)
    hist = [r for r in res["rows"] if r["signal_date"] <= ml.LAST_SESSION_BEFORE]
    s = ml.summarise(hist, res["control"], res["arrays"])
    assert s["entries"] == 69 and s["closed"] == 69
    assert s["mean"] == pytest.approx(0.012566, abs=1e-6)
    train = ml.summarise([r for r in hist if r["signal_date"] < pd.Timestamp("2019-01-01")], res["control"], res["arrays"])
    assert train["entries"] == 17 and train["mean"] == pytest.approx(0.019246, abs=1e-6)
    assert all(r["status"] != "pending_entry" for r in hist)
    assert s["pullback_episodes"] <= s["entries"] and s["uptrend_phases"] <= s["pullback_episodes"]


def test_last_bar_signal_is_pending_and_mid_hold_is_open(data):
    frame, regime = data
    cut = frame.index.get_loc(pd.Timestamp("2017-07-12")) + 1
    rows = ml.build(frame.iloc[:cut], regime.loc[:frame.index[cut - 1]])["rows"]
    assert rows[-1]["status"] == "pending_entry" and rows[-1].get("net_return") is None
    rows = ml.build(frame.iloc[:cut + 2], regime.loc[:frame.index[cut + 1]])["rows"]
    first = [r for r in rows if r["signal_date"] == pd.Timestamp("2017-07-12")][0]
    assert first["status"] == "open" and first["net_return"] is None
    assert ml.ledger_frame(rows).iloc[-1].status in ("skipped_lockout", "open")


def test_failed_fetch_writes_nothing(tmp_path, monkeypatch):
    def boom(sym, now):
        raise SystemExit("missing")
    monkeypatch.setattr(ml, "fetch_fresh", boom)
    with pytest.raises(SystemExit):
        ml.run(offline=False, out=tmp_path / "k")
    assert not (tmp_path / "k").exists()


def test_revised_overlap_is_rejected(data):
    frame, _ = data
    fresh = frame.iloc[-10:].copy()
    fresh.iloc[-1, fresh.columns.get_loc("Close")] *= 1.01
    with pytest.raises(SystemExit):
        ml._check_fresh(frame, fresh, "x")
    more = frame.iloc[-10:].copy()
    more.loc[frame.index[-1] + pd.Timedelta(days=3)] = more.iloc[-1]
    assert len(ml._check_fresh(frame, more, "x")) == len(frame) + 1


@pytest.mark.parametrize("symbol", [ml.SYMBOL, ml.REGIME])
def test_naver_only_includes_confirmed_regular_bars(monkeypatch, symbol):
    index = pd.DatetimeIndex(["2026-11-27", "2026-11-30"])
    bars = pd.DataFrame({"Open": 10., "High": 12., "Low": 9., "Close": [11., 12.],
                         "Volume": 100., "Halt": False}, index=index)
    calls = []

    def naver(code, *, count):
        calls.append(code)
        return bars.copy()

    monkeypatch.setattr(ml, "fetch_naver", naver)
    # Keep the real exchange calendar and its one-hour close confirmation delay.
    cutoff = pd.Timestamp("2026-11-30 16:30", tz="Asia/Seoul")
    original = ml.completed_sessions
    monkeypatch.setattr(ml, "completed_sessions", lambda market, start, now: original(market, index[0], now))
    assert ml.fetch_fresh(symbol, cutoff - pd.Timedelta(seconds=1)).index.tolist() == [index[0]]
    assert ml.fetch_fresh(symbol, cutoff).index.tolist() == list(index)
    assert calls == [symbol.removesuffix(".KS")] * 2
    bars.drop(index[-1], inplace=True)
    with pytest.raises(SystemExit, match="missing completed"):
        ml.fetch_fresh(symbol, cutoff)


def test_offline_rerun_is_identical_and_no_sample_text(tmp_path):
    m1 = ml.run(offline=True, out=tmp_path)
    first = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    ml.run(offline=True, out=tmp_path)
    assert first == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert m1["new_signals"] == 0 and m1["summary"] == ml.NO_SAMPLE == m1["new_period"]
