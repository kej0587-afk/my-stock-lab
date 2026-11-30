"""On-demand KRX observations. No portfolio inputs, daily-bar writes or trading decisions."""
from datetime import datetime
from math import isfinite

import pandas as pd
import requests
import streamlit as st

from stock_lab_core.public_market_data import INDICATORS_URL, KST, MARKETS, _get_json, parse_indicators
from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.report_exchange_clock import exchange_clock, session_on_date
from stock_lab_core.result_cache import cache_result

register_loaded_source(__name__, __file__)
INDUSTRIES = "https://stock.naver.com/api/stockSecurity/rankings/v2/domestic/industries"
GAINERS = "https://m.stock.naver.com/api/stocks/up/"
SOURCES = {
    "지수·시장 폭": (INDICATORS_URL, {"domesticIndexCodes": "KOSPI,KOSDAQ", "includeBreadth": "true"}),
    "업종 등락률": (INDUSTRIES, {"sortType": "changeRate", "sortDirection": "desc", "period": "daily", "size": 100}),
    **{market + " 상승 종목": (GAINERS + market, {"page": 1, "pageSize": 5}) for market in MARKETS},
}


def number(value):
    n = float(value)
    if not isfinite(n):
        raise ValueError("invalid price field")
    return n


def parse_rows(group, payload, received):
    session = session_on_date("KR", received.date())

    def observed(value):
        at = datetime.fromisoformat(value)
        if (at.tzinfo is None or not session.get("trading_day")
                or not session["open"] <= at <= min(received, session["close"])):
            raise ValueError("outside completed observation window")
        return at.astimezone(KST).strftime("%Y-%m-%d %H:%M:%S")

    if group == "지수·시장 폭":
        breadth = parse_indicators(payload, received.date(), received)["breadth"]
        rows = []
        for market in MARKETS:
            item = payload["domesticIndex"][market]
            meta, price = item["meta"], item["price"]
            if (item["itemCode"] != market or meta["exchangeCode"] != "KRX" or meta["currencyCode"] != "KRW"
                    or meta["marketCode"] != market or price["marketStatus"] != "OPEN"):
                raise ValueError("시장·정규장 확인 불가")
            value, turnover = number(price["currentPrice"]), number(price["tradingValue"])
            if value <= 0 or turnover < 0:
                raise ValueError("invalid index data")
            counts = breadth[market].get("counts") or {}
            rows.append({"시장": market, "지수": value, "등락(%)": number(price["changeRate"]),
                         "거래대금(억원)": round(turnover / 1e8, 1), "상승": counts.get("risingCount"),
                         "하락": counts.get("fallingCount"), "상한": counts.get("upperLimitCount"),
                         "하한": counts.get("lowerLimitCount"), "보합": counts.get("unchangedCount"),
                         "시세 기준(KST)": observed(price["localTradedAt"]), "공급자 지연(분)": price.get("delayTime")})
        return rows
    if group == "업종 등락률":
        return [{"업종": item["name"], "등락(%)": number(item["changeRate"]),
                 "거래대금(억원)": round(number(item["totalTradingValue"]) / 1e8, 1),
                 "집계 기준(KST)": observed(item["updatedAt"])} for item in payload["items"]]
    market = group.split()[0]
    if (payload["stockListSortType"] != "UP" or payload["stockListCategoryType"] != market
            or payload["marketStatus"] != "OPEN"):
        raise ValueError("상승 순위 기준 미확인")
    rows = []
    for item in payload["stocks"]:
        exchange = item["stockExchangeType"]
        if (exchange["code"] != {"KOSPI": "KS", "KOSDAQ": "KQ"}[market] or exchange["nationCode"] != "KOR"
                or item["marketStatus"] != "OPEN" or number(item["closePriceRaw"]) <= 0):
            raise ValueError("regular quote not available")
        rows.append({"종목": item["stockName"], "코드": item["itemCode"], "현재가(원)": number(item["closePriceRaw"]),
                     "등락(%)": number(item["fluctuationsRatio"]), "거래대금(억원)": round(number(item["accumulatedTradingValueRaw"]) / 1e8, 1),
                     "시세 기준(KST)": observed(item["localTradedAt"]), "공급자 지연(분)": exchange.get("delayTime")})
    return rows


@cache_result(ttl=60, failure_ttl=15)
def load_section(group, day):
    url, params = SOURCES[group]
    with requests.Session() as client:
        client.trust_env = False
        payload, failure, _ = _get_json(client.get, url, params)
    received = datetime.now(KST)
    rows = []
    if not failure and received.date().isoformat() == day:
        try:
            rows = parse_rows(group, payload, received)
        except (KeyError, TypeError, ValueError, OverflowError):
            failure = "시세 기준·필드 확인 불가"
    return {"ok": bool(rows), "rows": rows, "received": received.strftime("%Y-%m-%d %H:%M:%S KST"),
            "reason": failure or ("자료 없음" if not rows else "")}


def refresh_observations(saved, day, loader=load_section):
    for group in SOURCES:
        current = loader(group, day)
        previous = saved.get(group, {}).get("last")
        saved[group] = {"last": current if current["ok"] else previous, "attempt": current}


@st.fragment
def render_kr_intraday_board():
    now = datetime.now(KST)
    active = exchange_clock("KR", now)["phase"] == "intraday"
    with st.expander("한국 장중 현황 · KRX", expanded=active):
        st.caption("네이버페이 증권 · 정규장 관측 · 등락률은 전일 종가 대비. 버튼을 누르면 항목별 최근 60초 수신본을 재사용하거나 새로 조회합니다.")
        refresh = st.button("장중 현황 갱신", key="kr_intraday_board_refresh", disabled=not active)
        saved = st.session_state.setdefault("kr_intraday_observations", {})
        if refresh:
            refresh_observations(saved, now.date().isoformat())
        if not active:
            st.caption("한국 정규장 장중 조회 시간이 아닙니다.")
        if not saved:
            st.caption("이번 세션에서 수신한 장중 자료가 없습니다.")
            return
        for group, entry in saved.items():
            last, attempt = entry["last"], entry["attempt"]
            st.markdown(f"**{group}**")
            if not attempt["ok"]:
                st.warning(f"미갱신 · {attempt['received']} · {attempt['reason']}")
            if last:
                label = "최근 수신" if active and attempt["ok"] else "이전 자료 수신"
                st.caption(f"{label} {last['received']}")
                if group == "지수·시장 폭" and any(row["상승"] is None for row in last["rows"]):
                    st.caption("시장 폭 일부 미수신 · 해당 시장의 등락 종목 수 미확인")
                st.dataframe(pd.DataFrame(last["rows"]), hide_index=True, width="stretch", height="auto" if len(last["rows"]) <= 5 else 250)
        st.caption("상승·하락·상하한은 공급자 개별 집계입니다. 시장 폭의 독립 시각과 업종 집계의 지연 시간은 미제공입니다. 표시된 수신시각과 원자료 기준시각을 함께 확인하세요.")

