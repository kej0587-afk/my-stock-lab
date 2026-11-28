"""Read a validated Today flow input without running Today or changing account state."""
from copy import deepcopy

import pandas as pd

from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.today_restore_inputs import flow_input_identity
from stock_lab_core.today_restore_session import restore_discovery_context
from stock_lab_core.today_queue_session import SUMMARY_KEY, LAST_RUN_KEY, STALE_KEY


def resolve_precision_market_snapshot(state, *, current_snapshot, owner, raw_watch_items,
        mode, logic_version, account_context, build_items, signature, load,
        account_context_for_scores=None):
    """Recheck saved scope/expiry on every use; do not overwrite a newer live flow.

    Restoration runs on a shadow mapping. No scores, Today result, calculation
    time, amount, UI readiness or cache lifetime are written to the real session.
    The caller still computes the market guard from the selected source inputs.
    """
    frame = state.get(SUMMARY_KEY) if state.get("today_queue_summary_owner") == owner else None
    envelope = frame.attrs.get("today_restore_inputs", {}) if isinstance(frame, pd.DataFrame) else {}
    saved_flow = envelope.get("flow_snapshot") if isinstance(envelope, dict) else None
    same_saved_flow = (isinstance(current_snapshot, dict) and isinstance(saved_flow, dict)
                       and bool(flow_input_identity(saved_flow))
                       and flow_input_identity(current_snapshot) == flow_input_identity(saved_flow))
    if isinstance(current_snapshot, dict) and not same_saved_flow:
        return current_snapshot, {"시장맥락출처": "현재 세션 돈흐름", "시장맥락상태": "연결",
                                  "시장맥락원계산시각": ""}
    if not owner:
        return {}, {"시장맥락출처": "저장본 미사용", "시장맥락상태": "소유자 미확인",
                      "시장맥락원계산시각": ""}
    shadow = dict(state)
    restored = restore_discovery_context(
        shadow, owner=owner, raw_watch_items=raw_watch_items, mode=mode,
        logic_version=logic_version, account_context=account_context, flow_snapshot=None,
        build_items=build_items, signature=signature, load=load,
        account_context_for_scores=account_context_for_scores,
    )
    if restored:
        snapshot = shadow.get("today_market_flow_snapshot")
        if isinstance(snapshot, dict):
            return deepcopy(snapshot), {"시장맥락출처": "유효 오늘점검 원입력",
                "시장맥락상태": "계좌·입력·유효기간 일치", "시장맥락원계산시각": shadow.get(LAST_RUN_KEY, "")}
    rejected = shadow.get(SUMMARY_KEY)
    reason = rejected.attrs.get(STALE_KEY, "") if isinstance(rejected, pd.DataFrame) else ""
    # Explicit empty mapping prevents downstream None-fallback to rejected session data.
    return {}, {"시장맥락출처": "저장본 미사용", "시장맥락상태": reason or "돈흐름 원입력 미연결",
                  "시장맥락원계산시각": ""}


register_loaded_source(__name__, __file__)
