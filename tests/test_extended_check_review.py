"""Real rule boundaries and missing evidence; never provider/profile replay."""
import ast
from copy import deepcopy
from functools import lru_cache
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import numpy as np
import pytest

from stock_lab_core import extended_check_review as review
from stock_lab_core.decision_engine import build_sideways_quality_state
from stock_lab_core.execution_gate import (
    GATE_DATA_CHECK, GATE_DEFENSE, GATE_EXECUTABLE, GATE_WAIT, GATE_WATCH_ONLY,
)
from stock_lab_core.formatters import clean_float, finite_num
from stock_lab_core.today_restore_inputs import encode_snapshot_value, decode_snapshot_value


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("audit must not fetch"))


def decision(**changes):
    return dict({
        "cur_p": 100., "ma5": 99., "ma20": 99., "ma50": 95., "ma120": 90.,
        "rsi": 55., "mfi": 55., "pct_b": .5, "rr_ratio": 2., "dd": -.05,
        "day_ret": .01, "regular_day_ret": .01, "live_ref_ret": .01,
        "leveraged_drop_ret": .01, "vol_ratio": 1., "core_dca_rate": 0.,
        "trend": "🚀정배열(상승)", "rs_label": "🚀강함", "macd": "상승",
        "rt_macd": "", "pd_zone": "Discount", "mtf_bias_label": "상위 시간대 우호",
        "bucket": "swing", "structure_risk": False, "live_price_used": False,
        "is_leveraged_or_inverse": False, "sideways_is_leveraged_product": False,
        "short_history": False, "history_days": 250, "dec": "신규 진입",
        "decision_code": "NEW_ENTRY_LEADER",
    }, **changes)


def workflow(**changes):
    return dict({"게이트상태": GATE_EXECUTABLE, "게이트근거": "고정 근거",
                 "게이트근거ID": "", "RR값": 2.}, **changes)


def packet(c=None, wf=None, *, is_etf=False, has_pos=False):
    return review.capture_extended_check_inputs(
        decision() if c is None else c, workflow() if wf is None else wf,
        is_etf=is_etf, has_pos=has_pos,
    )


@lru_cache(maxsize=1)
def original_function():
    tree = ast.parse((Path(__file__).parents[1] / "app.py").read_text(encoding="utf-8-sig"))
    return next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "build_pre_buy_final_checks")


def original_workflow_row(c, wf):
    fn = original_function()
    literals = [n for n in fn.body if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id in {"hard_words", "positive_words"} for t in n.targets)]
    branch = next(n for n in fn.body if isinstance(n, ast.If)
                  and ast.unparse(n.test) == "execution_state == GATE_DATA_CHECK")
    rows = []
    ns = {"dec": c["dec"], "workflow": wf, "execution_state": wf["게이트상태"],
          "GATE_DATA_CHECK": GATE_DATA_CHECK, "GATE_DEFENSE": GATE_DEFENSE,
          "GATE_EXECUTABLE": GATE_EXECUTABLE,
          "add_check": lambda category, status, detail: rows.append(dict(점검항목=category, 상태=status, 해석=detail))}
    exec(compile(ast.Module(body=[*literals, branch], type_ignores=[]), "<original-workflow>", "exec"), ns)
    return rows[0]


def original_sideways_row(c, wf, leveraged, has_pos):
    fn = original_function()
    start = next(i for i, n in enumerate(fn.body) if isinstance(n, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "sideways_state" for t in n.targets))
    rows = []
    ns = {"c": c, "is_leveraged_product": leveraged, "has_pos": has_pos,
          "rr_ratio": clean_float(wf.get("RR값", c.get("rr_ratio")), np.nan),
          "build_sideways_quality_state": build_sideways_quality_state, "finite_num": finite_num,
          "add_check": lambda category, status, detail: rows.append(dict(점검항목=category, 상태=status, 해석=detail))}
    exec(compile(ast.Module(body=fn.body[start:start + 2], type_ignores=[]), "<original-sideways>", "exec"), ns)
    return rows[0]


@pytest.mark.parametrize("gate", [GATE_EXECUTABLE, GATE_DEFENSE, GATE_DATA_CHECK, GATE_WAIT, GATE_WATCH_ONLY])
@pytest.mark.parametrize("dec", ["신규 진입", "하드차단 진입보류", "본장 반등", "프리장 반등", "관망", ""])
def test_workflow_row_matches_existing_branch_but_never_final_permission(gate, dec):
    c, wf = decision(dec=dec), workflow(게이트상태=gate)
    result = review.replay_extended_check(packet(c, wf))
    assert result["workflow_check"]["row"] == original_workflow_row(c, wf)
    assert result["workflow_stage"] == "today_pre_enrichment"
    assert result["execution_allowed"] is None
    assert {"final_ui_workflow", "full_precision", "governance", "order_funds", "valuation"} <= set(result["missing_scope"])


