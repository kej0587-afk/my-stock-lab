from stock_lab_core.precision_market_context import _score_differences


def test_score_differences_lists_conflicts_only():
    out = _score_differences({"AMZN": 4, "OKTA": 2}, {"AMZN": 3, "XLV": 0})
    assert out == "AMZN 저장 4→현재 3, XLV 저장 없음→현재 0"


def test_score_differences_when_only_saved_has_entries():
    assert _score_differences({"AMZN": 4}, {}) == "현재 세션 항목 충돌 없음(저장본에만 있는 항목)"


def test_score_differences_truncates():
    saved = {f"T{i}": 1 for i in range(9)}
    current = {f"T{i}": 2 for i in range(9)}
    assert _score_differences(saved, current).endswith(" 외 3건")
