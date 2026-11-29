from copy import deepcopy

import pandas as pd
import pytest

from stock_lab_core.short_trend_state import reconcile_short_trend, short_trend_input_key


def current(ticker="TEST", label="상승우위", price=123):
    return pd.DataFrame([{"티커": ticker, "자산명": "고정입력", "구분": "관심", "현재비중": 0,
                          "단기전망": label, "점수": 6 if label != "데이터부족" else 0,
                          "현재가": price, "핵심근거": "고정근거"}])


def chart():
    return pd.DataFrame({"Close": [120, 123]}, index=pd.to_datetime(["2026-11-26", "2026-11-27"]))


def saved():
    return reconcile_short_trend(current(), {"TEST": chart()}, {}, input_key="same", attempted_at="t1")


def test_success_keeps_original_numbers_and_frame_and_separates_dates():
    rows, frame = current(), chart()
    result = reconcile_short_trend(rows, {"TEST": frame}, {}, input_key="same", attempted_at="t1")
    pd.testing.assert_frame_equal(result["rows"][rows.columns], rows)
    pd.testing.assert_frame_equal(result["charts"]["TEST"], frame)
    assert result["rows"].iloc[0]["일봉기준일"] == "2026-11-27"
    assert result["rows"].iloc[0]["원계산시각(KST)"] == "t1"
    assert "자료상태" not in rows


def test_repeated_failure_keeps_last_success_and_old_chart_without_retimestamping():
    previous = saved()
    original = deepcopy(previous)
    for t in ["t2", "t3"]:
        previous = reconcile_short_trend(current(label="데이터부족", price=None), {}, previous,
                                         input_key="same", attempted_at=t)
        row = previous["rows"].iloc[0]
        assert (row["현재가"], row["점수"], row["단기전망"]) == (123, 6, "상승우위")
        assert row["원계산시각(KST)"] == "t1" and row["이번계산시각(KST)"] == t
        assert "현재 아님" in row["자료상태"]
        pd.testing.assert_frame_equal(previous["charts"]["TEST"], original["charts"]["TEST"])


@pytest.mark.parametrize("key,ticker", [("different-period", "TEST"), ("different-account", "TEST"), ("same", "OTHER")])
def test_changed_scope_or_ticker_never_borrows_old_success(key, ticker):
    result = reconcile_short_trend(current(ticker, "데이터부족", None), {}, saved(), input_key=key, attempted_at="t2")
    assert result["rows"].iloc[0]["단기전망"] == "데이터부족"
    assert "이전 정상값 없음" in result["rows"].iloc[0]["자료상태"]
    assert not result["charts"]


def test_recovery_replaces_old_values_and_empty_universe_removes_old_rows():
    result = reconcile_short_trend(current(price=130), {"TEST": chart()}, saved(), input_key="same", attempted_at="t2")
    assert result["rows"].iloc[0]["현재가"] == 130
    assert result["rows"].iloc[0]["원계산시각(KST)"] == "t2"
    assert reconcile_short_trend(pd.DataFrame(), {}, result, input_key="empty", attempted_at="t3")["rows"].empty


def test_input_key_tracks_period_account_fields_and_watchlist_without_mutation():
    h = pd.DataFrame([{"티커": "TEST", "계좌": "A"}])
    w = [{"ticker": "TWO"}]
    key = short_trend_input_key(h, w, "6mo")
    assert key == short_trend_input_key(h.copy(), deepcopy(w), "6mo")
    assert key != short_trend_input_key(h, w, "3mo")
    assert key != short_trend_input_key(h.assign(계좌="B"), w, "6mo")
    assert key != short_trend_input_key(h, [], "6mo")


def test_partial_failure_keeps_matching_chart_and_csv_metadata(tmp_path):
    prior = saved()
    rows = pd.concat([current(label="데이터부족", price=None), current("OTHER", price=200)], ignore_index=True)
    result = reconcile_short_trend(rows, {"OTHER": chart()}, prior, input_key="same", attempted_at="t2")
    assert result["rows"]["현재가"].tolist() == [123, 200]
    assert result["rows"]["원계산시각(KST)"].tolist() == ["t1", "t2"]
    assert set(result["charts"]) == {"TEST", "OTHER"}
    path = tmp_path / "review.csv"
    result["rows"].to_csv(path, index=False)
    restored = pd.read_csv(path)
    assert restored["일봉기준일"].tolist() == ["2026-11-27"] * 2
    assert "현재 아님" in restored.iloc[0]["자료상태"]
    assert prior["rows"].iloc[0]["이번계산시각(KST)"] == "t1"


