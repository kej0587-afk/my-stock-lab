"""Individual-stock mock ledgers: research numbers reproduced, per-stock failure isolation, nothing written on total
failure, idempotent. No network (fetchers injected)."""

from pathlib import Path
import sys

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import mock_stock_ledgers as ml  # noqa: E402

NOW = pd.Timestamp("2026-11-28 12:00", tz="UTC")   # after the 11-27 sessions, before the next ones


@pytest.mark.parametrize("market,closed,mean", [("us", 2376, 0.0121699), ("kr", 1714, 0.0110964)])
def test_history_reproduces_report_pick(market, closed, mean, tmp_path):
    m = ml.run(market, offline=True, out=tmp_path)
    assert m["history"]["closed"] == closed
    assert m["history"]["mean"] == pytest.approx(mean, abs=1e-6)
    assert m["new_signals"] == 0 and m["summary"] == ml.NO_SAMPLE == m["new_period"]
    assert ml.CONFIGS[market]["stop"] is None


def test_rules_are_fixed():
    assert (ml.CONFIGS["us"]["strategy"], ml.CONFIGS["us"]["k"], ml.CONFIGS["us"]["tp_m"], ml.CONFIGS["us"]["hold"]) == \
        ("uptrend_pullback", 1.0, 1.5, 10)
    assert (ml.CONFIGS["kr"]["strategy"], ml.CONFIGS["kr"]["k"], ml.CONFIGS["kr"]["tp_m"], ml.CONFIGS["kr"]["hold"]) == \
        ("drop_rebound", 1.5, 1.5, 10)


def _snapshot_fetcher(market, broken=()):
    frames, mframes, _, _, _ = ml.snapshot(market)
    lookup = dict(frames)
    lookup.update({ml.MARKET_SYMBOL[k]: v for k, v in mframes.items()})

    def fetch(sym):
        if sym in broken:
            raise ValueError("boom")
        return lookup[sym].iloc[-30:].copy()
    return fetch


def test_one_stock_failure_is_isolated_and_reported(tmp_path):
    m = ml.run("us", offline=False, now=NOW, out=tmp_path, fetchers={"price": _snapshot_fetcher("us", broken={"AAPL"})})
    assert "AAPL" in m["update_failed"] and "갱신 실패" in m["summary"]
    assert m["history"]["closed"] == 2376          # AAPL keeps its snapshot rows


def test_market_or_total_failure_writes_nothing(tmp_path):
    with pytest.raises(SystemExit):
        ml.run("kr", offline=False, now=NOW, out=tmp_path / "a", fetchers={"price": _snapshot_fetcher("kr", broken={"069500"})})
    assert not (tmp_path / "a").exists()
    frames = ml.snapshot("kr")[0]
    with pytest.raises(SystemExit):
        ml.run("kr", offline=False, now=NOW, out=tmp_path / "b",
               fetchers={"price": _snapshot_fetcher("kr", broken=set(frames))})
    assert not (tmp_path / "b").exists()


def test_revised_overlap_marks_stock_failed():
    frames = ml.snapshot("us")[0]
    f = frames["MSFT"]
    fresh = f.iloc[-10:].copy()
    fresh.iloc[-1, fresh.columns.get_loc("Close")] *= 1.02
    with pytest.raises(ValueError):
        ml.merge_fresh(f, fresh, ml.completed_sessions("us", f.index[-10], NOW))


def test_offline_rerun_identical(tmp_path):
    ml.run("kr", offline=True, out=tmp_path)
    a = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    ml.run("kr", offline=True, out=tmp_path)
    assert a == {p.name: p.read_bytes() for p in tmp_path.iterdir()}
