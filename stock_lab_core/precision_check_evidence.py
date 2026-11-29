"""Allowlisted evidence from the actual precision final-check invocation.

No fetching, account context, full decision dictionaries, or permission changes.
Only alignment and independent aggregation are replayed. Product/valuation
outputs are captured results, not raw-math or full-final-label reconstructions.
The caller takes raw_rows BEFORE alignment and supplies final governance AFTER
the app's core_missing additions. Neither those additions nor final permission
are reconstructed here.
"""

from collections.abc import Mapping
from datetime import date, datetime
import math
from numbers import Integral, Real
import re

from stock_lab_core.decision_workflow import align_precision_final_check_rows
from stock_lab_core.decision_governance import independent_check_summary


SCHEMA = "precision_check_evidence_v1"
DECISION_FIELDS = (
    "decision_code", "dec", "bucket", "asset_class", "trend", "rs_label",
    "structure_risk", "live_gap_shock", "short_history", "history_days",
    "is_leveraged_or_inverse", "cur_p", "ma20", "mfi", "rsi", "pct_b", "dd", "day_ret",
    "current_w", "target_w", "core_dca_rate", "core_dca_label", "mtf_bias_label", "mtf_bias_text",
    "rr_ratio", "rr_stop", "rr_target", "rr_target_is_projection",
)
WORKFLOW_FIELDS = (
    "게이트상태", "게이트근거", "게이트근거ID", "RR값", "R/R성격", "R/R출처",
    "데이터상태", "시장실행상태", "상위시간대상태", "🔥기술적 타점",
)
LEVERAGED_FIELDS = (
    "profile_key", "dca_stage", "dca_multiple", "dca_note", "recovery_label",
    "recovery_state", "recovery_passed", "underlying_1w_avg",
)
TIMING_FIELDS = ("status", "entry1_verdict", "technical_entry_ready")
NEW_ETF_FIELDS = ("verdict_code", "verdict", "detail")
SIDEWAYS_FIELDS = ("status", "label", "note", "reason_text")
ROW_FIELDS = ("점검항목", "상태", "해석", "근거ID", "집계")
EVIDENCE_FIELDS = ("근거ID", "상태", "대표항목", "연결항목")
VALUATION_DATA_FIELDS = (
    "currentPrice", "regularMarketPrice", "targetMeanPrice", "targetMedianPrice",
    "numberOfAnalystOpinions", "forwardPE", "trailingPE", "priceToBook",
    "priceToSalesTrailing12Months", "pegRatio", "revenueGrowth", "earningsGrowth",
    "profitMargins", "operatingMargins", "annualRevenue", "totalRevenue", "revenue",
    "annualOperatingIncome", "annualNetIncome", "netIncomeToCommon", "netIncome",
    "marketCap", "sharesOutstanding", "trailingEps", "forwardEps", "bookValue",
    "ebitda", "enterpriseValue", "enterpriseToEbitda",
)
ANALYST_FIELDS = (
    "애널목표상태", "애널목표종류", "애널목표가", "애널참여수", "애널가격기준",
    "애널목표출처", "애널목표기준일", "애널목표조회시각",
)
_PRIVATE = re.compile(
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|\bBearer\s+\S+|\bsk[-_]\w+|"
    r"(?:api[_ -]?key|access[_ -]?token|authorization|password|owner_email|계좌번호)\s*[:=]|"
    r"https?://[^\s]*[?@]", re.I,
)
_STATUSES = ("통과", "주의", "미확인", "차단")


