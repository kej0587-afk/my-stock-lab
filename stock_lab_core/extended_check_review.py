"""Allowlisted Today inputs and partial checks; no fetching or order permission.

Workflow is captured BEFORE enrichment/market attachment. The caller supplies
the already evaluated sideways product flag as `sideways_is_leveraged_product`
on a capture-only decision copy. Never resolve a profile/name/ticker here.
"""
from collections.abc import Mapping
import math

import numpy as np

from stock_lab_core.decision_engine import build_sideways_quality_state
from stock_lab_core.execution_gate import (
    GATE_DATA_CHECK, GATE_DEFENSE, GATE_EXECUTABLE, GATE_WAIT, GATE_WATCH_ONLY,
)
from stock_lab_core.report_build import register_loaded_source


SCHEMA = "extended-check-review/v1"
WORKFLOW_STAGE = "today_pre_enrichment"
SIDEWAYS_NUMBERS = (
    "cur_p", "ma5", "ma20", "ma50", "ma120", "rsi", "mfi", "pct_b",
    "rr_ratio", "dd", "day_ret", "regular_day_ret", "vol_ratio", "core_dca_rate",
)
SIDEWAYS_TEXT = ("trend", "rs_label", "macd", "rt_macd", "pd_zone", "mtf_bias_label", "bucket")
DECISION_FIELDS = frozenset((*SIDEWAYS_NUMBERS, *SIDEWAYS_TEXT,
    "live_ref_ret", "leveraged_drop_ret", "live_price_used", "structure_risk",
    "dec", "decision_code", "short_history", "history_days", "is_leveraged_or_inverse",
    "sideways_is_leveraged_product"))
WORKFLOW_FIELDS = frozenset(("게이트상태", "게이트근거", "게이트근거ID", "RR값", "판정코드"))
OUTER_FIELDS = frozenset(("is_etf", "has_pos"))
_ALWAYS_MISSING = ("final_ui_workflow", "valuation", "full_precision", "governance", "order_funds")
_HARD_WORDS = (
    "하드차단", "진입보류", "추격금지", "구조훼손", "추세훼손", "가격위험",
    "단기급락", "가격방어", "급락방어", "추세방어", "추매금지", "현금 확보", "원인 점검",
    "실시간 급락", "레버리지 급락", "DCA 보류", "회복 전", "시장위험", "추매중단", "보유점검",
)
_POSITIVE_WORDS = ("매수", "진입", "S급", "적립", "승인", "탑승", "반등")


def _pick(source, fields):
    source = source if isinstance(source, Mapping) else {}
    # Generated scalar fields only. Export must still apply the parent's text
    # privacy sanitizer; never serialize arbitrary mappings/objects via str().
    return {key: source[key] for key in sorted(fields) if key in source
            and (source[key] is None or isinstance(source[key],
                 (str, bool, int, float, np.bool_, np.integer, np.floating)))}


def capture_extended_check_inputs(decision, workflow, *, is_etf, has_pos):
    """Copy actual scalar values, retaining absent vs None vs false vs zero.

    `sideways_is_leveraged_product` must be the bool used by the existing Today
    sideways call. Do not add provider calls or regenerate product states.
    """
    return {"schema": SCHEMA, "workflow_stage": WORKFLOW_STAGE,
            "decision": _pick(decision, DECISION_FIELDS),
            "workflow": _pick(workflow, WORKFLOW_FIELDS),
            **_pick({"is_etf": is_etf, "has_pos": has_pos}, OUTER_FIELDS)}


def _flag(value):
    return bool(value) if isinstance(value, (bool, np.bool_)) else None


def _number(value):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, (int, float, np.integer, np.floating)):
        return False
    try:
        return math.isfinite(float(value))
    except (ValueError, OverflowError):
        return False


def _unknown(missing):
    return {"status": "미확인", "row": None, "missing": list(missing)}


