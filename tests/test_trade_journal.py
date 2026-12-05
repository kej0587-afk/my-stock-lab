from datetime import date
from decimal import Decimal

import pytest

from stock_lab_core import trade_journal as tj

TODAY = date(2026, 12, 31)


def trade(side, day, qty, price, ref, *, ticker="SOXL", currency="USD", fee=None, fx=None,
          fx_source=None, paid_krw=None, state="타점 외", reason="단타"):
    signal = {"state": state, "source": "test"} if side == "매수" else None
    return tj.prepare_trade(side=side, account="일반", day=day, today=TODAY, ticker=ticker, name=ticker,
                            quantity=qty, price=price, currency=currency, fee=fee, fx=fx, fx_source=fx_source,
                            paid_krw=paid_krw, reference=ref, signal=signal,
                            off_signal_reason=reason if side == "매수" else "")


def test_off_signal_buy_needs_reason_but_is_not_blocked():
    with pytest.raises(ValueError, match="매수 이유"):
        trade("매수", "2026-12-01", 1, 10, "a", reason="")
    row = trade("매수", "2026-12-01", 1, 10, "a")
    assert row["signal"]["state"] == "타점 외" and row["off_signal_reason"] == "단타"
    assert trade("매수", "2026-12-01", 1, 10, "b", state="타점", reason="")["signal"]["state"] == "타점"


def test_missing_signal_is_unknown_not_signal():
    row = tj.prepare_trade(side="매수", account="일반", day="2026-12-01", today=TODAY, ticker="AMZN", name="Amazon",
                           quantity=1, price=10, currency="USD", reference="x", off_signal_reason="확인 못함")
    assert row["signal"]["state"] == "미확인"


def test_validation():
    with pytest.raises(ValueError, match="미래"):
        trade("매수", "2027-01-01", 1, 10, "a")
    with pytest.raises(ValueError, match="수량"):
        trade("매수", "2026-12-01", 0, 10, "a")
    with pytest.raises(ValueError, match="환율 출처"):
        trade("매수", "2026-12-01", 1, 10, "a", fx=1300)
    assert trade("매수", "2026-12-01", 1, 10, "a")["fx_source"] == "미확인"


def test_fifo_holding_days_and_pnl():
    rows = [trade("매수", "2026-12-01", 10, 20, "b1", fee=1, fx=1300, fx_source="실제 적용"),
            trade("매수", "2026-12-02", 10, 22, "b2", fee=1, fx=1310, fx_source="기준환율"),
            trade("매도", "2026-12-02", 15, 25, "s1", fee=1.5, fx=1320, fx_source="실제 적용")]
    closed, open_lots, unmatched = tj.match_round_trips(rows)
    assert [c["buy_date"] for c in closed] == ["2026-12-01", "2026-12-02"]
    first, second = closed
    assert first["quantity"] == 10 and first["holding_days"] == 1 and first["short_term"]
    # (25-20)*10 - buy fee 1 - sell fee share 1.0
    assert first["pnl"] == Decimal("48")
    assert first["pnl_krw"] == Decimal(25 * 1320 * 10 - 1 * 1320) - Decimal(20 * 1300 * 10 + 1 * 1300)
    assert first["fx_note"] == "실제" and second["fx_note"] == "기준환율 포함"
    assert second["quantity"] == 5 and second["holding_days"] == 0
    assert second["pnl"] == Decimal("15") - Decimal("0.5") - Decimal("0.5")
    assert open_lots[0]["quantity"] == 5 and not unmatched


def test_unknown_fx_or_fee_stays_unknown():
    rows = [trade("매수", "2026-12-01", 1, 20, "b"), trade("매도", "2026-12-10", 1, 25, "s", fee=0)]
    closed, _, _ = tj.match_round_trips(rows)
    assert closed[0]["pnl"] is None and closed[0]["pnl_krw"] is None and not closed[0]["short_term"]
    rows = [trade("매수", "2026-12-01", 1, 20, "b", fee=0), trade("매도", "2026-12-10", 1, 25, "s", fee=0)]
    closed, _, _ = tj.match_round_trips(rows)
    assert closed[0]["pnl"] == 5 and closed[0]["pnl_krw"] is None and closed[0]["fx_note"] == "미확인"


def test_paid_krw_drives_krw_value():
    rows = [trade("매수", "2026-12-01", 2, 100, "b", fee=0, paid_krw=260000),
            trade("매도", "2026-12-01", 2, 110, "s", fee=0, paid_krw=290000)]
    closed, _, _ = tj.match_round_trips(rows)
    assert closed[0]["pnl_krw"] == Decimal(30000)


