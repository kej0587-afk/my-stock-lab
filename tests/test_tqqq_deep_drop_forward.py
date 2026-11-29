"""TQQQ −30% mock ledger: same rule as the 11-29 report, split from live signals. No network."""

from pathlib import Path
import json
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))
import tqqq_deep_drop_forward as tq  # noqa: E402
import short_term_products_engine as eng  # noqa: E402


def test_rule_is_report_rule_with_existing_soxl_exits():
    assert tq.RULE["drop"] == 0.30 and tq.RULE["lookback"] == 20
    assert tq.RULE["stop"] == 0.10 and tq.RULE["hold"] == 10 and tuple(tq.RULE["targets"]) == (0.10, 0.20)


def test_history_matches_report_engine():
    frame = tq.load_snapshot()
    res = tq.build(frame)
    entered = [r for r in res["history"] if r["status"] == "entered"]
    assert res["new"] == []
    raw = pd.read_csv(tq.SNAPSHOT, index_col="Date", parse_dates=True)
    a = eng.arrays(raw)
    led = eng.entries(raw, "fixed", 0.30, 10, eng.sigma60(raw.Close))
    assert [raw.index[e["entry_index"]] for e in led] == [r["entry_date"] for r in entered]
    for t in (0.10, 0.20):
        ours = [r["arms"][t]["net_return"] for r in entered]
        ref = [eng.simulate(a, e, t, 0.10, 10)["net_return"] for e in led]
        assert np.allclose(ours, ref, atol=1e-10)


def test_year_groups_split_2020_2022_from_other_years():
    assert tq.year_group("2020-03-16") == "2020년"
    assert tq.year_group("2022-05-09") == "2022년"
    assert tq.year_group("2025-04-07") == "그 외 연도"


def test_no_new_signal_text_and_manifest_is_research_only():
    assert tq.summary_text([]) == "신규 신호 0건·성과 미산출"
    m = json.loads((ROOT / "docs/research/tqqq_deep_drop_forward/manifest.json").read_text(encoding="utf-8"))
    assert "실제 매수 신호 아님" in m["purpose"] and m["history_window"] == ["2010-03-11", "2026-11-27"]


def test_app_does_not_import_research_ledger():
    for path in [ROOT / "app.py", *(ROOT / "stock_lab_core").glob("*.py")]:
        assert "tqqq_deep_drop_forward" not in path.read_text(encoding="utf-8")
