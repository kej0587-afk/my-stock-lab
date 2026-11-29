"""Synthetic capture evidence only; never fetch live data or authorize a trade."""
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import socket

import numpy as np
import pytest

from stock_lab_core.decision_governance import independent_check_summary
from stock_lab_core.decision_workflow import align_precision_final_check_rows
from stock_lab_core.precision_check_evidence import build_precision_check_evidence, replay_precision_check_evidence


def inputs():
    workflow = {"게이트상태": "방어우선", "게이트근거": "상위 시간대 경고",
                "게이트근거ID": "mtf", "RR값": 1.7}
    raw = [{"점검항목": "시스템 타점", "상태": "차단", "해석": "상위 시간대 경고"},
           {"점검항목": "상위 시간대", "상태": "차단", "해석": "주봉 경고"},
           {"점검항목": "보유상태", "상태": "통과", "해석": "신규 진입. 정찰 후보"}]
    final, governance = independent_check_summary(align_precision_final_check_rows(raw, workflow), workflow)
    return dict(decision={"decision_code": "TEST", "cur_p": 100, "rr_ratio": 2., "rsi": 55},
                workflow=workflow, is_etf=False, has_pos=False, fin_score=4, my_price=0,
                macro_risk=1.0, leveraged_product=False, leveraged_state={}, leveraged_timing_state={},
                new_etf_verification=None, sideways_state={"status": "주의", "label": "관찰", "note": "확인"},
                valuation_result=("조건부 적정", "기존 계산 결과", 12.0),
                raw_rows=raw, final_rows=final, governance=governance)


def test_known_rows_alignment_and_independent_counts_match_without_authority():
    original = inputs()
    result = build_precision_check_evidence(**original)
    replay = result["replay"]
    assert replay["status"] == "replayed" and replay["rows_match"] is True
    assert all(replay["governance_subset_matches"].values())
    assert replay["shared_governance"]["duplicate_count"] == 1
    assert result["raw_rows"]["rows"][2]["해석"].startswith("신규 진입.")
    assert result["final_rows"]["rows"][2]["해석"].startswith("신규 진입 후보입니다.")
    assert result["inputs"]["workflow"]["values"]["RR값"] == 1.7
    assert result["inputs"]["decision"]["values"]["rr_ratio"] == 2.
    assert result["policy"]["permission_changes"] is False
    assert result["policy"]["execution_allowed"] is None
    assert replay["full_label_recomputed"] is False
    assert replay["raw_math_replayed"] is False


def test_app_core_missing_additions_are_preserved_but_not_claimed_replayed():
    values = inputs()
    values["governance"]["core_missing_ids"] = ["macro", "overheat", "rr"]
    values["governance"].update(final_label="매수 금지", execution_allowed=False, action="private free action")
    result = build_precision_check_evidence(**values)
    replay = result["replay"]
    assert all(replay["governance_subset_matches"].values())
    assert replay["shared_governance"]["core_missing_ids"] == []
    assert replay["captured_final_core_missing_ids"] == ["macro", "overheat", "rr"]
    assert replay["app_core_missing_additions_replayed"] is False
    assert "governance_matches" not in replay
    assert "final_label" not in result["governance"]["values"]


@pytest.mark.parametrize("part", ["rows", "counts", "ids"])
def test_saved_row_count_or_id_tampering_is_reported(part):
    values = inputs()
    if part == "rows":
        values["final_rows"][0]["상태"] = "통과"
    elif part == "counts":
        values["governance"]["status_counts"]["차단"] = 0
    else:
        values["governance"]["evidence"][0]["근거ID"] = "wrong"
    replay = build_precision_check_evidence(**values)["replay"]
    if part == "rows":
        assert replay["rows_match"] is False
    else:
        assert replay["governance_subset_matches"]["status_counts" if part == "counts" else "evidence"] is False


def test_privacy_allowlist_excludes_account_name_full_decision_and_free_metadata():
    values = inputs()
    secret = "PRIVATE_SENTINEL"
    extra = {"name": secret, "account": secret, "owner_email": secret, "metadata": {"secret": secret}, "c": secret}
    for key in ("decision", "workflow", "leveraged_state", "leveraged_timing_state", "new_etf_verification", "sideways_state", "governance"):
        values[key] = {**(values[key] or {}), **extra}
    for group in (values["raw_rows"], values["final_rows"], values["governance"]["evidence"]):
        for row in group:
            row.update(extra)
    values["valuation_inputs"] = {"status": "captured", "is_etf": False, "current_price": 100,
                                   "data": {"forwardPE": 20, **extra}, "analyst_context": extra, **extra}
    encoded = json.dumps(build_precision_check_evidence(**values), ensure_ascii=False, allow_nan=False)
    assert secret not in encoded
    assert "owner_email" not in encoded