def test_sell_without_buy_is_unmatched_and_cancel_removes_trade():
    buy = trade("매수", "2026-12-01", 1, 20, "b", fee=0)
    sell = trade("매도", "2026-12-02", 3, 25, "s", fee=0)
    closed, _, unmatched = tj.match_round_trips([buy, sell])
    assert len(closed) == 1 and unmatched[0]["quantity"] == "2"
    cancel = tj.cancellation(buy, "잘못 입력", today=TODAY)
    closed, _, unmatched = tj.match_round_trips([buy, sell, cancel])
    assert not closed and unmatched[0]["quantity"] == "3"
    with pytest.raises(ValueError):
        tj.cancellation(buy, " ", today=TODAY)


def test_krw_trades():
    rows = [trade("매수", "2026-12-01", 3, 30000, "b", ticker="418660.KS", currency="KRW", fee=13, state="타점", reason=""),
            trade("매도", "2026-12-20", 3, 33000, "s", ticker="418660.KS", currency="KRW", fee=15)]
    closed, _, _ = tj.match_round_trips(rows)
    assert closed[0]["pnl"] == Decimal(9000 - 28) == closed[0]["pnl_krw"] and closed[0]["fx_note"] == "원화 거래"


def test_monthly_discipline():
    rows = [trade("매수", "2026-12-01", 1, 20, "b1", ticker="AMZN", fee=0, fx=1300, fx_source="실제 적용", state="타점", reason=""),
            trade("매도", "2026-12-15", 1, 22, "s1", ticker="AMZN", fee=0, fx=1300, fx_source="실제 적용"),
            trade("매수", "2026-12-02", 1, 20, "b2", fee=0),
            trade("매도", "2026-12-02", 1, 19, "s2", fee=0),
            trade("매도", "2026-12-03", 1, 19, "s3", ticker="SOXS", fee=0)]
    s = tj.monthly_discipline(rows, "2026-12")
    assert s["buys"] == 2 and s["sells"] == 3
    assert s["buy_signal_counts"] == {"타점": 1, "타점 외": 1, "미확인": 0}
    assert s["round_trips"] == 2 and s["short_term_round_trips"] == 1 and s["unmatched_sells"] == 1
    assert s["by_buy_signal"]["타점 매수"]["pnl_krw"] == 2600
    off = s["by_buy_signal"]["타점 외 매수"]
    assert off["short_term"] == 1 and off["pnl_krw"] is None and off["pnl_krw_missing"] == 1


def test_app_signal_reads_today_amount_only():
    rows = [{"ticker": "AMZN", "executable": 120000.0, "gate_text": "허용"},
            {"ticker": "SOXL", "executable": 0.0, "gate_text": "레버리지 대기", "limit": "게이트 차단"},
            {"ticker": "QQQ", "executable": None, "limit": "승인 계획 조회 미확인"}]
    sig = lambda t, d="2026-12-05": tj.app_signal(ticker=t, trade_day=d, today="2026-12-05", monthly_rows=rows)
    assert sig("amzn")["state"] == "타점" and "120,000원" in sig("AMZN")["detail"]
    assert sig("SOXL")["state"] == "타점 외" and "레버리지 대기" in sig("SOXL")["detail"]
    assert sig("QQQ")["state"] == "미확인"
    assert sig("SOXS")["state"] == "미확인"
    assert sig("AMZN", "2026-12-04")["state"] == "미확인"


def test_history_import_is_kept_apart_from_fifo():
    h1 = tj.prepare_history({"date": "2026-11-06", "broker": "카카오페이", "name": "RAM", "sell_qty": "200",
                             "realized_krw": "-2,059,557"}, account="일반", today=TODAY, sequence=1)
    h2 = tj.prepare_history({"date": "2026-11-09", "broker": "카카오페이", "name": "RAM", "buy_qty": 100},
                            account="일반", today=TODAY, sequence=2)
    h3 = tj.prepare_history({"date": "2026-11-17", "name": "RAM", "sell_qty": 176}, account="일반", today=TODAY, sequence=3)
    assert h1["realized_krw"] == "-2059557" and h1["signal"]["state"] == "미확인"
    assert h1["trade_key"] != tj.prepare_history({"date": "2026-11-06", "broker": "카카오페이", "name": "RAM", "sell_qty": "200",
                                                  "realized_krw": "-2,059,557"}, account="일반", today=TODAY, sequence=9)["trade_key"]
    closed, open_lots, unmatched = tj.match_round_trips([h1, h2, h3])
    assert closed == open_lots == unmatched == []
    months = tj.history_by_month([h1, h2, h3, tj.cancellation(h3, "중복", today=TODAY)])
    assert months == {"2026-11": {"days": 2, "buy_lines": 1, "sell_lines": 1, "realized_krw": Decimal(-2059557), "realized_missing": 0}}
    with pytest.raises(ValueError):
        tj.prepare_history({"date": "2026-11-06", "name": "RAM"}, account="일반", today=TODAY, sequence=1)
