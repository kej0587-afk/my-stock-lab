"""build_pre_buy_final_checks split step 1 (2026-11-30): two blocks moved verbatim; outputs must not move.

The original blocks are cut from the frozen function (git show BASE) and wrapped as functions with the
same inputs, then driven with seeded inputs that reach every branch: leveraged stages and multiples,
entry verdicts, timing text, the RAM profile with and without the R/R 2.0 price, target 0 or set,
recovery counts, short history, drawdown and every block/caution/pass count combination.
"""

import ast
from functools import lru_cache
import math
from pathlib import Path
import random
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
BASE = "af5a9b1bd2190bb1d54bcc6ff83fbc356393f3a0"
NAME = "build_pre_buy_final_checks"


def _fn(text, name):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)


@lru_cache
def _base_fn():
    return _fn(subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8"), NAME)


def _args(*names):
    return ast.arguments(posonlyargs=[], args=[ast.arg(arg=n) for n in names], kwonlyargs=[], kw_defaults=[],
                         defaults=[])


def _compile(body, name, params, namespace):
    fn = ast.FunctionDef(name=name, args=_args(*params), body=body, decorator_list=[], returns=None,
                         type_params=[])
    module = ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[]))
    exec(compile(module, "<frozen block>", "exec"), namespace)
    return namespace[name]


@lru_cache
def _frozen(app_module_id):
    import app
    fn = _base_fn()
    verdict_if = next(n for n in fn.body if isinstance(n, ast.If)
                      and ast.unparse(n.test) == "leveraged_state and leveraged_state.get('dca_multiple') == '×0'")
    verdict_body = [verdict_if, ast.parse("return final_label, final_color, action").body[0]]
    lev_if = next(n for n in fn.body if isinstance(n, ast.If) and ast.unparse(n.test) == "leveraged_state")
    start = next(i for i, s in enumerate(lev_if.body) if ast.unparse(s).startswith("leveraged_timing_state ="))
    lev_body = lev_if.body[start + 1:]
    assert ast.unparse(lev_body[-1]).startswith("add_check(")
    namespace = dict(vars(app))
    namespace["add_check"] = lambda *row: row
    lev_body = lev_body[:-1] + [ast.Return(value=lev_body[-1].value)]
    verdict = _compile(verdict_body, "frozen_verdict", ("c", "leveraged_state", "leveraged_timing_state", "target_w",
                                                        "block_count", "caution_count", "pass_count"), namespace)
    row = _compile(lev_body, "frozen_row", ("c", "leveraged_state", "leveraged_timing_state", "target_w", "dd"),
                   namespace)
    return verdict, row


STAGES = ("미보유 관찰", "회복 전 DCA 보류", "과열패스", "1차 DCA 후보", "정상 DCA", "-", "")
MULTIPLES = ("×0", "×0.5", "×1", "-")
VERDICTS = ("타점가능", "가능", "조건부", "대기", "", "관찰")
TIMING = ("", "추격금지 구간", "1차 소액 가능", "눌림 대기")


def _case(seed):
    rng = random.Random(seed)
    state = {} if rng.random() < 0.15 else {
        "dca_stage": rng.choice(STAGES), "dca_multiple": rng.choice(MULTIPLES),
        "recovery_passed": rng.choice((0, 2, 3, 4, 5, 6, None)), "recovery_label": "3/6", "recovery_state": "회복중",
        "underlying_1w_avg": rng.choice((None, float("nan"), -2.5, 1.2)), "dca_note": rng.choice(("", "메모.")),
        "profile_key": rng.choice(("RAM", "SOXL", "", "TQQQ")),
    }
    timing = {"status": rng.choice(TIMING), "entry1_verdict": rng.choice(VERDICTS),
              "technical_entry_ready": rng.random() < 0.3} if rng.random() < 0.9 else {}
    cur = rng.choice((8.0, 12.0, 15.5, float("nan")))
    c = {"cur_p": cur, "ma20": rng.choice((10.0, 14.0, float("nan"))), "short_history": rng.random() < 0.2,
         "rr_target": rng.choice((18.0, 25.0, None)), "rr_stop": rng.choice((7.0, 11.0, None)),
         "atr": rng.choice((0.8, None)), "rr_ratio": rng.choice((0.5, 1.5, 2.5, None))}
    counts = (rng.randint(0, 3), rng.randint(0, 5), rng.randint(0, 9))
    return c, state, timing, rng.choice((0.0, -1.0, 5.0)), rng.choice((-0.5, -0.3, -0.29, 0.0)), counts


def _run(fn, *args):
    """Result or exception text: the original raises on recovery_passed=None (int(None)); so must the split."""
    try:
        return fn(*args)
    except Exception as exc:  # noqa: BLE001 - compared, not swallowed
        return ("raise", f"{type(exc).__name__}: {exc}")


def _same(a, b):
    def norm(v):
        return "nan" if isinstance(v, float) and math.isnan(v) else v
    return tuple(map(norm, a)) == tuple(map(norm, b))


@pytest.mark.parametrize("chunk", range(4))
def test_verdict_and_leveraged_row_match_the_original_blocks(app_module, chunk):
    frozen_verdict, frozen_row = _frozen(id(app_module))
    labels = set()
    for seed in range(chunk * 1500, chunk * 1500 + 1500):
        c, state, timing, target_w, dd, (block, caution, passed) = _case(seed)
        args = (c, state, timing, target_w, block, caution, passed)
        before = _run(frozen_verdict, *args)
        assert _same(_run(app_module._select_pre_buy_final_verdict, *args), before), seed
        labels.add(before[0])
        if state:
            row_args = (c, state, timing, target_w, dd)
            assert _same(_run(app_module._leveraged_final_check_row, *row_args), _run(frozen_row, *row_args)), seed
    # every verdict family is reached, including RAM and the plain count ladder
    assert {"매수 금지", "대기", "소액 분할", "분할 가능", "조건부 관망", "DCA 보류", "DCA 대기",
            "조건부 DCA 대기", "타점 대기"} <= labels
    assert labels & {"1차 소액만", "조건부 DCA 소액"}


def test_negative_control_a_changed_boundary_is_caught(app_module, monkeypatch):
    frozen_verdict, _ = _frozen(id(app_module))
    import app
    text = ast.unparse(_fn((ROOT / "app.py").read_text(encoding="utf-8"), "_select_pre_buy_final_verdict"))
    namespace = dict(vars(app))
    exec(text.replace("caution_count >= 3", "caution_count >= 4"), namespace)
    mutated = namespace["_select_pre_buy_final_verdict"]
    assert any(not _same(_run(mutated, *a), _run(frozen_verdict, *a)) for a in (
        (_case(s)[0], {}, {}, 5.0, 0, 3, 2) for s in range(5)))


def test_split_shrank_the_function():
    sizes = {n.name: n.end_lineno - n.lineno + 1 for n in ast.parse((ROOT / "app.py").read_text(encoding="utf-8")).body
             if isinstance(n, ast.FunctionDef)}
    assert sizes[NAME] < 334 - 120
    assert sizes["_select_pre_buy_final_verdict"] < 120 and sizes["_leveraged_final_check_row"] < 50
