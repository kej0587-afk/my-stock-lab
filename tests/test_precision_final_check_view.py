"""The final-check caption cannot obscure an already computed account block."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from stock_lab_core.precision_final_check_view import render_final_check_heading


def test_overnight_price_and_regular_close_keep_the_selected_basis():
    from stock_lab_core.precision_final_check_view import leverage_return_basis
    values = dict(day_ret=-.1479157, day_ret_label="정규장 전일등락", regular_day_ret=-.1479157,
                  live_ref_ret=-.0904798, leveraged_drop_ret=-.1479157)
    before = deepcopy(values)
    display = leverage_return_basis(values)
    assert display["일간 판정 선택값"] == "-14.79% (정규장 전일등락)"
    assert display["레버리지 급락 위험 기준"] == "-14.79%"
    assert display["최신가 / 직전 종가"] == "-9.05%"
    assert values == before
    assert leverage_return_basis({})["최신가 / 직전 종가"] == "미확인"


@pytest.mark.parametrize("gate,label,allowed", [
    ("방어우선", "조건부 DCA 대기", False),
    ("방어우선", "매수 금지", False),
    ("대기/관찰", "분할 가능", False),
    ("실행가능", "분할 가능", True),
])
def test_final_header_keeps_raw_result_and_prioritizes_restriction(gate, label, allowed):
    markdowns, metrics = [], []
    ui = SimpleNamespace(
        markdown=lambda value, **kw: markdowns.append(value), caption=lambda value: None,
        columns=lambda n: [SimpleNamespace(metric=lambda *args: metrics.append(args)) for _ in range(n)],
    )
    summary = dict(final_label=label, final_color="#abc", action="원래 개별 점검 해석",
                   execution_allowed=allowed, pass_count=4, caution_count=5,
                   block_count=0 if allowed else 3, core_missing_ids=[])
    workflow = {"게이트상태": gate, "게이트근거": "목표비중/비중초과 우선"}
    original = deepcopy(summary), deepcopy(workflow)
    display = render_final_check_heading(ui, "RAM", summary, workflow)
    assert metrics[0] == ("최종 실행", label if allowed else "매수 금지")
    assert display["최종 실행"] == metrics[0][1]
    assert display["개별 점검"] == label
    if not allowed:
        assert "현재 실행: 매수 금지" in markdowns[0] and "독립 차단 3건" in markdowns[0]
        assert "목표비중/비중초과 우선" in markdowns[0]
        assert "실행 제한 우선" in markdowns[1]
    assert (summary["action"] in markdowns[-1]) == allowed
    assert (summary, workflow) == original
