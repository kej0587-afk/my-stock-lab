from datetime import datetime, timedelta

import pytest

from stock_lab_core import kr_intraday_board as board

NOW = datetime(2026, 11, 30, 14, 30, tzinfo=board.KST)
STAMP = NOW.isoformat()


def test_industry_retains_its_own_time_and_turnover():
    data = {"items": [{"name": "업종", "changeRate": "1.3", "totalTradingValue": "205000000",
                       "updatedAt": STAMP}]}
    row, = board.parse_rows("업종 등락률", data, NOW)
    assert row["등락(%)"] == 1.3 and row["거래대금(억원)"] == 2.0
    assert row["집계 기준(KST)"] == "2026-11-30 14:30:00"


@pytest.mark.parametrize("at", [NOW - timedelta(days=3), NOW + timedelta(seconds=1),
                                 NOW.replace(hour=8), NOW.replace(tzinfo=None)])
def test_stale_future_premarket_or_naive_rankings_are_not_current(at):
    with pytest.raises(ValueError):
        board.parse_rows("업종 등락률", {"items": [{"name": "A", "changeRate": 2, "totalTradingValue": 10,
                                                  "updatedAt": at.isoformat()}]}, NOW)


def test_missing_breadth_stays_unknown_but_true_zero_survives():
    from copy import deepcopy
    raw = {}
    for m in board.MARKETS:
        raw[m] = {"itemCode": m, "meta": {"marketCode": m, "exchangeCode": "KRX", "currencyCode": "KRW"},
                  "price": {"localTradedAt": STAMP, "marketStatus": "OPEN", "currentPrice": "5000",
                            "changeRate": "1", "tradingValue": "100000000", "delayTime": 15},
                  "breadth": dict(exchangeType="KRX", upperLimitCount="0", risingCount="0",
                                  unchangedCount="100", fallingCount="5", lowerLimitCount="0")}
    original = deepcopy(raw)
    raw["KOSDAQ"].pop("breadth")
    a, b = board.parse_rows("지수·시장 폭", {"domesticIndex": raw}, NOW)
    assert a["상승"] == 0 and a["공급자 지연(분)"] == 15 and b["상승"] is None
    assert original["KOSPI"] == raw["KOSPI"]


def test_market_rank_rejects_wrong_scope_and_closed_or_old_quotes():
    stock = {"stockExchangeType": {"code": "KS", "nationCode": "KOR", "delayTime": 0}, "marketStatus": "OPEN",
             "stockName": "A", "itemCode": "000001", "closePriceRaw": "100", "fluctuationsRatio": "3",
             "accumulatedTradingValueRaw": "110000000", "localTradedAt": STAMP}
    raw = {"stockListSortType": "UP", "stockListCategoryType": "KOSPI", "marketStatus": "OPEN", "stocks": [stock]}
    assert board.parse_rows("KOSPI 상승 종목", raw, NOW)[0]["코드"] == "000001"
    with pytest.raises(ValueError):
        board.parse_rows("KOSDAQ 상승 종목", raw, NOW)
    stock["marketStatus"] = "CLOSE"
    with pytest.raises(ValueError):
        board.parse_rows("KOSPI 상승 종목", raw, NOW)



def test_partial_failure_keeps_last_source_time_and_other_sections_advance():
    saved = {}
    first = {"ok": True, "rows": [{"test": 1}], "received": "14:01"}
    second = {"ok": True, "rows": [{"test": 2}], "received": "14:02"}
    failed = {"ok": False, "rows": [], "received": "14:02", "reason": "timeout"}
    board.refresh_observations(saved, "2026-11-30", lambda *_: first)
    board.refresh_observations(saved, "2026-11-30", lambda k, _: failed if k == "업종 등락률" else second)
    assert saved["업종 등락률"] == {"last": first, "attempt": failed}
    assert saved["KOSDAQ 상승 종목"] == {"last": second, "attempt": second}
