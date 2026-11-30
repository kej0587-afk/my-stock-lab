"""calc_scores_and_decision S1 (2026-11-30): `locals()` replaced by one explicit, checked context dict.

V2: the frozen pre-S1 function (git show BASE) and the current one run on the same 10,000 seeded inputs
(ETF / individual stock / leveraged / core ETF, held / unheld, free / portfolio mode, macro missing /
NaN / STORM / CAUTION / NORMAL and their boundaries, live price on / off / rejected gap, short and
very short history, broken indicators). The whole return dict, the exception (if any) and the opt-in
branch trace must be identical. The key sets are derived again from the reading code, so a reader that
starts using a new name fails here before it can silently read a missing key.
"""

import ast
from functools import lru_cache
import inspect
import json
import math
from pathlib import Path
import random
import subprocess

import numpy as np
import pytest

from stock_lab_core import decision_context, decision_engine
from stock_lab_core import market_guard_observation as observation
from tests.fixtures_price import make_price_df
from tests.test_decision_golden_snapshot import _bench_info, _to_jsonable

ROOT = Path(__file__).resolve().parents[1]
BASE = "a8228d00b9b5214598e65c15c4dc65194067b72c"
NAME = "calc_scores_and_decision"
TICKERS = (  # (ticker, is_etf, asset_class)
    ("005930.KS", False, "kr_stock"), ("TST1.KS", False, "kr_stock"), ("AAPL", False, "us_stock"),
    ("NVDA", False, "us_stock"), ("QQQM", True, "us_etf_nasdaq"), ("379810.KS", True, "us_etf_nasdaq"),
    ("TQQQ", True, "us_etf_nasdaq"), ("SOXL", True, "us_etf_semi"), ("TEST_ETF", True, "us_etf"),
    ("069500.KS", True, "kr_etf"),
)
MACROS = (None, float("nan"), 0.0, 1.0, 1.499, 1.5, 3.0, 4.499, 4.5, 6.0)
RS = ((2, "🚀강함"), (1, "보통"), (0, "약함"), (-1, "🧊약세"))
SLOPE = ((5.0, "📈RS상승중", 1), (0.0, "➖RS횡보", 0), (-5.0, "📉RS하락중", -1))


def _node(text, name=NAME):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)


def _function_text():
    return (ROOT / "app.py").read_text(encoding="utf-8")


@lru_cache
def _frozen_code():
    text = subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8")
    return compile(ast.Module(body=[_node(text)], type_ignores=[]), "<frozen calc_scores>", "exec")


def frozen_engine(app):
    """Pre-S1 function bound to the current module globals (taken after the test's patches)."""
    env = dict(vars(app))
    exec(_frozen_code(), env)
    return env[NAME]


def _case(seed):
    rng = random.Random(seed)
    ticker, is_etf, asset_class = rng.choice(TICKERS)
    days = rng.choice((2, 3, 20, 59, 61, 130, 251, 253, 260, 400))
    prices = dict(days=days, seed=seed, start_price=rng.choice((8.0, 100.0, 52000.0)),
                  daily_drift=rng.uniform(-0.004, 0.004), daily_vol=rng.uniform(0.004, 0.05))
    if rng.random() < 0.25:
        prices["tail_shock"] = rng.choice((-0.55, -0.4, -0.25, -0.12, 0.15, 0.4))
        prices["tail_shock_days"] = min(days, rng.choice((1, 3, 10)))
    held = rng.random() < 0.5
    free = rng.random() < 0.3
    total = rng.choice((0.0, 10_000_000.0, 250_000_000.0))
    kwargs = dict(
        name="대조종목", ticker=ticker, is_etf=is_etf, asset_class=asset_class,
        my_price=rng.choice((0.0, 50.0, 100.0, 150.0)) if held else 0.0, has_pos=held,
        fin_score=rng.choice((0, 1, 2, 3, 4, None)) if not is_etf else rng.choice((0, 4)),
        is_free=free, app_mode="자유모드" if free else "개인모드", user_total_asset=total,
        user_curr_w=rng.choice((None, 0.0, 3.0, 12.5, 40.0)), user_targ_w=rng.choice((None, 0.0, 5.0, 10.0, 30.0)),
        _macro_penalty=rng.choice((None, 0.0, 0.5, 1.0, 2.0)), _final_macro_risk=rng.choice(MACROS),
        _total_eval=rng.choice((None, 0.0, total)),
        _cash_available=rng.choice((None, 0.0, 1_000_000.0)), _reserve_available=rng.choice((None, 0.0, 5_000_000.0)),
    )
    live_gap = rng.choice((0.0, 0.0, 0.02, -0.03, 0.6, -0.6))
    damage = rng.choice((None, None, None, None, "RSI", "MFI", "Close", "drop_bb"))
    return prices, rng.choice(RS), rng.choice(SLOPE), kwargs, live_gap, damage