@pytest.mark.parametrize("private", ["person@example.test", "Bearer secret-token", "api_key=secret", "https://example.test/?token=x"])
def test_sensitive_strings_inside_allowed_fields_are_not_exported(private):
    values = inputs()
    values["workflow"]["게이트근거"] = private
    values["raw_rows"][0]["해석"] = private
    values["valuation_result"] = ("중립", private, None)
    result = build_precision_check_evidence(**values)
    assert private not in json.dumps(result, ensure_ascii=False)
    assert result["replay"]["status"] == "not_collected"


def test_missing_arguments_do_not_become_defaults_or_a_successful_empty_replay():
    result = build_precision_check_evidence(**{key: None for key in inputs()})
    assert result["inputs"]["is_etf"] is None
    assert result["inputs"]["workflow"]["status"] == "not_collected"
    assert all(value["status"] == "not_collected" for value in result["branches"].values())
    assert result["valuation"]["status"] == "not_collected"
    assert result["replay"]["status"] == "not_collected"
    assert result["broker_order_funds"]["available"] is False
    assert result["broker_order_funds"]["value"] is None


def test_empty_evaluated_product_branch_differs_from_not_collected():
    values = inputs()
    values.update(is_etf=True, leveraged_product=True, leveraged_state={}, new_etf_verification=None,
                  sideways_state=None, valuation_result=("ETF 별도판단", "상품 별도", float("nan")),
                  valuation_inputs={"status": "not_applicable", "is_etf": True})
    result = build_precision_check_evidence(**values)
    assert result["branches"]["leveraged_state"]["status"] == "not_collected"
    assert result["branches"]["new_etf_verification"]["status"] == "not_collected"
    assert result["branches"]["sideways_state"]["status"] == "not_collected"
    assert result["valuation"]["status"] == "not_applicable"
    assert result["valuation"]["result"]["headline"] == "ETF 별도판단"
    assert result["valuation"]["result"]["target_upside"] is None


def test_actual_product_state_fields_retained_without_recomputing_branches():
    values = inputs()
    values.update(is_etf=True, leveraged_product=True,
                  leveraged_state={"profile_key": "SOXL", "dca_stage": "미보유 관찰", "dca_multiple": "×0", "recovery_passed": 3},
                  leveraged_timing_state={"status": "조건부", "entry1_verdict": "조건부", "technical_entry_ready": False},
                  new_etf_verification={"verdict_code": "wait", "verdict": "검증 대기", "detail": "원자료 미확보"})
    result = build_precision_check_evidence(**values)
    for field in ("leveraged_state", "leveraged_timing_state", "new_etf_verification"):
        assert result["branches"][field]["status"] == "captured"
        assert result["branches"][field]["values"] == values[field]


def test_valuation_result_only_vs_actual_getter_inputs_before_derive():
    values = inputs()
    assert build_precision_check_evidence(**values)["valuation"]["status"] == "result_only"
    values["valuation_inputs"] = {"status": "captured", "is_etf": False, "current_price": 100.,
                                   "data": {"targetMeanPrice": 112., "annualRevenue": 1234., "forwardPE": None},
                                   "source": None, "asof": None, "fetched_at": "2026-11-29T09:00:00+09:00",
                                   "analyst_context": {"애널목표상태": "available", "애널목표종류": "targetMeanPrice", "애널가격기준": 100.}}
    result = build_precision_check_evidence(**values)["valuation"]
    assert result["status"] == "inputs_captured"
    assert result["inputs"]["values"]["data"] == values["valuation_inputs"]["data"]
    assert result["inputs"]["values"]["source"] is None
    assert result["inputs"]["values"]["asof"] is None
    assert result["inputs"]["stage"] == "after_financial_merge_before_derive"
    assert result["raw_math_replayed"] is False


def test_input_immutability_and_strict_json_compatible_scalars():
    values = inputs()
    values["decision"]["rsi"] = np.float64(float("nan"))
    values["fin_score"] = np.int64(4)
    values["macro_risk"] = float("inf")
    values["valuation_inputs"] = {"status": "captured", "source": None, "asof": datetime(2026, 11, 29, tzinfo=timezone.utc)}
    original = deepcopy(values)
    result = build_precision_check_evidence(**values)
    assert json.loads(json.dumps(result, allow_nan=False))["inputs"]["macro_risk"] is None
    assert result["inputs"]["fin_score"] == 4
    assert result["inputs"]["decision"]["values"]["rsi"] is None
    assert np.isnan(values["decision"].pop("rsi"))
    original["decision"].pop("rsi")
    assert values == original


