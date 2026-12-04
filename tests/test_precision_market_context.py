"""Cold/warm views consume identical eligible market inputs without rescoring."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from stock_lab_core.precision_market_context import resolve_precision_market_snapshot
from stock_lab_core.today_queue_session import SUMMARY_KEY, SIGNATURE_KEY, LAST_RUN_KEY
from stock_lab_core.today_queue import build_today_queue_signature as signature
from tests.test_today_restore_session import fixture, restore
from tests.test_precision_plan_panel import display_app, held_decision


def resolve(state, base, load, *, snapshot=None, owner="user", context="account-context", logic="test"):
    return resolve_precision_market_snapshot(state, current_snapshot=snapshot, owner=owner,
        raw_watch_items=base, mode="계좌", logic_version=logic, account_context=context,
        build_items=lambda items: items, signature=signature, load=load)


def test_cold_and_today_restored_inputs_equal_without_writing_state(tmp_path):
    base, _, frame, flow, sig, at, load = fixture(tmp_path)
    cold = {"fin_score_map": {"T0": 4}, "_today_full_calculation_count": 0}
    before = deepcopy(cold)
    a, am = resolve(cold, base, load)
    assert cold == before  # no new readiness, timestamp, score or full calculation
    warm = {}
    restore(warm, base, load)
    b, bm = resolve(warm, base, load, snapshot=warm["today_market_flow_snapshot"])
    pd.testing.assert_frame_equal(a["flow_df"], b["flow_df"])
    assert am == bm
    assert am["시장맥락원계산시각"] == at == warm[LAST_RUN_KEY]
    pd.testing.assert_frame_equal(warm[SUMMARY_KEY], frame)
    a["flow_df"].iloc[0, 1] = 999
    assert b["flow_df"].iloc[0, 1] == 3.25


@pytest.mark.parametrize("change", ["expired", "account", "watch", "revision", "cleared", "owner"])
def test_rejected_saved_inputs_never_fall_back_to_stale_flow(tmp_path, change):
    base, _, frame, flow, sig, at, load = fixture(tmp_path, age=121 if change == "expired" else 0)
    state = {SUMMARY_KEY: frame, SIGNATURE_KEY: sig, LAST_RUN_KEY: at, "today_queue_summary_owner": "user"}
    if change == "cleared":
        state["_today_queue_cleared_owners"] = {"user"}
    result, meta = resolve(state, base + ({"ticker": "changed"},) if change == "watch" else base,
        load, snapshot=flow if change != "owner" else None,
        owner="other" if change == "owner" else "user",
        context="changed" if change == "account" else "account-context",
        logic="changed" if change == "revision" else "test")
    assert result == {}
    assert meta["시장맥락출처"] == "저장본 미사용"
    assert state[LAST_RUN_KEY] == at


def test_new_live_flow_wins_without_loading_old_data(tmp_path):
    base, _, frame, _, sig, at, _ = fixture(tmp_path, age=121)
    state = {SUMMARY_KEY: frame, SIGNATURE_KEY: sig, LAST_RUN_KEY: at, "today_queue_summary_owner": "user"}
    live = {"flow_df": pd.DataFrame({"Ticker": ["QQQ"], "score": [80]})}
    result, meta = resolve(state, base, lambda **kw: pytest.fail("Must not load old snapshot"), snapshot=live)
    assert result is live
    assert meta["시장맥락출처"] == "현재 세션 돈흐름"


@pytest.mark.parametrize("ticker", ["GOOGL", "MSFT", "SOXL", "SOXS", "379800.KS", "418660.KS", "0025N0.KS"])
def test_same_frozen_market_restores_gate_without_modifying_scores_or_amounts(tmp_path, ticker):
    from stock_lab_core.decision_workflow import attach_market_execution_context
    from stock_lab_core.execution_gate import apply_execution_gate_columns
    base, _, _, _, _, _, load = fixture(tmp_path)
    cold = {}
    snapshot, _ = resolve(cold, base, load)
    warm = {}
    restore(warm, base, load)
    recovered, _ = resolve(warm, base, load, snapshot=warm["today_market_flow_snapshot"])
    def guard(flow):
        return {"mode": "위험" if flow else "방어", "action": "신규매수 중단" if flow else "정찰만",
                "kr_stats": {"mode": "주의"}, "us_stats": {"mode": "주의"}}
    frame = pd.DataFrame([{"티커": ticker, "종목명": ticker, "판정코드": "NEW_ENTRY_LEADER",
        "판정분류": "buyish", "🔥기술적 타점": "분할 검토", "RR값": 2., "Adj점수": 7,
        "금액": 12345., "매크로상태": "NORMAL"}])
    original = frame.copy(deep=True)
    a = apply_execution_gate_columns(attach_market_execution_context(frame, guard(snapshot)))
    b = apply_execution_gate_columns(attach_market_execution_context(frame, guard(recovered)))
    pd.testing.assert_frame_equal(a, b)
    assert a.iloc[0]["게이트상태"] == "방어우선"
    pd.testing.assert_frame_equal(a[original.columns], original)
    pd.testing.assert_frame_equal(frame, original)


def test_missing_flow_can_expose_execution_amount_but_reconnected_market_blocks_it(display_app):
    from stock_lab_core.decision_workflow import attach_market_execution_context
    from stock_lab_core.execution_gate import apply_execution_gate_columns
    app, _ = display_app
    decision = held_decision(buy_amt=140000, current_w=1., decision_code="NEW_ENTRY_LEADER",
        chart_final_check={"execution_allowed": True, "block_count": 0, "core_missing_ids": [], "final_label": "통과"})
    raw = pd.DataFrame([{"티커": "QGEN", "종목명": "Test", "판정분류": "buyish", "RR값": 2.,
                         "매크로상태": "NORMAL", "판정코드": "NEW_ENTRY_LEADER"}])
    plans = []
    for guard in [
        {"mode": "방어", "kr_stats": {"mode": "주의"}, "us_stats": {"mode": "주의"}},
        {"mode": "위험", "action": "신규매수 중단"},
    ]:
        workflow = apply_execution_gate_columns(attach_market_execution_context(raw, guard)).iloc[0].to_dict()
        plans.append(app.render_entry_execution_plan("Test", "QGEN", {**decision, "execution_workflow": workflow}))
    assert plans[0]["amount_split"][1]["값"].startswith("1차 $")
    assert plans[1]["amount_split"][1]["값"].startswith("0 · 오늘")
    # Original plan numbers/sizing stay the same; only the existing gate limits action.
    for key in ("target", "stop", "rr_now", "current_price", "status"):
        assert plans[0][key] == plans[1][key]
    assert decision["buy_amt"] == 140000


def test_mismatch_diagnostics_describe_only_reproducible_groups():
    from stock_lab_core.precision_market_context import _mismatch_evidence
    from stock_lab_core.today_restore_inputs import SCHEMA_VERSION
    at = datetime.now(timezone.utc).isoformat()
    original = {"acc_filter": ["test"], "_app_krw_cash": 150, "fin_score_map": {"X": 2}}
    def fingerprint(*, input_state):
        return repr((input_state.get("acc_filter"), input_state.get("_app_krw_cash"),
                     input_state.get("fin_score_map")))
    envelope = {"account_context": fingerprint(input_state=original), "account_inputs": original,
                "version": SCHEMA_VERSION, "calculated_at": at}
    state = {**original, "_app_krw_cash": 160, "fin_score_map": {"X": 3}}
    result = _mismatch_evidence(state, envelope, fingerprint)
    assert result == {"시장맥락차이항목": "현금, 보유 종목 재무점수", "시장맥락저장본시각": at,
                      "시장맥락저장본유효기간": "2시간 이내", "시장맥락재무점수차이": "X 저장 2→현재 3"}
    assert original["_app_krw_cash"] == 150
    assert _mismatch_evidence(state, {**envelope, "account_context": "unverified"}, fingerprint) == {}


def test_empty_live_mapping_reports_missing_without_replacing_it(tmp_path):
    base, _, _, _, _, _, load = fixture(tmp_path)
    empty = {}
    selected, meta = resolve({}, base, load, snapshot=empty)
    assert selected is empty and "미확인" in meta["시장맥락상태"]
