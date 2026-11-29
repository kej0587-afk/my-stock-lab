"""Generating-state interim summary: collected values only, labeled, never part of the report."""

import pandas as pd

from stock_lab_core.report_context import collect_report_context
from stock_lab_core.report_interim import STATUS_LABEL, interim_summary_markdown
from tests.test_report_close_consistency import DAY, NOW, daily, payload


def _collect(callback):
    frames = {t: daily() for t in ("^KS11", "^KQ11", "396500.KS")}
    held = [{"ticker": "396500.KS", "종목명": "한국 반도체", "current_w": 100, "qty": 1}]
    return collect_report_context(held, now=NOW, price_frames=frames, quote_data={"KR": payload(indices=True)},
                                  economic_releases=[], calendar={"events": [], "sources": []},
                                  on_prices_ready=callback)


def test_hook_receives_same_observations_as_final_context():
    seen = []
    ctx = _collect(seen.append)
    assert len(seen) == 1
    partial = seen[0]
    assert partial["prices"]["^KS11"] == ctx["prices"]["^KS11"]
    assert partial["sessions"] == ctx["sessions"]
    assert partial["quote_checked_at"] == ctx["quote_checked_at"]


def test_failing_hook_does_not_change_or_stop_collection():
    def boom(_partial):
        raise RuntimeError("render failed")
    assert _collect(boom)["prices"] == _collect(None)["prices"]


def test_interim_markdown_labels_state_and_keeps_missing_values():
    seen = []
    _collect(seen.append)
    text = interim_summary_markdown(seen[0], "2026-11-29 18:00 KST 생성 · 현재 시세와 별도")
    assert STATUS_LABEL in text and "완성본 아님" in text
    assert "이전 완료본(2026-11-29 18:00 KST 생성" in text
    assert "시세 기준시각 2026-10-29" in text
    assert f"| 코스피 | {DAY} | 99.00 | +3.12% |" in text
    # Never collected here: shown as missing, not 0 or an estimate.
    assert "| S&P500 | 미연결 | 미연결 | 미연결 |" in text
    assert "| VIX | 미연결 | 미연결 | 미연결 |" in text
    assert "| 한국 반도체 |" in text


def test_stale_change_is_withheld():
    partial = {"prices": {"^KS11": {"date": DAY, "price": 99.0, "return": None, "stale": True}},
               "sessions": {}, "quote_checked_at": None, "summary_rows": []}
    text = interim_summary_markdown(partial)
    assert f"| 코스피 | {DAY} | 99.00 | 비교 보류 |" in text
    assert "기준 거래일 미국 미확인 / 한국 미확인" in text
    assert "이전 완료본이 있으면" in text
