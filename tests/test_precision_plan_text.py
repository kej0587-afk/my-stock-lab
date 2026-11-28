"""Preserve the complete pre-extraction plan and UI, not a regenerated golden."""
import ast
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
import subprocess

import pandas as pd
import pytest

from tests.test_precision_plan_panel import display_app, held_decision

ROOT = Path(__file__).resolve().parents[1]
BASE = "cf8cf330"
NAME = "render_entry_execution_plan"


@lru_cache(maxsize=1)
def original():
    source = subprocess.check_output(["git", "show", f"{BASE}:app.py"],
                                     cwd=ROOT, encoding="utf-8-sig")
    return next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == NAME)


def test_expanded_ast_matches_original_entire_function():
    app = ast.parse((ROOT / "app.py").read_text(encoding="utf-8-sig"))
    current = next(n for n in app.body if isinstance(n, ast.FunctionDef) and n.name == NAME)
    module = ast.parse((ROOT / "stock_lab_core/precision_plan_text.py").read_text(encoding="utf-8"))
    helpers = {n.name: n for n in module.body if isinstance(n, ast.FunctionDef)}
    expanded = []
    calls = []
    entry_helper = next(n for n in ast.parse((ROOT / "stock_lab_core/precision_plan_rows.py").read_text(
        encoding="utf-8")).body if isinstance(n, ast.FunctionDef) and n.name == "build_precision_entry_rows")
    for node in current.body:
        if (isinstance(node, ast.ImportFrom) and node.module == "stock_lab_core.precision_plan_rows"
                and [n.name for n in node.names] == ["build_precision_entry_rows"]):
            continue
        if (isinstance(node, ast.AugAssign) and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name) and node.value.func.id == entry_helper.name):
            assert not node.value.args
            assert [(kw.arg, ast.dump(kw.value)) for kw in node.value.keywords] == [
                (arg.arg, ast.dump(ast.Name(id=arg.arg, ctx=ast.Load()))) for arg in entry_helper.args.kwonlyargs]
            assert len(entry_helper.body) == 2  # docstring, exact retained rows
            node.value = deepcopy(entry_helper.body[-1].value)
            expanded.append(node)
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "stock_lab_core.precision_plan_text":
            assert [(n.name, n.asname) for n in node.names] in [
                [("build_plan_formatters", None), ("build_plan_amount_note", None)],
                [("build_plan_status", None)],
            ]
            continue
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            call = node.value
            if isinstance(call.func, ast.Name) and call.func.id in helpers:
                name = call.func.id
                fn = helpers[name]
                assert not call.args
                assert [(kw.arg, ast.dump(kw.value)) for kw in call.keywords] == [
                    (arg.arg, ast.dump(ast.Name(id=arg.arg, ctx=ast.Load()))) for arg in fn.args.kwonlyargs]
                expected_target = {
                    "build_plan_formatters": "(order_text, rr_text, tranche_label)",
                    "build_plan_amount_note": "amount_note",
                    "build_plan_status": "(status, status_color, status_note)",
                }[name]
                expected = ast.parse(expected_target + " = None").body[0].targets[0]
                assert ast.dump(node.targets[0]) == ast.dump(expected)
                assert ast.dump(fn.body[-1].value) == ast.dump(ast.parse(expected_target, mode="eval").body)
                expanded.extend(deepcopy(fn.body[1:-1]))  # omit helper docstring and return only
                calls.append(name)
                continue
        expanded.append(node)
    assert calls == ["build_plan_status", "build_plan_formatters", "build_plan_amount_note"]
    current.body = expanded
    assert ast.dump(current) == ast.dump(original())


CASES = [
    {}, {"buy_amt": 0, "target_w": 0, "current_w": 0},
    {"rr_target": 105}, {"rr_target": 112}, {"rr_target": 0},
    {"rr_target_is_projection": True},
    {"decision_code": "HARD_BLOCK_OVERWEIGHT"},
    {"decision_code": "LEVERAGED_RECOVERY_DCA_BLOCK"},
    {"decision_code": "MTF_OVERHEAT_SCOUT_ONLY"},
    {"bucket": "core", "core_dca_rate": 1, "core_dca_amt": 30000},
    {"bucket": "core", "core_dca_rate": 2, "core_dca_amt": 30000,
     "short_history": True, "history_days": 60},
    {"leveraged_l3": {"record": {"tranches": [{"actual_krw": 12000}, {"actual_krw": 8000}]}}},
]


