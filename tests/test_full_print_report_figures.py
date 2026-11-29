"""render_full_print_report charts moved to pure helpers; the frozen pre-extraction renderer is the reference.

Both renderers run with the same synthetic account inputs and a recording ``st``; every Streamlit
call (titles, metrics, tables, Plotly JSON, notices) must be identical, except the generation
minute in the caption, which is pinned.
"""

import ast
from datetime import datetime
from functools import lru_cache
from pathlib import Path
import subprocess

import pandas as pd
import plotly.graph_objects as go
import pytest

from stock_lab_core import formatters, portfolio

ROOT = Path(__file__).resolve().parents[1]
BASE = "f758d0e1dcc429dbada884ff86f5eacaa3771e41"
RENDERER = "render_full_print_report"


def _renderer(text):
    return next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == RENDERER)


@lru_cache
def base_source():
    return subprocess.check_output(["git", "show", BASE + ":app.py"], cwd=ROOT, encoding="utf-8-sig")


def current_source():
    return (ROOT / "app.py").read_text(encoding="utf-8-sig")


class _Ctx:
    def __init__(self, st):
        self.st = st

    def __enter__(self):
        return self.st

    def __exit__(self, *exc):
        return False


class RecordingSt:
    def __init__(self):
        self.calls = []
        self.session_state = {}
        self.sidebar = _Ctx(self)

    def _record(self, name, *args, **kwargs):
        def plain(value):
            if isinstance(value, go.Figure):
                return ("figure", value.to_json())
            if isinstance(value, pd.DataFrame):
                return ("frame", value.to_json(orient="split", force_ascii=False))
            return value
        self.calls.append((name, tuple(plain(a) for a in args), {k: plain(v) for k, v in kwargs.items()}))

    def columns(self, spec):
        self._record("columns", spec)
        count = spec if isinstance(spec, int) else len(spec)
        return [_Column(self, i) for i in range(count)]

    def button(self, *args, **kwargs):
        self._record("button", *args, **kwargs)
        return False

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *args, **kwargs: self._record(name, *args, **kwargs)


class _Column(_Ctx):
    def __init__(self, st, index):
        super().__init__(st)
        self.index = index

    def __enter__(self):
        self.st._record("enter_column", self.index)
        return self.st

    def metric(self, *args, **kwargs):
        self.st._record("metric", self.index, *args, **kwargs)


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 29, 20, 0, tzinfo=tz)


def _inputs(case):
    holdings = pd.DataFrame([
        {"자산명": "S&P500 코어", "티커": "379800.KS", "bucket": "core", "보유량": 10, "매입가": 15000., "현재가": 16500.,
         "원화환산": 165000., "현재비중": 30., "목표비중": 27., "비중차이": 3., "평가손익": 15000., "수익률": 0.1},
        {"자산명": "반도체 3배", "티커": "SOXL", "bucket": "satellite", "보유량": 3, "매입가": 40., "현재가": 36.57,
         "원화환산": 150000., "현재비중": 25., "목표비중": 5., "비중차이": 20., "평가손익": -10.29, "수익률": -0.0857},
        {"자산명": "빅테크", "티커": "MAGS", "bucket": "satellite", "보유량": 2, "매입가": 50., "현재가": 55.,
         "원화환산": 0., "현재비중": 0., "목표비중": 0., "비중차이": 0., "평가손익": 10., "수익률": 0.1},
    ])
    if case == "no_targets":
        holdings["목표비중"] = 0.0
    if case == "empty":
        holdings = pd.DataFrame()
    months = pd.DataFrame({"month": ["2026-09", "2026-10", "2026-11"],
                           "evaluated_value": [1000000, 1100000, 1180000],
                           "total_invested": [1000000, 1050000, 1100000],
                           "dividend": [0, 1200, 0]})
    if case in {"empty", "no_months"}:
        months = pd.DataFrame()
    return holdings, months


def _run(source, case):
    holdings, months = _inputs(case)
    st = RecordingSt()
    bench_rows = [{"month_label": m, "구분": label, "수익률_pct": v}
                  for label, values in (("내 기간수익률", [0, 5, 8]), ("S&P500", [0, 3, 4]), ("기타", [0, 1, 2]))
                  for m, v in zip(["2026-09", "2026-10", "2026-11"], values)]
    env = dict(vars(portfolio))
    env.update(vars(formatters))
    env.update(st=st, pd=pd, go=go, datetime=_FixedDatetime, KST=None,
               holdings_table=holdings, portfolio_summary={"current_asset": 1200000, "stock_value": 315000,
                                                           "cash_value": 885000, "cum_profit": 80000,
                                                           "cum_return": 7.27, "total_dividend": 1200},
               krw_cash=500000., usd_cash=200., usdkrw=1400., reserve_target_weight=10.,
               monthly_logs_df=months, get_current_blended_benchmark_spec=lambda: {},
               build_benchmark_return_df=lambda frame, spec: pd.DataFrame(bench_rows),
               report_num=formatters.report_num)
    node = _renderer(source)
    exec(compile(ast.Module(body=[node], type_ignores=[]), f"<{RENDERER}>", "exec"), env)
    env[RENDERER]()
    return st.calls


@pytest.mark.parametrize("case", ["full", "no_targets", "no_months", "empty"])
def test_renderer_output_identical_to_frozen_inline_version(case):
    before, after = _run(base_source(), case), _run(current_source(), case)
    assert after == before
    if case == "full":
        assert sum(1 for call in after if call[0] == "plotly_chart") == 5


def test_extraction_actually_shrank_the_renderer():
    assert _renderer(base_source()).end_lineno - _renderer(base_source()).lineno + 1 == 387
    node = _renderer(current_source())
    assert node.end_lineno - node.lineno + 1 < 300