def _scalar(value):
    """Never stringify objects or recursively copy arbitrary provider metadata."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, str):
        return value if len(value) <= 4000 and not _PRIVATE.search(value) else None
    return None


def _pick(value, fields):
    return {key: _scalar(value[key]) for key in fields if key in value} if isinstance(value, Mapping) else {}


def _capture(value, fields, *, not_applicable=False, evaluated_empty=False):
    values = _pick(value, fields)
    if not_applicable or (evaluated_empty and isinstance(value, Mapping) and not value):
        status = "not_applicable"
    else:
        status = "captured" if values else "not_collected"
    return {"status": status, "values": values}


def _rows(value, fields=ROW_FIELDS):
    if not isinstance(value, (list, tuple)):
        return {"status": "not_collected", "rows": []}
    rows = [_pick(row, fields) for row in value if isinstance(row, Mapping)]
    complete = len(rows) == len(value) and all(
        all(isinstance(row.get(key), str) for key in fields[:3]) for row in rows)
    return {"status": "captured" if complete else "incomplete", "rows": rows}


def _governance(value):
    if not isinstance(value, Mapping):
        return {"status": "not_collected", "values": {}}
    result = _pick(value, ("policy_version", "duplicate_count"))
    if isinstance(value.get("status_counts"), Mapping):
        result["status_counts"] = _pick(value["status_counts"], _STATUSES)
    if isinstance(value.get("core_missing_ids"), (list, tuple)):
        result["core_missing_ids"] = [_scalar(v) for v in value["core_missing_ids"]]
    if isinstance(value.get("evidence"), (list, tuple)):
        result["evidence"] = [_pick(row, EVIDENCE_FIELDS) for row in value["evidence"] if isinstance(row, Mapping)]
    return {"status": "captured" if result else "not_collected", "values": result}


def _valuation_inputs(value, is_etf):
    if is_etf is True:
        return {"status": "not_applicable", "values": {}}
    if not isinstance(value, Mapping):
        return {"status": "not_collected", "values": {}}
    values = _pick(value, ("is_etf", "current_price", "source", "asof", "fetched_at"))
    if isinstance(value.get("data"), Mapping):
        values["data"] = _pick(value["data"], VALUATION_DATA_FIELDS)
    if isinstance(value.get("analyst_context"), Mapping):
        values["analyst_context"] = _pick(value["analyst_context"], ANALYST_FIELDS)
    status = "captured" if value.get("status") == "captured" and values else "not_collected"
    return {"status": status, "stage": "after_financial_merge_before_derive", "values": values}


def _new_etf_not_applicable(decision, is_etf):
    """A known false conjunct proves exclusion; missing/invalid values do not."""
    if is_etf is False:
        return True
    if not isinstance(decision, Mapping):
        return False
    if decision.get("short_history") is False:
        return True
    bucket = decision.get("bucket")
    if isinstance(bucket, str) and bucket.strip() and bucket != "core":
        return True
    rate = decision.get("core_dca_rate")
    if isinstance(rate, bool) or not isinstance(rate, (Real, str)):
        return False
    try:
        return math.isfinite(float(rate)) and float(rate) <= 0
    except (ValueError, TypeError, OverflowError):
        return False


def _replay(raw, final, workflow, governance):
    result = {"status": "not_collected", "scope": "alignment_and_independent_summary_only",
              "full_label_recomputed": False, "raw_math_replayed": False,
              "execution_allowed": None, "app_core_missing_additions_replayed": False}
    wf = workflow["values"]
    if (raw["status"] != "captured" or not raw["rows"] or not isinstance(wf.get("게이트상태"), str)
            or any(key in wf and wf[key] is None for key in ("게이트근거", "게이트근거ID"))):
        return result
    aligned = align_precision_final_check_rows(raw["rows"], wf)
    rows, shared = independent_check_summary(aligned, wf)
    # Compare shared-stage fields only: the app intentionally augments core IDs
    # after this function. Never label the entire final governance equal.
    observed = governance["values"]
    compared = {key: (observed[key] == shared[key] if key in observed else None)
                for key in ("status_counts", "evidence", "duplicate_count", "policy_version")}
    result.update(status="replayed", aligned_rows=aligned, rows=rows, shared_governance=shared,
                  rows_match=rows == final["rows"] if final["status"] == "captured" else None,
                  governance_subset_matches=compared,
                  captured_final_core_missing_ids=observed.get("core_missing_ids"))
    return result


def replay_precision_check_evidence(evidence):
    """Verify stored row stages after a ZIP/JSON roundtrip; never regenerate inputs.

    Export source_build is the caller's code-version check. This function checks
    schema/stage, sanitizes all retained sections, and reuses only alignment and
    shared governance. Missing comparison fields remain None, never passed.
    """
    missing_rows, missing_workflow, missing_governance = _rows(None), _capture(None, WORKFLOW_FIELDS), _governance(None)
    if (not isinstance(evidence, Mapping) or evidence.get("schema") != SCHEMA
            or evidence.get("stage") != "actual_precision_final_check_capture"):
        result = _replay(missing_rows, missing_rows, missing_workflow, missing_governance)
        result["reason"] = "schema_or_stage_mismatch"
        return result

    def retained(key, field):
        section = evidence.get(key)
        return section.get(field) if isinstance(section, Mapping) and section.get("status") == "captured" else None

    inputs = evidence.get("inputs")
    workflow = inputs.get("workflow") if isinstance(inputs, Mapping) else None
    workflow = workflow.get("values") if isinstance(workflow, Mapping) and workflow.get("status") == "captured" else None
    return _replay(_rows(retained("raw_rows", "rows")), _rows(retained("final_rows", "rows")),
                   _capture(workflow, WORKFLOW_FIELDS), _governance(retained("governance", "values")))


def build_precision_check_evidence(*, decision, workflow, is_etf, has_pos, fin_score,
                                   my_price, macro_risk, leveraged_product, leveraged_state,
                                   leveraged_timing_state, new_etf_verification, sideways_state,
                                   valuation_result, raw_rows, final_rows, governance,
                                   valuation_inputs=None):
    """Capture the exact sink locals, with no lookup or missing-input replacement.

    None/empty product state means not collected unless a known false branch
    condition proves it is not applicable. No truthy defaults for missing flags.
    Pass the actual valuation (headline, note, target_upside) tuple. valuation_inputs
    follows the getter's {status,is_etf,current_price,data,source,asof,fetched_at,
    analyst_context} contract. Its data is after financial merge, BEFORE derivation.
    Persist this private evidence separately; allowed prices/weights remain numeric.
    """
    raw, final, wf, gov = _rows(raw_rows), _rows(final_rows), _capture(workflow, WORKFLOW_FIELDS), _governance(governance)
    result_values = {}
    if isinstance(valuation_result, (list, tuple)) and len(valuation_result) == 3:
        result_values = dict(zip(("headline", "note", "target_upside"), map(_scalar, valuation_result)))
    vi = _valuation_inputs(valuation_inputs, is_etf)
    valuation_status = ("not_applicable" if is_etf is True else
                        "inputs_captured" if vi["status"] == "captured" else
                        "result_only" if result_values else "not_collected")
    return {
        "schema": SCHEMA, "stage": "actual_precision_final_check_capture",
        "scope": "captured_branch_results_and_row_alignment_evidence",
        "policy": {"read_only": True, "permission_changes": False, "execution_allowed": None,
                   "full_label_recomputed": False, "raw_math_replayed": False},
        "inputs": {"decision": _capture(decision, DECISION_FIELDS), "workflow": wf,
                   "is_etf": _scalar(is_etf), "has_pos": _scalar(has_pos),
                   "fin_score": _scalar(fin_score), "my_price": _scalar(my_price),
                   "macro_risk": _scalar(macro_risk), "leveraged_product": _scalar(leveraged_product)},
        "branches": {
            "leveraged_state": _capture(leveraged_state, LEVERAGED_FIELDS, not_applicable=leveraged_product is False),
            "leveraged_timing_state": _capture(leveraged_timing_state, TIMING_FIELDS, not_applicable=leveraged_product is False),
            "new_etf_verification": _capture(new_etf_verification, NEW_ETF_FIELDS, not_applicable=_new_etf_not_applicable(decision, is_etf)),
            "sideways_state": _capture(sideways_state, SIDEWAYS_FIELDS, evaluated_empty=True),
        },
        "valuation": {"status": valuation_status, "result": result_values, "inputs": vi,
                      "raw_math_replayed": False},
        "raw_rows": raw, "final_rows": final, "governance": gov,
        "broker_order_funds": {"status": "not_collected", "available": False, "value": None,
                               "reason": "broker_order_funds_not_supplied; cash is not substituted"},
        "replay": _replay(raw, final, wf, gov),
    }


from stock_lab_core.report_build import register_loaded_source
register_loaded_source(__name__, __file__)
