"""Read a validated Today flow input without running Today or changing account state."""
from copy import deepcopy

import pandas as pd

from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.today_restore_inputs import flow_input_identity, restore_expiry_reason
from stock_lab_core.today_restore_session import restore_discovery_context
from stock_lab_core.today_queue_session import SUMMARY_KEY, LAST_RUN_KEY, STALE_KEY


def _score_differences(saved_scores, current_scores, limit=6):
    """Which financial-score entries differ (saved → current); diagnostics only."""
    saved_scores = saved_scores if isinstance(saved_scores, dict) else {}
    current_scores = current_scores if isinstance(current_scores, dict) else {}
    parts = []
    for key in sorted(set(saved_scores) | set(current_scores)):
        before, after = saved_scores.get(key), current_scores.get(key)
        if before != after and after is not None:
            parts.append(f"{key} 저장 {'없음' if before is None else before}→현재 {after}")
    if not parts:
        return "현재 세션 항목 충돌 없음(저장본에만 있는 항목)"
    extra = len(parts) - limit
    return ", ".join(parts[:limit]) + (f" 외 {extra}건" if extra > 0 else "")


def _mismatch_evidence(state, saved, fingerprint):
    """Disclose only which source groups reproduce a different account signature."""
    if not callable(fingerprint) or not isinstance(saved, dict):
        return {}
    original = saved.get("account_inputs")
    groups = {"선택 계좌": ("acc_filter",), "보유·목표비중": ("_app_holdings_table",),
              "현금": ("_app_krw_cash", "_app_usd_cash"), "준비금 목표": ("_app_reserve_target_weight",),
              "보유 종목 재무점수": ("fin_score_map",)}
    try:
        if not isinstance(original, dict) or fingerprint(input_state=original) != saved["account_context"]:
            return {}
        changed = []
        for label, keys in groups.items():
            probe = dict(original)
            for key in keys:
                if key in state:
                    probe[key] = state[key]
                else:
                    probe.pop(key, None)
            if fingerprint(input_state=probe) != saved["account_context"]:
                changed.append(label)
        out = {"시장맥락차이항목": ", ".join(changed) or "분리 미확인",
                "시장맥락저장본시각": saved["calculated_at"],
                "시장맥락저장본유효기간": restore_expiry_reason(saved) or "2시간 이내"}
        if "보유 종목 재무점수" in changed:
            out["시장맥락재무점수차이"] = _score_differences(original.get("fin_score_map"), state.get("fin_score_map"))
        return out
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return {}


def resolve_precision_market_snapshot(state, *, current_snapshot, owner, raw_watch_items,
        mode, logic_version, account_context, build_items, signature, load,
        account_context_for_scores=None, account_context_for_state=None):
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
        return current_snapshot, {"시장맥락출처": "현재 세션 돈흐름",
                                  "시장맥락상태": "연결" if current_snapshot else "빈 응답 · 돈흐름 원입력 미확인",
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
    evidence = {}
    if reason == "계좌·입력맥락 불일치 · 재계산 필요" and shadow.get("today_queue_summary_owner") == owner:
        evidence = _mismatch_evidence(state, rejected.attrs.get("today_restore_inputs"), account_context_for_state)
    # Explicit empty mapping prevents downstream None-fallback to rejected session data.
    return {}, {"시장맥락출처": "저장본 미사용", "시장맥락상태": reason or "돈흐름 원입력 미연결", **evidence,
                  "시장맥락원계산시각": ""}


register_loaded_source(__name__, __file__)