@pytest.mark.parametrize("changes,leveraged,held,rr", [
    ({}, False, False, 2.),
    ({"rr_ratio": .99}, False, False, .99),
    ({"rr_ratio": .99}, False, False, 2.),  # workflow RR wins only the row qualifier
    ({"rr_ratio": 1.}, False, False, 1.),
    ({"rr_ratio": 1.499}, False, False, 1.499),
    ({"rr_ratio": 1.5}, False, True, 1.5),
    ({"mfi": 74.999}, True, False, 2.),
    ({"mfi": 75.}, True, False, 2.),
    ({"pct_b": .82}, True, True, 2.),
    ({"rsi": 75.}, False, False, 2.),
    ({"structure_risk": True, "cur_p": 80.}, False, False, 2.),
    ({"bucket": "core", "core_dca_rate": .5, "rr_ratio": .5}, False, False, .5),
    ({"live_price_used": True, "live_ref_ret": -.031, "ma5": 101.}, False, False, 2.),
])
def test_shared_sideways_and_original_final_row_qualifier(changes, leveraged, held, rr, monkeypatch):
    c = decision(**changes)
    c.update(sideways_is_leveraged_product=leveraged, is_leveraged_or_inverse=leveraged)
    wf = workflow(RR값=rr)
    expected = original_sideways_row(c, wf, leveraged, held)
    calls = []
    def shared(*args, **kwargs):
        calls.append((args, kwargs))
        return build_sideways_quality_state(*args, **kwargs)
    monkeypatch.setattr(review, "build_sideways_quality_state", shared)
    source = packet(c, wf, has_pos=held)
    before = deepcopy(source)
    result = review.replay_extended_check(source)
    assert len(calls) == 1
    assert result["sideways_check"]["row"] == expected
    assert result["sideways_check"]["state"] == build_sideways_quality_state(c, is_leveraged_product=leveraged, has_pos=held)
    assert source == before
    assert result["execution_allowed"] is None


def test_capture_allowlist_and_type_codec_roundtrip():
    c = decision(structure_risk=np.bool_(False), cur_p=np.float64(100))
    c.update(name="PRIVATE", ticker="PRIVATE", account="PRIVATE", fin_meta={"secret": "PRIVATE"},
             branch_trace={"secret": "PRIVATE"}, extra=object())
    wf = workflow(owner_email="PRIVATE", free_notes="PRIVATE", metadata={"secret": "PRIVATE"})
    before_c, before_wf = dict(c), deepcopy(wf)
    source = packet(c, wf, is_etf=np.bool_(False), has_pos=np.bool_(False))
    assert "PRIVATE" not in repr(source)
    assert c == before_c and wf == before_wf
    restored = decode_snapshot_value(encode_snapshot_value(source))
    assert review.replay_extended_check(restored) == review.replay_extended_check(source)
    c["cur_p"] = 10
    assert source["decision"]["cur_p"] == 100


@pytest.mark.parametrize("field", ["structure_risk", "live_price_used", "sideways_is_leveraged_product"])
@pytest.mark.parametrize("value", [None, "False", 0, 1, np.nan])
def test_missing_or_coerced_flags_cannot_become_false(field, value, monkeypatch):
    c = decision(**{field: value})
    monkeypatch.setattr(review, "build_sideways_quality_state", lambda *a, **k: pytest.fail("unverified inputs"))
    result = review.replay_extended_check(packet(c))
    assert result["sideways_check"]["status"] == "미확인"
    assert result["sideways_check"]["row"] is None


@pytest.mark.parametrize("field", ["ma20", "vol_ratio", "regular_day_ret", "bucket", "structure_risk", "sideways_is_leveraged_product"])
def test_absent_fields_are_not_reconstructed_from_labels(field):
    c = decision()
    c.pop(field)
    source = packet(c)
    assert field not in source["decision"]
    assert review.replay_extended_check(source)["sideways_check"]["status"] == "미확인"


@pytest.mark.parametrize("value", [None, float("inf"), np.nan, True, "100", 10**1000])
def test_unknown_numeric_data_never_produces_sideways_pass(value):
    assert review.replay_extended_check(packet(decision(ma20=value)))["sideways_check"]["row"] is None


def test_live_only_inputs_required_only_when_actually_used():
    c = decision()
    c.pop("live_ref_ret")
    c.pop("leveraged_drop_ret")
    assert review.replay_extended_check(packet(c))["sideways_check"]["status"] == "규칙 재현"
    c["live_price_used"] = True
    assert review.replay_extended_check(packet(c))["sideways_check"]["status"] == "미확인"