@pytest.mark.parametrize("ticker", ["MSFT", "379800.KS", "SOXL"])
@pytest.mark.parametrize("has_pos", [False, True])
@pytest.mark.parametrize("gate", ["실행가능", "방어우선"])
@pytest.mark.parametrize("overrides", CASES)
@pytest.mark.parametrize("usdkrw", [0, 1400])
def test_fixed_input_plan_and_all_ui_equal(display_app, ticker, has_pos, gate, overrides, usdkrw):
    app, ui = display_app
    env = dict(vars(app))
    exec(compile(ast.Module(body=[deepcopy(original())], type_ignores=[]), "<original-plan>", "exec"), env)
    decision = held_decision(buy_amt=140000, target_w=5, current_w=1,
                             effective_total_asset=2000000, decision_code="NEW_ENTRY_LEADER",
                             execution_workflow={"게이트상태": gate, "게이트근거": "고정 입력"},
                             chart_final_check={"execution_allowed": True, "block_count": 0, "core_missing_ids": []})
    decision.update(overrides)
    before = deepcopy(decision)
    expected = env[NAME]("Test", ticker, decision, has_pos=has_pos, usdkrw=usdkrw)
    html, messages, frames = list(ui.markdowns), list(ui.messages), list(ui.frames)
    ui.markdowns.clear()
    ui.messages.clear()
    ui.frames.clear()
    actual = app.render_entry_execution_plan("Test", ticker, decision, has_pos=has_pos, usdkrw=usdkrw)
    assert actual == expected
    assert ui.markdowns == html
    assert ui.messages == messages
    assert len(ui.frames) == len(frames)
    for a, b in zip(ui.frames, frames):
        pd.testing.assert_frame_equal(a, b)
    assert decision == before


@pytest.mark.parametrize("has_pos", [False, True])
@pytest.mark.parametrize("changes", [
    {"leveraged_timing": {"status": "고정 상태", "color": "#123456", "status_note": "고정 근거"}},
    {"leveraged_timing": {"allow_current": False}},
    *[{"is_hard_blocked": True, "decision_code": code} for code in (
        "TARGET_ZERO_NO_ADD", "LEVERAGED_DAILY_DROP_NO_ADD", "LEVERAGED_RECOVERY_DCA_BLOCK",
        "TREND_RISK_CAUSE_CHECK", "COST_MINUS_15_CAUSE_CHECK", "COST_MINUS_15_TREND_RISK",
        "PRICE_DRAWDOWN_HOLDING_CHECK", "PRICE_DRAWDOWN_NO_ENTRY",
        "SINGLE_DAY_BREAKDOWN_HOLDING_CHECK", "SINGLE_DAY_BREAKDOWN_NO_ENTRY", "OTHER")],
    {"is_hard_blocked": True, "leveraged_label_block": True},
    *[{"is_poor_rr": True, "decision_code": code} for code in (
        "LEVERAGED_DCA_WAIT_PULLBACK", "LEVERAGED_DCA_OVERHEAT_PASS", "LEVERAGED_DCA_CONDITIONAL", "OTHER")],
    *[{"is_new_core_etf": True, "current_w": weight,
       "new_core_verification": {"verdict_code": code, "verdict": "고정 검증", "detail": "고정 상세"}}
      for code in ("pass", "caution", "conditional", "wait") for weight in (1.484, 1.485)],
    {"trend_scout": True, "c": {"scout": True}}, {"trend_scout": True},
    {"trend_scout": True, "is_wait": True}, {"target_is_projection": True},
    {"rr": 1.499}, {"rr": 1.5}, {"decision_code": "MTF_OVERHEAT_SCOUT_ONLY"},
    {"is_wait": True, "decision_code": "PREMARKET_REBOUND", "decision_label": "본장 반등"},
    {"is_wait": True, "decision_code": "PREMARKET_REBOUND"},
    {"is_wait": True, "decision_code": "FUND_OVERSOLD_REBALANCE_REVIEW"},
    {"is_wait": True}, {},
])
def test_status_branch_precedence_and_notes_match_original(changes, has_pos):
    from stock_lab_core.precision_plan_text import build_plan_status

    values = dict(leveraged_timing={}, is_hard_blocked=False, leveraged_label_block=False,
                  has_pos=has_pos, decision_code="", is_poor_rr=False, is_new_core_etf=False,
                  target_w=5.0, current_w=0.0, new_core_verification={}, trend_scout=False,
                  is_wait=False, c={}, is_mtf_overheat_scout=lambda c, **kw: c.get("scout", False),
                  mtf_overheat_scout_roles=lambda: [("역할", "고정 설명")],
                  target_is_projection=False, rr=2.0, decision_label="")
    values.update(deepcopy(changes))
    before = deepcopy(values)
    block = next(n for n in original().body if isinstance(n, ast.If)
                 and isinstance(n.test, ast.Name) and n.test.id == "leveraged_timing"
                 and any(isinstance(x, ast.Name) and x.id == "status" for x in ast.walk(n)))
    reference = dict(values)
    exec(compile(ast.Module(body=[deepcopy(block)], type_ignores=[]), "<original-status>", "exec"), reference)
    assert build_plan_status(**values) == tuple(reference[k] for k in ("status", "status_color", "status_note"))
    assert values == before
