"""상세 종합 포트폴리오 평가 text moved to stock_lab_core.portfolio_evaluation_text (2026-11-29).

The frozen inline renderer (git show BASE) and the current one run with the same metrics and a
recording ``st``; every call (warning / info / html markdown / caption, in order) must be identical.
Inputs cover very short / short / long analysis periods, missing volatility, MDD and benchmarks,
leverage on and off, concentration bands, and stress results with a gain and a loss.
"""

import ast
from copy import deepcopy
import re
from functools import lru_cache
from pathlib import Path
import subprocess

import numpy as np
import pytest

from tests.test_portfolio_renderer_refactor import UI, freeze, report

ROOT = Path(__file__).resolve().parents[1]
BASE = "d612bba6c98d84159c59adde89e3cf5a714fa8b5"
NAME = "_render_portfolio_detailed_evaluation"


# Approved wording change (2026-11-30 user decision): the volatility body sentence now agrees with
# the title's grade and calls 약 16% a 참고 기준. Only that one sentence is masked on both sides;
# every other call, number and threshold must still match the frozen renderer exactly.
_OLD_VOL = re.compile(r"S&P500 장기 평균이 약 16%이므로, [^\n]*?은 시장 평균과 비교해 (낮은|높은) 수준입니다\.")
_NEW_VOL = re.compile(r"연간 변동성은 (계산되지 않아 미확인입니다\.|[^\n]*?참고 기준은 고정 비교값이며 특정 기간의 시장 평균 측정값이 아닙니다\.\))")


def mask_volatility_sentence(value):
    if isinstance(value, str):
        return _NEW_VOL.sub("<VOL>", _OLD_VOL.sub("<VOL>", value))
    if isinstance(value, tuple):
        return tuple(mask_volatility_sentence(item) for item in value)
    if isinstance(value, list):
        return [mask_volatility_sentence(item) for item in value]
    return value


def _node(text):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == NAME)


@lru_cache
def base_source():
    return subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8")


def _metrics(kind, variant):
    metrics = deepcopy(report(kind)[0])
    if variant == "very_short":
        metrics["portfolio_observation_count"] = 60
        metrics.update(portfolio_annual_return=45., portfolio_vol=15., sharpe_ratio=3.1)
    elif variant == "short":
        metrics["portfolio_observation_count"] = 200
        metrics.update(top1_weight=28., portfolio_mdd=-10.)
    elif variant == "long":
        metrics["portfolio_observation_count"] = 800
        metrics.update(top1_weight=12., top3_weight=30., leverage_summary={}, portfolio_mdd=-35.)
        metrics["stress_results"] = metrics.get("stress_results", []) + [
            {"시나리오": "Rally", "기간": "f2", "설명": "gain", "포트 추정 손익(%)": 3., "추정 손실액(원)": 0}]
    elif variant == "boundary":  # every threshold hit exactly
        metrics["portfolio_observation_count"] = 126
        metrics.update(top1_weight=35., top3_weight=60., portfolio_vol=22., portfolio_mdd=-15., sharpe_ratio=2.5,
                       portfolio_annual_return=30., avg_corr=.5)
    elif variant == "no_total":
        metrics.update(total_asset=0.0, avg_corr=np.nan, benchmark_blended={}, benchmark_voo={}, benchmark_kr={})
    return metrics


def _run(source, app_module, metrics, reserve):
    ui = UI(True)
    env = dict(vars(app_module), st=ui)
    exec(compile(ast.Module(body=[_node(source)], type_ignores=[]), f"<{NAME}>", "exec"), env)
    env[NAME](deepcopy(metrics), reserve)
    return ui.log


@pytest.mark.parametrize("kind", ["rich", "minimal", "healthy"])
@pytest.mark.parametrize("variant", ["base", "very_short", "short", "long", "boundary", "no_total"])
@pytest.mark.parametrize("reserve", [5., 20.])
def test_blocks_identical_to_frozen_inline_renderer(app_module, kind, variant, reserve):
    metrics = _metrics(kind, variant)
    before = _run(base_source(), app_module, metrics, reserve)
    after = _run((ROOT / "app.py").read_text(encoding="utf-8"), app_module, metrics, reserve)
    assert mask_volatility_sentence(freeze(after)) == mask_volatility_sentence(freeze(before))
    assert len(after) >= 4


def test_toggle_off_renders_only_the_hint(app_module):
    ui = UI(False)
    env = dict(vars(app_module), st=ui)
    exec(compile(ast.Module(body=[_node((ROOT / "app.py").read_text(encoding="utf-8"))], type_ignores=[]), NAME, "exec"), env)
    env[NAME](report("rich")[0], 10.)
    assert [call[0] for call in ui.log] == ["markdown", "toggle", "caption"]


def test_text_module_is_pure_and_renderer_shrank():
    text = (ROOT / "stock_lab_core" / "portfolio_evaluation_text.py").read_text(encoding="utf-8")
    code = ast.parse(text)
    imported = {alias.name for node in ast.walk(code) if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in node.names} | {node.module for node in ast.walk(code) if isinstance(node, ast.ImportFrom)}
    assert not any("streamlit" in str(name) for name in imported)
    assert not any(isinstance(node, ast.Name) and node.id == "st" for node in ast.walk(code))
    old, new = _node(base_source()), _node((ROOT / "app.py").read_text(encoding="utf-8"))
    assert old.end_lineno - old.lineno + 1 == 319
    assert new.end_lineno - new.lineno + 1 < 30


@pytest.mark.parametrize("vol,level,expected", [
    (16.3, "보통(균형형)", "연간 변동성은 16.3%로 참고 기준 약 16%와 유사한 수준이며, 현행 위험등급은 보통(균형형)입니다."),
    (13.9, "보통(균형형)", "13.9%로 참고 기준 약 16%보다 낮은 수준이며, 현행 위험등급은 보통(균형형)입니다."),
    (18.0, "보통(균형형)", "18.0%로 참고 기준 약 16%와 유사한 수준"),
    (25.0, "높음(공격적)", "25.0%로 참고 기준 약 16%보다 높은 수준이며, 현행 위험등급은 높음(공격적)입니다."),
])
def test_volatility_sentence_agrees_with_grade(vol, level, expected):
    from stock_lab_core.portfolio_evaluation_text import _volatility_reference_sentence
    text = _volatility_reference_sentence(vol, level)
    assert expected in text and "시장 평균과 비교해" not in text and "S&P500 장기 평균" not in text


def test_volatility_sentence_missing_value_is_unconfirmed():
    from stock_lab_core.portfolio_evaluation_text import _volatility_reference_sentence
    assert _volatility_reference_sentence(np.nan, "-") == "연간 변동성은 계산되지 않아 미확인입니다."


def test_prod_case_title_and_body_agree(app_module):
    """11-29 23:37 KST prod: 16.3% titled 보통(균형형) but body said 시장 평균보다 높은. Now both say 보통/유사."""
    metrics = _metrics("rich", "base")
    metrics.update(portfolio_vol=16.3, portfolio_mdd=-21.1)
    log = _run((ROOT / "app.py").read_text(encoding="utf-8"), app_module, metrics, 5.)
    panel = next(str(call) for call in log if "변동성 16.3%" in str(call))
    assert "변동성 16.3% (보통(균형형))" in panel
    assert "참고 기준 약 16%와 유사한 수준이며, 현행 위험등급은 보통(균형형)입니다." in panel
    assert "높은 수준" not in panel