def _frame(prices, damage):
    frame = make_price_df(**prices)
    if damage == "drop_bb":
        frame = frame.drop(columns=[c for c in frame.columns if c.startswith("BB")])
    elif damage:
        frame.loc[frame.index[-1], damage] = np.nan
    return frame


def _jsonable(value):
    return json.loads(json.dumps(_to_jsonable(value), default=str, allow_nan=False))


def _outcome(engine, frame, live, kwargs):
    sink = {}
    try:
        result = engine(df=frame.copy(deep=True), live_price=live, _observation_sink=sink, **kwargs)
    except Exception as exc:  # noqa: BLE001 - compared, not swallowed
        return "raise", f"{type(exc).__name__}: {exc}", None
    return "ok", _jsonable(result), _jsonable(sink)


def _patch(app, monkeypatch, frame, rs, slope):
    monkeypatch.setattr(app, "get_rs_score", lambda *a: rs)
    monkeypatch.setattr(app, "get_rs_slope", lambda *a: slope)
    monkeypatch.setattr(app, "get_auto_benchmark_info", lambda *a: _bench_info())
    monkeypatch.setattr(decision_engine, "_get_live_price_row_date", lambda _: frame.index[-1])


@pytest.mark.parametrize("chunk", range(10))
def test_frozen_and_explicit_context_engines_agree_on_seeded_inputs(app_module, monkeypatch, chunk):
    codes, captured, raised = set(), 0, 0
    for seed in range(chunk * 1000, chunk * 1000 + 1000):
        prices, rs, slope, kwargs, live_gap, damage = _case(seed)
        frame = _frame(prices, damage)
        _patch(app_module, monkeypatch, frame, rs, slope)
        live = float(frame.Close.iloc[-1]) * (1 + live_gap) if live_gap else 0.0
        before = _outcome(frozen_engine(app_module), frame, live, kwargs)
        after = _outcome(app_module.calc_scores_and_decision, frame, live, kwargs)
        assert after == before, seed
        if after[0] == "raise":
            raised += 1
            continue
        # Dict equality ignores insertion order, including inside the observation.
        assert json.dumps(after[1:], ensure_ascii=False) == json.dumps(before[1:], ensure_ascii=False), seed
        codes.add(after[1]["decision_code"])
        captured += after[2].get("status") == "captured"
    assert captured > 850 and raised < 150  # very short (2-3 day) frames raise in both
    assert len(codes) >= 10
    if chunk == 0:  # the hard-block and data branches named in the user's conditions are reached
        assert codes & {"DATA_ERROR", "NEW_ETF_MIN_DATA_WATCH", "DATA_UNAVAILABLE"}


def test_no_locals_and_literal_maps_each_name_to_itself():
    from tests.decision_observation_ast_contract import before_staged_context
    fn = before_staged_context(_node(_function_text()))
    assert not any(isinstance(n, ast.Name) and n.id == "locals" for n in ast.walk(fn))
    assigns = [n for n in fn.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_decision_context"]
    assert len(assigns) == 1
    literal = assigns[0].value.args[0]
    keys = [k.value for k in literal.keys]
    assert all(isinstance(v, ast.Name) and v.id == k for k, v in zip(keys, literal.values))
    assert len(keys) == len(set(keys)) and set(keys) == decision_context.DECISION_CONTEXT_KEYS
    # every name is a parameter or assigned in the function body
    bound = {a.arg for a in fn.args.args} | {
        t.id for n in ast.walk(fn) if isinstance(n, (ast.Assign, ast.AnnAssign))
        for target in (n.targets if isinstance(n, ast.Assign) else [n.target])
        for t in ast.walk(target) if isinstance(t, ast.Name)}
    assert set(keys) <= bound


def test_result_keys_are_exactly_what_the_result_builder_reads():
    fn = _node(inspect.getsource(decision_engine), "build_decision_result")
    read = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Subscript) and getattr(node.value, "id", "") == "ctx":
            read.add(node.slice.value)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
                and getattr(node.func.value, "id", "") == "ctx"):
            read.add(node.args[0].value)
    assert read == decision_context.DECISION_RESULT_CONTEXT_KEYS


