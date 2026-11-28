"""Current decisions select research proxies; they never become buy permission."""
from contextlib import nullcontext

import pandas as pd
import pytest


@pytest.mark.parametrize("code,leveraged,expected", [
    ("LEVERAGED_WATCH_NO_POSITION", True, []),
    ("LEVERAGED_RECOVERY_DCA_BLOCK", True, []),
    ("LEVERAGED_DCA_WAIT_PULLBACK", True, []),
    ("LEVERAGED_DCA_OVERHEAT_PASS", True, []),
    ("HARD_BLOCK_OVERWEIGHT", False, []),
    ("UNSUPPORTED", False, []),
    ("", False, []),
    ("QUALITY_RECOVERY_UNKNOWN", False, []),
    ("QUALITY_RECOVERY_WATCH", False, ["우량주 회복 후보"]),
    ("QUALITY_RECOVERY_SCOUT", False, ["우량주 회복 후보"]),
    ("HOLDING_QUALITY_RECOVERY_SCOUT", False, ["우량주 회복 후보"]),
    ("HOLDING_QUALITY_RECOVERY_CANDIDATE", False, ["우량주 회복 후보"]),
    ("S_PULLBACK_ENTRY", False, ["S급 눌림목"]),
    ("HOLDING_S_PULLBACK_ADD_REVIEW", False, ["S급 눌림목"]),
    ("HOLDING_LEADER_ADD_REVIEW", False, ["신규대장 후보"]),
    ("NEW_ENTRY_LEADER", False, ["신규대장 후보"]),
    ("BREAKOUT_52W_ENTRY", False, ["52주 신고가 돌파"]),
    ("LEVERAGED_DCA_CONDITIONAL", True, ["레버리지 DCA 조건부"]),
    ("LEVERAGED_RECOVERY_DCA_CONDITIONAL", True, ["레버리지 DCA 조건부"]),
    ("LEVERAGED_DCA_CONDITIONAL", False, []),
    ("STRUCTURE_DAMAGE_NO_ENTRY", False, ["구조훼손 경고"]),
    ("PRICE_DRAWDOWN_HOLDING_CHECK", False, ["구조훼손 경고"]),
    ("SINGLE_DAY_BREAKDOWN_NO_ENTRY", False, ["구조훼손 경고"]),
    ("DRAWDOWN_20_HOLDING_CAUSE_CHECK", False, ["구조훼손 경고"]),
])
def test_code_controls_proxy_despite_conflicting_or_negated_text(app_module, code, leveraged, expected):
    # All old trigger words appear, including negations. None can override code.
    wording = "52주 신고가 아님 / 우량주 회복 후보 아님 / 레버리지 회복 전 DCA 보류"
    assert app_module.infer_signal_backtest_types_from_decision(
        code, wording, "S급 눌림·대장주 불뿜 대기", "추세방어·급락방어 아님",
        is_leveraged_product=leveraged,
    ) == expected


class ValidationUI:
    def __init__(self):
        self.session_state = {}
        self.captions = []
        self.click = False
        self.defaults = []

    def caption(self, text):
        self.captions.append(text)

    info = caption

    def columns(self, widths):
        return [nullcontext() for _ in widths]

    def multiselect(self, label, options, default, key):
        self.defaults.append(default)
        return self.session_state.setdefault(key, list(default))

    def selectbox(self, label, options, index, **kwargs):
        return options[index]

    def slider(self, label, low, high, value, **kwargs):
        return value

    def button(self, *args, **kwargs):
        return self.click

    def spinner(self, *args):
        return nullcontext()


@pytest.fixture
def controls(app_module, monkeypatch):
    ui = ValidationUI()
    calls = []
    monkeypatch.setattr(app_module, "st", ui)
    monkeypatch.setattr(app_module, "is_leveraged_or_inverse_product", lambda *args: args[1] == "SOXL")

    def summary(*args, **kwargs):
        calls.append((args, kwargs))
        return pd.DataFrame(), pd.DataFrame(), []

    monkeypatch.setattr(app_module, "build_signal_validation_summary", summary)

    def render(code="LEVERAGED_WATCH_NO_POSITION", ticker="SOXL"):
        app_module.render_signal_validation_controls(
            name=ticker, ticker=ticker, asset_class="us_etf", decision_code=code,
            decision_label="고정 판정", key_prefix="fixed",
        )

    return ui, calls, render


def test_unsupported_has_no_default_and_no_automatic_query(controls):
    ui, calls, render = controls
    render()
    assert ui.defaults == [[]]
    ui.click = True
    render()
    assert calls == []
    assert "검증할 신호를 1개 이상 선택하세요." in ui.captions


def test_manual_selection_survives_same_context_and_runs_only_on_request(controls):
    ui, calls, render = controls
    render()
    ui.session_state["fixed_signals"] = ["52주 신고가 돌파"]
    render()
    assert calls == []
    ui.click = True
    render()
    assert calls[0][0][3] == ["52주 신고가 돌파"]


def test_changed_decision_resets_previous_selection_and_result(controls):
    ui, calls, render = controls
    render("LEVERAGED_DCA_CONDITIONAL")
    ui.click = True
    render("LEVERAGED_DCA_CONDITIONAL")
    assert len(calls) == 1
    ui.click = False
    render("LEVERAGED_RECOVERY_DCA_BLOCK")
    assert ui.session_state["fixed_signals"] == []
    assert ui.session_state["fixed_ready"] is False
    assert len(calls) == 1


def test_changed_ticker_resets_and_supported_proxy_is_explicit(controls):
    ui, calls, render = controls
    render()
    ui.session_state["fixed_signals"] = ["新"]
    ui.session_state["fixed_ready"] = True
    render("QUALITY_RECOVERY_WATCH", "GOOGL")
    assert ui.session_state["fixed_signals"] == ["우량주 회복 후보"]
    assert ui.session_state["fixed_ready"] is False
    assert calls == []
    assert any("원판정 전체 재현을 뜻하지 않습니다" in text for text in ui.captions)
