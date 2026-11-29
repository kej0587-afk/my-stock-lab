"""2026-11-29 user rules for 급락 반등 단기 스윙: forward mock ledger equals the #108 rule; research record only."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stock_lab_core import drop_rebound_forward as fw

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "docs/research/soxl_drawdown_20261127"


def test_full_history_matches_pr108_close_confirmed_peak20():
    frame = fw.completed_bars(pd.read_csv(SNAPSHOT / "prices.csv", index_col="Date", parse_dates=True))
    rows, _ = fw.chain(frame)
    entered = [r for r in rows if r["status"] == "entered"]
    trades = pd.read_csv(SNAPSHOT / "trades.csv")
    trades = trades[(trades.reference == "previous_20_highest_close") & (trades["mode"] == "close_confirmed")]
    signals = pd.read_csv(SNAPSHOT / "signals.csv")
    signals = signals[(signals.reference == "previous_20_highest_close") & (signals["mode"] == "close_confirmed")]
    assert len(rows) == len(signals) == 912
    assert sum(r["status"] == "lockout" for r in rows) == int((signals.status == "common_lockout").sum()) == 772
    assert len(entered) == 140
    for target in (0.10, 0.20):
        expected = trades[trades.target == target].sort_values("trade_id").reset_index(drop=True)
        for k, row in enumerate(entered):
            arm, exp = row["arms"][target], expected.iloc[k]
            assert str(row["entry_date"].date()) == exp.entry_date
            assert row["entry_fill"] == pytest.approx(exp.entry_fill, abs=1e-9)
            assert arm["state"] == "closed"
            assert (str(arm["exit_date"].date()), arm["exit_reason"]) == (exp.exit_date, exp.exit_reason)
            assert arm["net_return"] == pytest.approx(exp.net_return, abs=1e-9)
    assert str(entered[-1]["entry_date"].date()) == str(fw.ANCHOR_ENTRY.date())


def bars(closes, start="2026-10-01"):
    idx = pd.bdate_range(start, periods=len(closes))
    c = np.asarray(closes, dtype=float)
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Dividends": 0.0}, index=idx)


def frame_with_anchor(tail):
    # 20 flat sessions at 100, the anchor (2026-11-24) and then `tail` sessions after it.
    idx = pd.bdate_range(end=fw.ANCHOR_ENTRY, periods=25)
    base = bars([100.0] * 25).set_index(idx)
    after = pd.bdate_range(fw.ANCHOR_ENTRY + pd.Timedelta(days=1), periods=len(tail))
    extra = bars(tail).set_index(after)
    return pd.concat([base, extra])


def test_no_new_signal_reads_zero_and_uncomputed():
    ledger = fw.forward_ledger(frame_with_anchor([100.0] * 3), app_status={})
    assert ledger["status"] == "ok" and ledger["rows"] == []
    assert fw.defense_comparison(ledger)["text"] == "신규 신호 0건·성과 미산출"


def test_lockout_from_anchor_then_next_open_entry_with_user_fields():
    tail = [70.0] * 12 + [72.0]
    ledger = fw.forward_ledger(frame_with_anchor(tail), app_status={})
    rows = ledger["rows"]
    after = [r for r in rows if r["signal_date"] > fw.LAST_SESSION_BEFORE_CRITERIA]
    assert all(r["status"] in ("lockout", "entered", "pending_open") for r in after)
    entered = [r for r in after if r["status"] == "entered"]
    assert entered, "first signal after the lockout must enter at the next open"
    first = entered[0]
    # Lockout = anchor entry day + 9 sessions; the close on the last locked session enters the next open.
    frame = fw.completed_bars(frame_with_anchor(tail))
    anchor = frame.index.get_loc(fw.ANCHOR_ENTRY)
    assert frame.index.get_loc(first["entry_date"]) == anchor + 10
    assert first["entry_fill"] == pytest.approx(float(frame.Open.iloc[anchor + 10]) * 1.001)
    assert first["stop_price"] == pytest.approx(first["entry_fill"] * 0.9)
    assert first["target_prices"][0.20] == pytest.approx(first["entry_fill"] * 1.2)
    shown = fw.display_rows(ledger, current_gate="보류 · 레버리지 시장방어")
    keys = list(shown[0])
    for key in ("신호일", "기준가(직전 20일 최고 종가)", "모의 진입가", "익절가 +10% / +20%", "손절가 −10%", "최대 보유일",
                "당시 앱 허용/보류와 이유"):
        assert key in keys
    locked = [s for s, r in zip(shown, after) if r["status"] == "lockout"]
    assert all(s["모의 진입가"].startswith("없음 · 재진입 제한") for s in locked)
    assert all(s["당시 앱 허용/보류와 이유"].startswith("미기록") for s in shown[:-1])


def test_pending_open_and_app_status_record():
    tail = [100.0] * 9 + [70.0]  # signal on the last bar, lockout already over
    ledger = fw.forward_ledger(frame_with_anchor(tail), app_status={})
    last = ledger["rows"][-1]
    assert last["status"] == "pending_open"
    shown = fw.display_rows(ledger, current_gate="보류 · 레버리지 시장방어")[-1]
    assert shown["모의 진입가"].startswith("다음 정규장 시가 대기")
    assert shown["당시 앱 허용/보류와 이유"] == "현재 화면: 보류 · 레버리지 시장방어 (기록 전)"
    key = last["signal_date"].strftime("%Y-%m-%d")
    recorded = {key: {"app_decision": "보류", "reason": "레버리지 시장방어", "captured_at_kst": "2026-12-09 06:20 KST"}}
    again = fw.forward_ledger(frame_with_anchor(tail), app_status=recorded)
    assert fw.display_rows(again)[-1]["당시 앱 허용/보류와 이유"].startswith("보류 · 레버리지 시장방어")


def test_defense_comparison_counts_only_recorded_closed_arms():
    tail = [100.0] * 9 + [70.0, 70.0] + [63.0] * 3  # entry then a stop for both arms
    ledger = fw.forward_ledger(frame_with_anchor(tail), app_status={})
    entered = [r for r in ledger["rows"] if r["status"] == "entered"]
    assert entered and entered[0]["arms"][0.10]["state"] == "closed"
    key = entered[0]["signal_date"].strftime("%Y-%m-%d")
    held = fw.forward_ledger(frame_with_anchor(tail), app_status={key: {"app_decision": "보류"}})
    summary = fw.defense_comparison(held)
    assert summary["by_target"][0.10]["held_avoided_loss"] == 1
    assert summary["by_target"][0.10]["held_missed_gain"] == 0
    assert "보류 중 손실 회피 1" in summary["text"]


def test_missing_anchor_or_live_row_is_not_a_signal():
    assert fw.forward_ledger(bars([100.0] * 30, start="2026-12-01"))["status"] == "data_gap"
    frame = frame_with_anchor([100.0] * 9 + [70.0])
    frame["LiveQuoteOnly"] = False
    frame.iloc[-1, frame.columns.get_loc("LiveQuoteOnly")] = True
    assert fw.forward_ledger(frame, app_status={})["rows"] == []


def test_app_status_file_starts_empty_and_is_never_allow_by_default():
    assert fw.load_app_status() == {}
    assert fw.load_app_status(ROOT / "nope.csv") == {}


def test_drop_screen_is_read_only_and_shows_rules_and_zero_sample():
    from copy import deepcopy
    from contextlib import nullcontext
    from stock_lab_core import soxl_short_view as view
    from stock_lab_core import soxl_strategy_select as ss

    class UI:
        def __init__(self):
            self.session_state, self.text, self.tables = {}, [], []
        def expander(self, *a, **k): return nullcontext()
        def radio(self, label, options, **k): return ss.DROP
        def markdown(self, t): self.text.append(t)
        caption = info = warning = markdown
        def table(self, rows): self.tables.append(rows)
        def dataframe(self, rows, **k): self.tables.append(rows)

    decision = {"execution_workflow": {"게이트상태": "방어우선", "게이트근거": "레버리지 시장방어"}, "buy_amt": 0}
    before = deepcopy(decision)
    ui = UI()
    view.render_soxl_short_observation(ui, "SOXL", decision, daily=frame_with_anchor([100.0] * 3))
    text = " ".join(ui.text)
    assert decision == before and ui.session_state == {}
    assert "급락 반등 단기 스윙" in text and "신규 신호 0건·성과 미산출" in text
    assert all(line in text for line in ss.DROP_RULE_LINES)
    assert "과거 비교(#108" in text