def test_trace_keys_cover_branch_signatures_and_capture_extras():
    expected = set()
    for function in (observation.policies.select_free_mode_decision,
                     observation.priority.select_portfolio_priority_decision,
                     observation.followup.select_portfolio_followup_decision,
                     observation.finalization.finalize_decision_sizing):
        expected |= set(inspect.signature(function).parameters)
    expected -= set(observation._CALLBACKS) | {"decision_outcome", "dec", "col"}
    fn = _node(inspect.getsource(observation), "capture_decision_branch_trace")
    for node in ast.walk(fn):
        if isinstance(node, ast.Subscript) and getattr(node.value, "id", "") in {"context", "resolved"} \
                and isinstance(node.slice, ast.Constant):
            expected.add(node.slice.value)
        if isinstance(node, ast.DictComp):
            expected |= {e.value for e in node.generators[0].iter.elts}
    expected -= {"history_days"}  # written by the capture itself from len(df)
    assert expected == decision_context.DECISION_TRACE_CONTEXT_KEYS


def test_checked_context_rejects_missing_and_extra_names():
    full = dict.fromkeys(decision_context.DECISION_CONTEXT_KEYS)
    assert decision_context.checked_decision_context(full) is full
    with pytest.raises(KeyError, match="missing=\\['cur_p'\\]"):
        decision_context.checked_decision_context({k: v for k, v in full.items() if k != "cur_p"})
    with pytest.raises(KeyError, match="extra=\\['secret'\\]"):
        decision_context.checked_decision_context({**full, "secret": 1})


def test_negative_control_a_changed_value_is_caught(app_module, monkeypatch):
    """V6: if the context handed a wrong value for one name, the seeded comparison would fail."""
    prices, rs, slope, kwargs, live_gap, damage = _case(7)
    frame = _frame(prices, damage)
    _patch(app_module, monkeypatch, frame, rs, slope)
    before = _outcome(frozen_engine(app_module), frame, 0.0, kwargs)
    original = decision_engine.build_decision_result
    monkeypatch.setattr(app_module, "build_decision_result", lambda ctx: original({**ctx, "grade": "Z"}))
    after = _outcome(app_module.calc_scores_and_decision, frame, 0.0, kwargs)
    assert after != before


def test_new_module_records_loaded_source():
    from stock_lab_core import report_build
    assert report_build._LOADED[decision_context.__name__]["sha256"]
    assert math.isfinite(len(decision_context.DECISION_CONTEXT_KEYS))


V3_BASE = dict(name="대조종목", ticker="TST1.KS", is_etf=False, asset_class="kr_stock", my_price=0.0, has_pos=False,
               fin_score=4, is_free=False, app_mode="개인모드", user_total_asset=1e8, user_curr_w=0.0,
               user_targ_w=10.0, _macro_penalty=0.0, _final_macro_risk=1.0, _total_eval=1e8,
               _cash_available=5e6, _reserve_available=1e7)
V3_CASES = {  # name: (overrides, frame damage, codes the block must produce)
    "buy_signal_reference": ({}, None, None),
    "financial_f": ({"fin_score": 1}, None, {"HARD_BLOCK_FINANCIAL_F"}),
    "overweight_held": ({"has_pos": True, "my_price": 80.0, "user_curr_w": 20.0}, None, {"HARD_BLOCK_OVERWEIGHT"}),
    "target_filled_held": ({"has_pos": True, "my_price": 80.0, "user_curr_w": 10.0}, None,
                           {"HARD_BLOCK_TARGET_FILLED"}),
    "zero_target_held": ({"has_pos": True, "my_price": 80.0, "user_curr_w": 3.0, "user_targ_w": 0.0}, None,
                         {"TARGET_ZERO_NO_ADD"}),
    "storm_held": ({"has_pos": True, "my_price": 80.0, "user_curr_w": 5.0, "_final_macro_risk": 4.5}, None,
                   {"MACRO_STORM_HOLDING_CAUTION"}),
    "macro_missing": ({"_final_macro_risk": float("nan")}, None, None),
    "data_error": ({}, "rebuild_failed", {"DATA_ERROR"}),
    "data_error_held": ({"has_pos": True, "my_price": 80.0, "user_curr_w": 5.0}, "rebuild_failed", {"DATA_ERROR"}),
    "core_etf_storm": ({"ticker": "QQQM", "is_etf": True, "asset_class": "us_etf_nasdaq",
                        "_final_macro_risk": 4.5}, None, None),
    "leveraged_held": ({"ticker": "SOXL", "is_etf": True, "asset_class": "us_etf_semi", "has_pos": True,
                        "my_price": 80.0, "user_curr_w": 3.0, "user_targ_w": 5.0}, None, None),
}