def test_workflow_present_but_missing_rr_does_not_fallback():
    assert review.replay_extended_check(packet(wf=workflow(RR값=None)))["sideways_check"]["status"] == "미확인"
    wf = workflow()
    wf.pop("RR값")
    assert review.replay_extended_check(packet(wf=wf))["sideways_check"]["status"] == "규칙 재현"


@pytest.mark.parametrize("etf,short,core,rate,expected", [
    (False, None, None, None, "not_applicable"),
    (True, False, None, None, "not_applicable"),
    (True, True, "swing", None, "not_applicable"),
    (True, True, "core", 0., "not_applicable"),
    (True, True, "core", .2, "applicable"),
    (True, True, "core", None, "not_collected"),
    (True, None, "core", .2, "not_collected"),
    (None, True, "core", .2, "not_collected"),
    (1, True, "core", .2, "not_collected"),
])
def test_product_applicability_is_three_valued(etf, short, core, rate, expected):
    result = review.replay_extended_check(packet(
        decision(short_history=short, bucket=core, core_dca_rate=rate), is_etf=etf))
    product = result["product_applicability"]["new_core_etf_verification"]
    assert product["applicability"] == expected
    assert product["row"] is None  # no verification was actually collected in Today
    assert product["status"] == {"not_applicable": "해당없음", "applicable": "미수집", "not_collected": "미확인"}[expected]


def test_history_row_matches_original_and_does_not_certify_new_etf():
    c = decision(short_history=True, history_days=59, bucket="core", core_dca_rate=.5)
    result = review.replay_extended_check(packet(c, is_etf=True))
    branch = next(n for n in original_function().body if isinstance(n, ast.If)
                  and ast.unparse(n.test) == "is_etf and bool(c.get('short_history'))")
    rows = []
    ns = {"is_etf": True, "c": c, "clean_float": clean_float,
          "add_check": lambda category, status, detail: rows.append(dict(점검항목=category, 상태=status, 해석=detail))}
    exec(compile(ast.Module(body=[branch], type_ignores=[]), "<original-history>", "exec"), ns)
    assert result["product_applicability"]["etf_history"]["row"] == rows[0]
    assert "new_core_etf_verification" in result["missing_scope"]
    assert result["execution_allowed"] is None


def test_leverage_profile_never_inferred_or_regenerated():
    c = decision(is_leveraged_or_inverse=True, sideways_is_leveraged_product=True)
    result = review.replay_extended_check(packet(c))
    assert result["product_applicability"]["leverage_precision"]["status"] == "미수집"
    assert "leverage_precision" in result["missing_scope"]
    c.pop("sideways_is_leveraged_product")
    assert review.replay_extended_check(packet(c))["product_applicability"]["leverage_precision"]["applicability"] == "not_collected"
    c["sideways_is_leveraged_product"] = False
    assert review.replay_extended_check(packet(c))["sideways_check"]["row"] is None


@pytest.mark.parametrize("field,value", [("schema", "old"), ("workflow_stage", "precision"), ("workflow_stage", None)])
def test_other_stages_and_schema_cannot_be_passed_as_today(field, value):
    source = packet()
    source[field] = value
    result = review.replay_extended_check(source)
    assert result["rows"] == [] and result["execution_allowed"] is None


def test_empty_and_nested_invalid_inputs_fail_closed():
    assert review.replay_extended_check(None)["execution_allowed"] is None
    source = review.capture_extended_check_inputs({"cur_p": {"secret": "hidden"}}, None, is_etf=None, has_pos=None)
    assert "cur_p" not in source["decision"]
    result = review.replay_extended_check(source)
    assert result["rows"] == []
    assert result["product_applicability"]["etf_history"]["applicability"] == "not_collected"


def test_partial_replay_never_counts_uncollected_full_checks_as_passes():
    result = review.replay_extended_check(packet())
    assert all(row["상태"] == "통과" for row in result["rows"])
    assert result["status"] == "부분 규칙 재현"
    assert result["execution_allowed"] is None
    assert "governance" in result["missing_scope"] and "order_funds" in result["missing_scope"]


def extended_frames():
    from tests.test_final_check_review import frames
    raw, shown, env = frames()
    env["extended_check_inputs"] = packet()
    return raw, shown, env


