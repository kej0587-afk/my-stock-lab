"""Check existing ledger prices against privately supplied regular-session evidence.

Each <six-digit code>.json is a locally captured, source-attributed set of
regular Naver closes. No provider request, substitution, or ledger write here.
"""
import json
import os
from pathlib import Path

import pandas as pd


def evidence_root():
    root = os.environ.get("STOCK_LAB_KR_CLOSE_EVIDENCE_DIR")
    if not root:
        raise ValueError("미확인 · 국내 정규장 종가 대조 자료 없음")
    return Path(root)


def verify_ledger_closes(code, frame, cutoff, lookback, as_of):
    new_dates = frame.index[frame.index > cutoff]
    if new_dates.empty:
        return
    path = evidence_root() / (code + ".json")
    try:
        evidence = json.loads(path.read_text(encoding="utf-8"))
        expected_url = f"https://stock.naver.com/api/stockSecurity/items/v2/domestic/{code}/daily-prices/paged"
        if evidence["source_url"] != expected_url or evidence["code"] != code:
            raise ValueError("종목 또는 출처 불일치")
        captured = pd.Timestamp(evidence["received_at"])
        if pd.isna(captured) or captured.tzinfo is None or captured > pd.Timestamp(as_of):
            raise ValueError("수신시각 미확인 또는 점검시각 이후")
        # Only accept completed sessions obtained after the target day's close.
        from mock_stock_ledgers import completed_sessions
        if new_dates[-1] not in completed_sessions("kr", new_dates[-1], captured):
            raise ValueError("마지막 완료 거래일 이후의 수신 증거 없음")
        used = frame.loc[:cutoff].tail(lookback).index.append(new_dates)
        regular = {}
        for row in evidence["items"]:
            day = pd.Timestamp(row["tradingDateKst"])
            if day not in used:
                continue
            if day in regular:
                raise ValueError("거래일 중복")
            close = int(row["regularMarketClosingPrice"])
            if close <= 0 or close - int(row["basePrice"]) != int(row["regularMarketChangePrice"]):
                raise ValueError("정규장 가격 또는 전일대비 불일치")
            regular[day] = close
        # An unresolved venue/source disagreement can never become a zero signal.
        disputed = {pd.Timestamp(day) for day in evidence.get("disputed_dates", [])}
        for day in used:
            if day in disputed or regular.get(day) != frame.at[day, "Close"]:
                raise ValueError(f"{day.date()} 정규장 종가 누락·불일치")
        # Entry fills and exits also use OHLC. Compare forward bars without replacing them.
        venue = evidence["krx_daily"]
        if (venue["market"], venue["period"], venue["adjustment"], venue["code"]) != ("J", "D", "1", code):
            raise ValueError("KRX 원주가 일봉 근거 불일치")
        fields = {"Open": "stck_oprc", "High": "stck_hgpr", "Low": "stck_lwpr",
                  "Close": "stck_clpr", "Volume": "acml_vol"}
        for day in new_dates:
            bar = venue["bars"][day.strftime("%Y%m%d")]
            if any(frame.at[day, col] != int(bar[field]) for col, field in fields.items()):
                raise ValueError(f"{day.date()} KRX 정규장 OHLCV 불일치")
    except OSError as exc:
        raise ValueError(f"미확인 · {code} 정규장 종가 대조 파일 미수신") from exc
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        raise ValueError(f"미확인 · {code} 정규장 종가 검증 실패 ({exc})") from exc