@pytest.mark.parametrize("case", sorted(V3_CASES))
def test_hard_blocks_win_over_a_buy_signal_in_both_engines(app_module, monkeypatch, case):
    """V3: on a strong-uptrend frame (a buy signal), each block still decides, identically before and after."""
    overrides, damage, codes = V3_CASES[case]
    frame = _frame(dict(daily_drift=0.003, daily_vol=0.015, seed=2), None)  # NEW_ENTRY_LEADER when unblocked
    _patch(app_module, monkeypatch, frame, (2, "🚀강함"), (5.0, "📈RS상승중", 1))
    kwargs = {**V3_BASE, **overrides}
    if damage == "rebuild_failed":  # the live indicator rebuild failed: the engine must not size a buy
        kwargs["_live_indicator_context"] = (frame, False, "실시간 지표 재계산 실패: 종가 기준 확인 필요")
    before = _outcome(frozen_engine(app_module), frame, 0.0, kwargs)
    after = _outcome(app_module.calc_scores_and_decision, frame, 0.0, kwargs)
    assert after == before and after[0] == "ok"
    result = after[1]
    if case == "buy_signal_reference":
        assert result["decision_code"] == "NEW_ENTRY_LEADER" and result["decision_group"] == "buyish"
    if codes:
        assert result["decision_code"] in codes, result["decision_code"]
    if damage:
        assert result["buy_amt"] == 0
    if case == "macro_missing":
        assert result["macro_data_status"] == "missing"


def test_engine_wiring_restores_to_base_and_policy_modules_are_untouched():
    """V5: inline the reviewed wiring and compare the entire engine to the original."""
    from tests.decision_observation_ast_contract import before_explicit_context
    changed = subprocess.check_output(["git", "diff", "--name-only", BASE, "--", "stock_lab_core/decision_*.py",
                                       "stock_lab_core/market_guard_observation.py"],
                                      cwd=ROOT, encoding="utf-8").split()
    assert set(changed) <= {"stock_lab_core/decision_context.py", "stock_lab_core/decision_inputs.py"}
    old, new = _node(_base_source_text()), before_explicit_context(_node(_function_text()))
    assert ast.dump(old) == ast.dump(new)


def test_only_stage_zero_helpers_and_their_pure_imports_added_to_decision_inputs(app_module):
    from stock_lab_core import decision_inputs

    path = "stock_lab_core/decision_inputs.py"
    old = ast.parse(subprocess.check_output(["git", "show", BASE + ":" + path], cwd=ROOT, encoding="utf-8"))
    current = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    additions = {"prepare_decision_runtime_context", "normalize_decision_identity"}
    assert additions <= {getattr(n, "name", None) for n in current.body}
    current.body = [n for n in current.body if not (isinstance(n, ast.FunctionDef) and n.name in additions)]
    pure = {"is_known_individual_stock_ticker", "normalize_individual_stock_asset_class", "sanitize_ticker_value"}
    for name in pure | {"finite_num"}:
        assert getattr(decision_inputs, name) is getattr(app_module, name)
    for stmt in list(current.body):
        if isinstance(stmt, ast.ImportFrom) and stmt.module in ("stock_lab_core.asset_classifier", "stock_lab_core.formatters"):
            stmt.names = [alias for alias in stmt.names if alias.name not in pure]
            if not stmt.names:
                current.body.remove(stmt)
    assert ast.dump(current) == ast.dump(old)


@pytest.mark.parametrize("stop_at", ["resolve_decision_runtime_inputs", "current_macro_missing_components",
                                     "sanitize_asset_name", "prepare_decision_price_inputs"])