def test_integrated_export_filters_unknown_private_fields_and_replays_actual_capture():
    from stock_lab_core.final_check_review import build_final_check_review, replay_final_check_review
    raw, shown, env = extended_frames()
    clean = deepcopy(env["extended_check_inputs"])
    env["extended_check_inputs"].update(account="PRIVATE_ACCOUNT", name="PRIVATE_NAME")
    env["extended_check_inputs"]["decision"].update(ticker="PRIVATE_TICKER", metadata={"secret": "PRIVATE_SECRET"})
    env["extended_check_inputs"]["workflow"].update(owner_email="PRIVATE_EMAIL", notes="PRIVATE_NOTES")
    before = encode_snapshot_value(raw)
    text = build_final_check_review(raw, shown).iloc[0]["재검증입력"]
    assert text and "PRIVATE_" not in text
    decoded = decode_snapshot_value(json.loads(text)["payload"])
    assert decoded["inputs"]["envelope"]["extended_check_inputs"] == clean
    result = replay_final_check_review(text)
    assert result["status"] == "부분체크 일치"
    assert result["extended_check"] == review.replay_extended_check(clean)
    assert result["execution_allowed"] is None
    assert result["extended_check"]["execution_allowed"] is None
    assert encode_snapshot_value(raw) == before
    # Allowed text is still subject to the parent's scalar privacy sanitizer.
    env["extended_check_inputs"]["workflow"]["게이트근거"] = "private@example.com"
    withheld = build_final_check_review(raw, shown).iloc[0]
    assert withheld["재검증입력"] == ""
    assert "private@example.com" not in withheld.to_json()


def test_integrated_stale_outer_input_holds_even_valid_extended_checks():
    from stock_lab_core.final_check_review import build_final_check_review, replay_final_check_review
    raw, shown, env = extended_frames()
    assert review.replay_extended_check(env["extended_check_inputs"])["rows"]
    raw["가격신선도"] = "stale"
    text = build_final_check_review(raw, shown).iloc[0]["재검증입력"]
    decoded = decode_snapshot_value(json.loads(text)["payload"])
    assert decoded["extended_expected"] is None
    result = replay_final_check_review(text)
    assert result["status"] == "미확인"
    assert "정합성" in result["reason"]
    assert result["checks"] == [] and result["extended_check"]["rows"] == []
    assert result["execution_allowed"] is None


def test_integrated_durable_pack_decode_keeps_extended_packet_and_result(tmp_path):
    from stock_lab_core.final_check_review import build_final_check_review, replay_final_check_review
    from stock_lab_core.today_snapshot import save_today_queue_summary_snapshot, decode_snapshot_payload
    from stock_lab_core.today_snapshot_store import pack_payload, unpack_payload
    raw, shown, env = extended_frames()
    env["extended_check_inputs"] = packet(decision(structure_risk=np.bool_(False), cur_p=np.float64(100)))
    before = build_final_check_review(raw, shown).iloc[0]["재검증입력"]
    payload = save_today_queue_summary_snapshot(
        raw, "synthetic-signature", "2026-11-29 13:55",
        path=tmp_path / "extended-snapshot.json", owner_scope="synthetic",
    )
    restored, signature, at = decode_snapshot_payload(unpack_payload(pack_payload(payload)), owner_scope="synthetic")
    assert signature == "synthetic-signature" and at == "2026-11-29 13:55"
    after = build_final_check_review(restored, shown).iloc[0]["재검증입력"]
    assert before and after == before
    result = replay_final_check_review(after)
    assert result["status"] == "부분체크 일치"
    assert result["extended_check"] == review.replay_extended_check(env["extended_check_inputs"])
    assert result["execution_allowed"] is None


def test_integrated_replay_order_identical_across_hashseed_processes():
    from stock_lab_core.final_check_review import build_final_check_review, replay_final_check_review
    raw, shown, _ = extended_frames()
    text = build_final_check_review(raw, shown).iloc[0]["재검증입력"]
    assert text
    script = (
        "import json,socket,sys\n"
        "def denied(*a, **k): raise AssertionError('network forbidden')\n"
        "socket.socket.connect = denied\n"
        "from stock_lab_core.final_check_review import replay_final_check_review\n"
        "print(json.dumps(replay_final_check_review(sys.stdin.read()),ensure_ascii=False))\n"
    )
    outputs = []
    for seed in ("1", "2"):
        run = subprocess.run(
            [sys.executable, "-X", "utf8", "-c", script], input=text,
            cwd=Path(__file__).parents[1], encoding="utf-8", capture_output=True,
            env={**os.environ, "PYTHONHASHSEED": seed}, timeout=30, check=True,
        )
        result = json.loads(run.stdout)
        assert result["status"] == "부분체크 일치"
        assert result["extended_check"]["status"] == "부분 규칙 재현"
        assert result["extended_check"]["execution_allowed"] is None
        outputs.append(run.stdout.strip())
    # Do not sort keys/rows: insertion order is part of snapshot-codec equality.
    assert outputs[0] == outputs[1] == json.dumps(replay_final_check_review(text), ensure_ascii=False)
