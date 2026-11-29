"""TQQQ·UPRO mock ledgers: report rules, independent files, failure writes nothing, idempotent. No network."""

from pathlib import Path
import json
import sys

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import mock_drop_ledger as ml  # noqa: E402
import short_term_products_engine as eng  # noqa: E402


@pytest.fixture
def tmp_out(tmp_path, monkeypatch):
    for sym in ml.CONFIGS:
        monkeypatch.setitem(ml.CONFIGS[sym], "out", tmp_path / sym)
    return tmp_path


def test_rules_are_the_report_rules_and_qld_has_no_ledger():
    assert ml.rule("TQQQ")["drop"] == 0.30 and ml.rule("UPRO")["drop"] == 0.20
    for sym in ml.CONFIGS:
        r = ml.rule(sym)
        assert r["lookback"] == 20 and r["stop"] == 0.10 and r["hold"] == 10 and tuple(r["targets"]) == (0.10, 0.20)
    assert "QLD" not in ml.CONFIGS
    assert ml.CONFIGS["TQQQ"]["out"] != ml.CONFIGS["UPRO"]["out"]


@pytest.mark.parametrize("sym,drop,count", [("TQQQ", 0.30, 32), ("UPRO", 0.20, 48)])
def test_history_matches_report_engine(sym, drop, count):
    frame = ml.load_snapshot(sym)
    res = ml.build(sym, frame)
    entered = [r for r in res["history"] if r["status"] == "entered"]
    assert len(entered) == count and res["new"] == []
    raw = pd.read_csv(ml.PRODUCTS / f"{sym}.csv", index_col="Date", parse_dates=True)
    a = eng.arrays(raw)
    led = eng.entries(raw, "fixed", drop, 10, eng.sigma60(raw.Close))
    for t in (0.10, 0.20):
        ref = [eng.simulate(a, e, t, 0.10, 10)["net_return"] for e in led]
        assert np.allclose([r["arms"][t]["net_return"] for r in entered], ref, atol=1e-10)


def test_upro_trades_and_independent_events_are_separate():
    res = ml.build("UPRO", ml.load_snapshot("UPRO"))
    s = ml.stats(res["history"], 0.10)
    assert s["entries"] == 48 and s["independent_events"] == 15
    assert s["first_per_event"]["n"] == 15 and s["trades"]["n"] == 48
    assert all(r["mae"] <= 0 for r in res["history"] if r["status"] == "entered")


def test_failed_fetch_writes_nothing_and_other_symbol_untouched(tmp_out, monkeypatch):
    ml.run("UPRO", offline=True)
    before = {p.name: p.read_bytes() for p in (tmp_out / "UPRO").iterdir()}

    def boom(sym, now):
        raise SystemExit(f"{sym}: missing completed sessions, not filled: ['2026-11-30']")
    monkeypatch.setattr(ml, "fetch_new", boom)
    with pytest.raises(SystemExit):
        ml.run("TQQQ", offline=False)
    assert not (tmp_out / "TQQQ").exists()
    assert {p.name: p.read_bytes() for p in (tmp_out / "UPRO").iterdir()} == before


def test_rerun_same_data_is_identical(tmp_out):
    ml.run("TQQQ", offline=True)
    first = {p.name: p.read_bytes() for p in (tmp_out / "TQQQ").iterdir()}
    ml.run("TQQQ", offline=True)
    assert {p.name: p.read_bytes() for p in (tmp_out / "TQQQ").iterdir()} == first
    m = json.loads(first["manifest.json"])
    assert m["summary"] == "신규 신호 0건·성과 미산출" and m["last_mock_entry"] == "2026-11-20"
    assert m["lockout_sessions_left"] == 5


def test_record_refuses_duplicates_and_bad_decision(tmp_out):
    ml.record("UPRO", "2026-12-10", "보류", "레버리지 방어", "테스트", "2026-12-11 06:30 KST", "운영 화면")
    with pytest.raises(SystemExit):
        ml.record("UPRO", "2026-12-10", "허용", "-", "중복", "x", "y")
    with pytest.raises(SystemExit):
        ml.record("UPRO", "2026-12-11", "매수", "-", "잘못", "x", "y")
    assert ml.load_app_status("UPRO")["2026-12-10"]["market_defense"] == "레버리지 방어"
    assert ml.load_app_status("TQQQ") == {}


def test_combine_rejects_revised_overlap():
    snap = ml.load_snapshot("TQQQ")
    fresh = snap.tail(3).copy()
    fresh.loc[fresh.index[-1], "Close"] *= 1.5
    with pytest.raises(SystemExit):
        ml.combine(snap, fresh)


def test_upro_manifest_keeps_synthetic_separate():
    m = json.loads((ROOT / "docs/research/upro_drop_rebound_forward/manifest.json").read_text(encoding="utf-8"))
    assert "합산 금지" in m["synthetic_stress_reference"]["label"]
    assert "실전 매수 허용 미승인" in m["purpose"]


def test_app_does_not_import_research_ledgers():
    for path in [ROOT / "app.py", *(ROOT / "stock_lab_core").glob("*.py")]:
        text = path.read_text(encoding="utf-8")
        assert "mock_drop_ledger" not in text and "tqqq_deep_drop_forward" not in text
