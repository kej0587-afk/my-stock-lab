"""build_fin_judgements split one responsibility at a time (2026-11-29); outputs must not move.

The frozen pre-split function (git show BASE) and the current one run on the same seeded random
financial statements: general / insurance / financial profiles, order profile on and off, missing,
None, NaN, zero, negative and boundary values, adjacent and non-adjacent quarters. Every judgement
text, metric and derived value must be identical, and so must the weighted financial score built from
them, so no score, grade or gate input can move.
"""

import ast
from functools import lru_cache
import math
from pathlib import Path
import random
import subprocess

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
BASE = "c01a212eb7e7560c4a1def40291762f6b24c4232"
NAME = "build_fin_judgements"
FIELDS = ("revenue", "op_income", "net_income", "ocf", "cash", "equity", "liabilities",
          "op_margin", "net_margin", "roe", "debt_ratio")
# Thresholds used inside the function, so draws land on and around every boundary.
EDGES = (-25, -20, -15, -10, -5, 0, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 180, 220, 250, 300, 500)


def _node(text, name=NAME):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)


@lru_cache
def frozen_builder():
    import app
    text = subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8")
    env = dict(vars(app))
    exec(compile(ast.Module(body=[_node(text)], type_ignores=[]), "<frozen build_fin_judgements>", "exec"), env)
    return env[NAME]


def _value(rng):
    roll = rng.random()
    if roll < 0.02:
        return None
    if roll < 0.14:
        return float("nan")
    if roll < 0.18:
        return 0
    if roll < 0.45:
        return rng.choice(EDGES) + rng.choice((-0.01, 0, 0.01))
    return rng.uniform(-2000, 5000) * rng.choice((1, 1, 1, 1000))


def _row(rng, profile):
    row = {field: _value(rng) for field in FIELDS if rng.random() > 0.07}
    if profile and rng.random() < 0.3:
        row["financial_profile"] = profile
    return row


def _case(seed):
    rng = random.Random(seed)
    profile = rng.choice(("", "general", "insurance", "financial", "INSURANCE"))
    annual = [_row(rng, profile) for _ in range(rng.choice((0, 1, 2, 3, 3, 4)))]
    if annual and rng.random() < 0.3:  # strictly rising / falling revenue and operating income
        step = rng.choice((1, -1))
        for i, row in enumerate(annual):
            row["revenue"], row["op_income"] = 1000 + step * 100 * i, 100 + step * 10 * i
    quarter = []
    for i in range(rng.choice((0, 1, 2, 2, 3))):
        row = _row(rng, profile)
        row["fiscal_year"] = "2026"
        row["report_code"] = f"Q{i + 1}" if rng.random() < 0.8 else "Q4"
        quarter.append(row)
    fin = {"annual": annual, "quarter": quarter}
    if profile and rng.random() < 0.5:
        fin["financial_profile"] = profile
    if rng.random() < 0.05:
        fin = {"annual": None, "quarter": None}
    return fin, rng.random() < 0.5


def freeze(value):
    if isinstance(value, dict):
        return tuple((k, freeze(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return tuple(freeze(v) for v in value)
    if isinstance(value, float) and math.isnan(value):
        return "nan"
    if isinstance(value, (np.floating,)):
        return "nan" if np.isnan(value) else float(value)
    return value


def _outcome(builder, fin, order):
    """Result, or the exception type and text: the frozen function raises on some None values
    (e.g. ``latest_a.get("net_income", 0) >= 0`` with net_income=None); the split must raise the same."""
    try:
        return "ok", builder(fin, order_profile=order)
    except Exception as exc:  # noqa: BLE001 - compared, not swallowed
        return "raise", f"{type(exc).__name__}: {exc}"


def _score(app_module, judgements):
    return freeze(app_module.calc_weighted_fin_total(judgements, 1))


@pytest.mark.parametrize("chunk", range(8))
def test_random_statements_give_identical_judgements_metrics_and_score(app_module, chunk):
    frozen = frozen_builder()
    financial_cases = raised = 0
    for seed in range(chunk * 500, chunk * 500 + 500):
        fin, order = _case(seed)
        before = _outcome(frozen, fin, order)
        after = _outcome(app_module.build_fin_judgements, fin, order)
        assert freeze(after) == freeze(before), seed
        if after[0] == "raise":
            raised += 1
            continue
        after, before = after[1], before[1]
        assert list(after[2]) == list(before[2]), seed  # key order feeds display order
        assert _score(app_module, after[2]) == _score(app_module, before[2]), seed
        financial_cases += after[3]["derived"]["financial_profile"].lower() in {"insurance", "financial"}
    assert financial_cases > 50 and raised < 250


def test_financial_override_branch_is_exercised_both_ways(app_module):
    frozen = frozen_builder()
    base = {"revenue": 1000, "op_income": 80, "net_income": 50, "ocf": -10, "cash": 5, "equity": 900,
            "liabilities": 8000, "op_margin": 8, "net_margin": 5, "roe": 7, "debt_ratio": 900}
    for profile in ("insurance", "financial", "general"):
        for sign in (1, -1):
            row = dict(base, net_income=50 * sign, equity=900 * sign)
            q1 = dict(row, fiscal_year="2026", report_code="Q1")
            q2 = dict(row, fiscal_year="2026", report_code="Q2")
            fin = {"annual": [row, row, row], "quarter": [q1, q2], "financial_profile": profile}
            for order in (False, True):
                assert freeze(app_module.build_fin_judgements(fin, order)) == freeze(frozen(fin, order))
    fin = {"annual": [base], "quarter": [], "financial_profile": "insurance"}  # override with no quarter
    assert freeze(app_module.build_fin_judgements(fin)) == freeze(frozen(fin))


def test_split_shrank_the_function_and_helpers_stay_small():
    text = (ROOT / "app.py").read_text(encoding="utf-8")
    base = subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8")
    old, new = _node(base), _node(text)
    assert old.end_lineno - old.lineno + 1 == 368
    assert new.end_lineno - new.lineno + 1 < 368 - 60
    for name in ("_apply_financial_business_overrides", "_build_quarter_fin_judgements", "_build_annual_fin_judgements"):
        helper = _node(text, name)
        assert helper.end_lineno - helper.lineno + 1 < 150, name
    assert new.end_lineno - new.lineno + 1 < 120  # step 3: annual judgements moved out; only wiring left