def _workflow_check(decision, workflow):
    gate = workflow.get("게이트상태")
    if gate not in (GATE_DATA_CHECK, GATE_DEFENSE, GATE_EXECUTABLE, GATE_WAIT, GATE_WATCH_ONLY):
        return _unknown(["workflow.게이트상태"])
    if gate != GATE_EXECUTABLE:
        if not isinstance(workflow.get("게이트근거"), str):
            return _unknown(["workflow.게이트근거"])
        status = "미확인" if gate == GATE_DATA_CHECK else "차단" if gate == GATE_DEFENSE else "주의"
        detail = workflow["게이트근거"]
    else:
        dec = decision.get("dec")
        if not isinstance(dec, str):
            return _unknown(["decision.dec"])
        if any(word in dec for word in _HARD_WORDS):
            status, detail = "차단", f"현재 판정이 '{dec}'입니다. 신호가 풀릴 때까지 신규/추매는 보수적으로 봅니다."
        elif "프리장 반등" in dec or "본장 반등" in dec:
            note = ("본장 장중 반등은 종가, 거래량, MA5/FVG 지지 확인 후 판단합니다."
                    if "본장 반등" in dec else "프리장 반등은 정규장 초반 거래량과 지지 확인 후 판단합니다.")
            status, detail = "주의", f"현재 판정이 '{dec}'입니다. {note}"
        elif any(word in dec for word in _POSITIVE_WORDS):
            status, detail = "통과", f"현재 판정이 '{dec}'입니다. 다만 비중과 과열 여부를 함께 봅니다."
        else:
            status, detail = "주의", f"현재 판정이 '{dec}'입니다. 강한 매수 신호라기보다 확인 구간입니다."
    return {"status": "규칙 재현", "row": {"점검항목": "시스템 타점", "상태": status, "해석": detail},
            "missing": []}


def _applicability(conditions):
    # A known false conjunct proves non-applicability; unknown is never false.
    if any(value is False for value in conditions):
        return "not_applicable"
    return "applicable" if all(value is True for value in conditions) else "not_collected"


def _products(inputs, decision):
    etf, short = _flag(inputs.get("is_etf")), _flag(decision.get("short_history"))
    core = (decision["bucket"] == "core") if isinstance(decision.get("bucket"), str) else None
    rate = (float(decision["core_dca_rate"]) > 0) if _number(decision.get("core_dca_rate")) else None
    history = _applicability((etf, short))
    verification = _applicability((etf, short, core, rate))
    leverage = _flag(decision.get("sideways_is_leveraged_product"))
    # Require the actual evaluated product flag. Raw False cannot disprove the
    # name/ticker classification fallback; conflicting flags are unverified.
    raw = _flag(decision.get("is_leveraged_or_inverse"))
    if leverage is False and raw is True:
        leverage = None
    product = {
        "etf_history": {"applicability": history, **_unknown([])},
        "new_core_etf_verification": {"applicability": verification, "status": "미수집", "row": None},
        "leverage_precision": {"applicability": _applicability((leverage,)), "status": "미수집", "row": None},
    }
    for key, check in product.items():
        if check["applicability"] == "not_applicable":
            check["status"] = "해당없음"
        elif check["applicability"] == "not_collected":
            check["status"] = "미확인"
        elif key != "etf_history":
            check["status"] = "미수집"
    if history == "applicable":
        days = decision.get("history_days")
        if _number(days) and days >= 0:
            product["etf_history"].update(status="규칙 재현", row={
                "점검항목": "데이터", "상태": "주의",
                "해석": f"가격 데이터가 {int(days)}거래일 수준입니다. MA50/MA120 같은 장기 추세보다 RSI/MFI/볼린저/평단 기준 단기 관측을 우선합니다.",
            })
        else:
            product["etf_history"]["missing"] = ["decision.history_days"]
    elif history == "not_collected":
        product["etf_history"]["missing"] = ["is_etf/short_history"]
    return product