def test_no_io_or_fetch_even_when_evidence_missing(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("I/O attempted")
    monkeypatch.setattr("builtins.open", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    result = build_precision_check_evidence(**inputs())
    assert result["replay"]["rows_match"] is True
    assert build_precision_check_evidence(**{key: None for key in inputs()})["valuation"]["status"] == "not_collected"


def test_empty_or_malformed_rows_never_claim_replayed():
    for rows in ([], [None], [{"점검항목": "보유상태"}], "not rows"):
        values = inputs()
        values["raw_rows"] = rows
        assert build_precision_check_evidence(**values)["replay"]["status"] == "not_collected"


@pytest.mark.parametrize("decision,expected", [
    ({"short_history": False}, "not_applicable"),
    ({"bucket": "satellite"}, "not_applicable"),
    ({"core_dca_rate": 0}, "not_applicable"),
    ({"core_dca_rate": "0"}, "not_applicable"),
    ({"core_dca_rate": -1}, "not_applicable"),
    ({}, "not_collected"),
    ({"short_history": None, "bucket": None, "core_dca_rate": None}, "not_collected"),
    ({"short_history": "False", "bucket": "", "core_dca_rate": ""}, "not_collected"),
    ({"short_history": True, "bucket": "core", "core_dca_rate": 1}, "not_collected"),
    ({"core_dca_rate": float("nan")}, "not_collected"),
    ({"core_dca_rate": False}, "not_collected"),
])
def test_etf_verification_known_false_vs_unknown_or_missing_result(decision, expected):
    values = inputs()
    values.update(is_etf=True, decision=decision, new_etf_verification={})
    assert build_precision_check_evidence(**values)["branches"]["new_etf_verification"]["status"] == expected


@pytest.mark.parametrize("product,expected", [(True, "not_collected"), (None, "not_collected"), (False, "not_applicable")])
def test_empty_leverage_state_is_not_evidence_of_product_exclusion(product, expected):
    values = inputs()
    values.update(leveraged_product=product, leveraged_state={}, leveraged_timing_state={})
    branches = build_precision_check_evidence(**values)["branches"]
    assert branches["leveraged_state"]["status"] == expected
    assert branches["leveraged_timing_state"]["status"] == expected
    values["leveraged_state"] = {"dca_stage": "미보유 관찰"}
    if product is True:
        assert build_precision_check_evidence(**values)["branches"]["leveraged_timing_state"]["status"] == "not_collected"


def test_public_replay_json_roundtrip_and_tampered_rows_without_io(monkeypatch):
    evidence = json.loads(json.dumps(build_precision_check_evidence(**inputs()), allow_nan=False))
    original = deepcopy(evidence)
    def forbidden(*args, **kwargs):
        raise AssertionError("I/O attempted")
    monkeypatch.setattr("builtins.open", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    replay = replay_precision_check_evidence(evidence)
    assert replay == evidence["replay"]
    assert replay["rows_match"] is True
    assert replay["execution_allowed"] is None
    assert evidence == original
    evidence["final_rows"]["rows"][0]["상태"] = "통과"
    assert replay_precision_check_evidence(evidence)["rows_match"] is False


@pytest.mark.parametrize("change", [{"schema": "unknown"}, {"stage": "unknown"}, {"schema": None}])
def test_public_replay_rejects_unknown_schema_or_stage(change):
    evidence = build_precision_check_evidence(**inputs())
    evidence.update(change)
    replay = replay_precision_check_evidence(evidence)
    assert replay["status"] == "not_collected"
    assert replay["execution_allowed"] is None
    assert "rows_match" not in replay


def test_public_replay_sanitizes_zip_fields_and_does_not_trust_stored_replay():
    evidence = build_precision_check_evidence(**inputs())
    evidence["replay"] = {"execution_allowed": True, "private": "SECRET"}
    evidence["raw_rows"]["rows"][0]["account"] = "SECRET"
    evidence["inputs"]["workflow"]["values"]["owner"] = "SECRET"
    evidence["governance"]["values"]["metadata"] = "SECRET"
    replay = replay_precision_check_evidence(evidence)
    assert replay["rows_match"] is True
    assert "SECRET" not in json.dumps(replay)
    evidence.pop("final_rows")
    evidence.pop("governance")
    replay = replay_precision_check_evidence(evidence)
    assert replay["rows_match"] is None
    assert all(v is None for v in replay["governance_subset_matches"].values())
    evidence["raw_rows"]["status"] = "incomplete"
    assert replay_precision_check_evidence(evidence)["status"] == "not_collected"


def test_module_registered_for_mixed_source_diagnostics():
    from stock_lab_core import report_build
    assert report_build._LOADED["stock_lab_core.precision_check_evidence"]["sha256"]