def test_failed_partial_frame_is_not_paired_with_old_success_numbers():
    partial = chart().iloc[:1]
    result = reconcile_short_trend(current(label="데이터부족", price=None), {"TEST": partial},
                                   saved(), input_key="same", attempted_at="t2")
    pd.testing.assert_frame_equal(result["charts"]["TEST"], chart())


class UI:
    def __init__(self): self.session_state = {}; self.messages = []; self.frames = []
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def subheader(self, *args): pass
    def caption(self, text): self.messages.append(text)
    def warning(self, text): self.messages.append(text)
    def info(self, text): self.messages.append(text)
    def markdown(self, *args, **kwargs): pass
    def metric(self, *args): pass
    def columns(self, n): return [self] * n
    def selectbox(self, name, choices, **kwargs): return choices[kwargs.get("index", 0)]
    def multiselect(self, name, choices, **kwargs): return kwargs["default"]
    def dataframe(self, frame, **kwargs): self.frames.append(frame)
    def download_button(self, *args, **kwargs): pass
    def plotly_chart(self, *args, **kwargs): pass
    def expander(self, *args, **kwargs): return self


def test_tab_rerun_failure_preserves_rows_and_new_session_starts_empty(app_module, monkeypatch):
    app = app_module
    ui = UI()
    monkeypatch.setattr(app, "st", ui)
    ready = [False]
    monkeypatch.setattr(app, "should_run_heavy_analysis", lambda *a, **kw: ready[0])
    calls = []
    def build(*args):
        calls.append(1)
        if len(calls) > 1: raise TimeoutError("fixed failure")
        return current(), {"TEST": chart()}
    monkeypatch.setattr(app, "build_short_trend_report", build)
    h, w = pd.DataFrame(), [{"ticker": "TEST", "name": "고정입력"}]
    app.render_short_trend_tab(h, w)
    assert not calls
    ready[0] = True
    app.render_short_trend_tab(h, w)
    first = ui.session_state["short_trend_last_success"]["rows"].copy()
    app.render_short_trend_tab(h, w)
    assert len(calls) == 2  # state does not extend the provider TTL or suppress refresh
    latest = ui.session_state["short_trend_last_success"]["rows"]
    assert latest.iloc[0]["현재가"] == first.iloc[0]["현재가"]
    assert latest.iloc[0]["원계산시각(KST)"] == first.iloc[0]["원계산시각(KST)"]
    assert any("과거값" in message for message in ui.messages)
    ui.session_state.clear()
    app.render_short_trend_tab(h, w)
    assert ui.session_state["short_trend_last_success"]["rows"].iloc[0]["단기전망"] == "데이터부족"


def test_provider_incomplete_tail_is_labelled_without_changing_scores():
    rows, frame = current(), chart()
    frame.attrs["daily_tail_attempt"] = {
        "status": "response", "validation": "invalid_ohlcv",
        "invalid_bar": {"date": "2026-11-20", "fields": ["Close", "Volume"]},
    }
    result = reconcile_short_trend(rows, {"TEST": frame}, {}, input_key="same", attempted_at="t1")
    pd.testing.assert_frame_equal(result["rows"][rows.columns], rows)
    assert result["rows"].iloc[0]["자료상태"] == "이력 보완 미완료 · 이전 일봉"
    assert "2026-11-20 Close/Volume" in result["rows"].iloc[0]["조회실패사유"]
    frame.attrs["daily_tail_repair"] = {"source": "Yahoo chart daily"}
    recovered = reconcile_short_trend(rows, {"TEST": frame}, {}, input_key="same", attempted_at="t2")
    assert recovered["rows"].iloc[0]["자료상태"] == "계산 완료 · 일봉 기준 확인"