def _sideways_check(inputs, decision, workflow):
    missing = ["decision." + key for key in SIDEWAYS_NUMBERS if not _number(decision.get(key))]
    missing += ["decision." + key for key in SIDEWAYS_TEXT if not isinstance(decision.get(key), str)]
    for key in ("structure_risk", "live_price_used", "sideways_is_leveraged_product"):
        if _flag(decision.get(key)) is None:
            missing.append("decision." + key)
    if _flag(inputs.get("has_pos")) is None:
        missing.append("has_pos")
    if _flag(decision.get("live_price_used")) is True:
        for key in ("live_ref_ret", "leveraged_drop_ret"):
            if not _number(decision.get(key)):
                missing.append("decision." + key)
    if (_flag(decision.get("is_leveraged_or_inverse")) is True
            and _flag(decision.get("sideways_is_leveraged_product")) is False):
        missing.append("sideways_product_flag_conflict")
    selected_rr = workflow.get("RR값") if "RR값" in workflow else decision.get("rr_ratio")
    if not _number(selected_rr):
        missing.append("workflow.RR값" if "RR값" in workflow else "decision.rr_ratio")
    if missing:
        return _unknown(missing)
    if decision["cur_p"] <= 0:
        return _unknown(["decision.cur_p(nonpositive)"])
    state = build_sideways_quality_state(
        decision, is_leveraged_product=bool(decision["sideways_is_leveraged_product"]),
        has_pos=bool(inputs["has_pos"]),
    )
    status = state.get("status", "주의")
    if status not in {"통과", "주의", "차단"}:
        status = "주의"
    label, note = str(state.get("label", "-") or "-"), str(state.get("note", "") or "")
    # Exact existing final-check row qualifier, not a new sideways classifier.
    if status == "차단" and selected_rr < 1.0 and "손익비" in label:
        status, label = "주의", "🟡관찰 횡보: 손익비 별도 확인"
        note = "횡보 자체보다 R/R 약점이 핵심입니다. 실제 현재가 실행 차단 여부는 아래 손익비 항목에서 한 번만 판단합니다."
    reason = state.get("reason_text", "")
    return {"status": "규칙 재현", "missing": [], "state": state,
            "row": {"점검항목": "횡보/눌림 품질", "상태": status,
                    "해석": f"{label}. {note}" + (f" · {reason}" if reason else "")}}


def replay_extended_check(inputs):
    """Partial rule replay, not freshness validation, the final UI gate or funds.

    Parent must validate calculation/price identity, freshness and implementation
    version before invoking this function on a retained envelope. No permission
    is returned even when every collected row passes.
    """
    inputs = inputs if isinstance(inputs, Mapping) else {}
    result = {"status": "미확인", "workflow_stage": WORKFLOW_STAGE, "rows": [],
              "statuses": {}, "missing_scope": list(_ALWAYS_MISSING), "execution_allowed": None}
    if inputs.get("schema") != SCHEMA or inputs.get("workflow_stage") != WORKFLOW_STAGE:
        result["missing_scope"].append("schema_or_workflow_stage")
        return result
    decision = _pick(inputs.get("decision"), DECISION_FIELDS)
    workflow = _pick(inputs.get("workflow"), WORKFLOW_FIELDS)
    workflow_check = _workflow_check(decision, workflow)
    products = _products(inputs, decision)
    sideways = _sideways_check(inputs, decision, workflow)
    checks = {"workflow": workflow_check, **products, "sideways": sideways}
    result.update(workflow_check=workflow_check, product_applicability=products, sideways_check=sideways)
    for scope, check in checks.items():
        result["statuses"][scope] = check["status"]
        if check.get("row") is not None:
            result["rows"].append(check["row"])
        if check["status"] in {"미확인", "미수집"}:
            result["missing_scope"].append(scope)
    if result["rows"]:
        result["status"] = "부분 규칙 재현"
    return result


register_loaded_source(__name__, __file__)