def test_runtime_and_identity_keep_read_order_and_propagate_exceptions(app_module, monkeypatch, stop_at):
    calls = []

    def tracked(name, result):
        def call(*args, **kwargs):
            calls.append((name, args))
            if name == stop_at:
                raise LookupError(name)
            return result
        return call

    reads = {"resolve_decision_runtime_inputs": (1.0, float("nan"), 0.0),
             "current_macro_missing_components": ("credit",), "sanitize_asset_name": "테스트",
             "prepare_decision_price_inputs": None}
    for name, result in reads.items():
        monkeypatch.setattr(app_module, name, tracked(name, result))
    args = ("표시명", " aapl ", True, "us_etf", None, 0, False, 3)
    with pytest.raises(LookupError, match=stop_at):
        frozen_engine(app_module)(*args)
    expected = list(calls)
    calls.clear()
    with pytest.raises(LookupError, match=stop_at):
        app_module.calc_scores_and_decision(*args)
    assert calls == expected
    assert [name for name, _ in calls] == list(reads)[:list(reads).index(stop_at) + 1]


@pytest.mark.parametrize("input_stage, missing", [
    ("prepare_decision_price_inputs", "ret_6m"),
    ("build_price_history_context", "high_52w"),
    ("prepare_decision_technical_inputs", "tech_total"),
    ("build_tactical_price_context", "vol_ratio"),
    ("build_position_management_context", "core_dca_rate"),
    ("build_entry_signal_context", "is_clean_leader_entry"),
    ("build_structure_damage_context", "is_capitulation_selloff"),
])
def test_stage_projection_preserves_order_and_missing_field(app_module, monkeypatch, input_stage, missing):
    frame = _frame(dict(seed=2), None)
    _patch(app_module, monkeypatch, frame, (2, "🚀강함"), (5.0, "📈RS상승중", 1))
    original = getattr(app_module, input_stage)
    reads = []

    class Observed(dict):
        def __getitem__(self, key):
            reads.append(key)
            return super().__getitem__(key)

    def incomplete(*args, **kwargs):
        out = Observed(original(*args, **kwargs))
        del out[missing]
        return out

    monkeypatch.setattr(app_module, input_stage, incomplete)
    baseline = _outcome(frozen_engine(app_module), frame, 0, V3_BASE)
    expected = list(reads)
    reads.clear()
    current = _outcome(app_module.calc_scores_and_decision, frame, 0, V3_BASE)
    assert current == baseline and current[:2] == ("raise", f"KeyError: '{missing}'")
    assert reads == expected and reads[-1] == missing


@lru_cache
def _base_source_text():
    return subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8")


def test_branch_arguments_preserve_order_and_require_every_parameter():
    for names in (decision_context.FREE_MODE_ARGUMENTS, decision_context.PRIORITY_ARGUMENTS,
                  decision_context.FOLLOWUP_ARGUMENTS):
        values = {name: object() for name in reversed(names)}
        selected = decision_context.branch_arguments(names, {**values, "unused": object()})
        assert list(selected.items()) == [(name, values[name]) for name in names]
        for missing in names:
            with pytest.raises(TypeError, match=missing):
                decision_context.branch_arguments(names, {k: v for k, v in values.items() if k != missing})


def test_branch_argument_negative_control_catches_lost_financial_block(app_module, monkeypatch):
    frame = _frame(dict(daily_drift=0.003, daily_vol=0.015, seed=2), None)
    _patch(app_module, monkeypatch, frame, (2, "🚀강함"), (5.0, "📈RS상승중", 1))
    blocked = {**V3_BASE, **V3_CASES["financial_f"][0]}
    original = _outcome(frozen_engine(app_module), frame, 0, blocked)
    assert original[0] == "ok" and original[1]["decision_code"] == "HARD_BLOCK_FINANCIAL_F"
    select = decision_context.branch_arguments

    def corrupt_priority(names, context):
        if names == decision_context.PRIORITY_ARGUMENTS:
            context = {**context, "fin_score": V3_BASE["fin_score"]}
        return select(names, context)

    monkeypatch.setattr(app_module, "branch_arguments", corrupt_priority)
    current = _outcome(app_module.calc_scores_and_decision, frame, 0, blocked)
    assert current[0] == "ok" and current[1]["decision_code"] != original[1]["decision_code"]
