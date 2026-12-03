"""Read-only KIS OHLCV probe. Never merges into Yahoo bars or decisions."""

import json
import math
import urllib.error
import urllib.parse
import urllib.request

import pandas as pd


def parse_bars(payload, ticker, exchange, now):
    result = {"status": "invalid_response", "rows": [], "rejected": 0}
    if not isinstance(payload, dict) or str(payload.get("rt_cd")) != "0":
        return result
    meta = payload.get("output1") or {}
    if isinstance(meta, list):
        meta = meta[0] if len(meta) == 1 else {}
    symbol = str(meta.get("rsym", "")) if isinstance(meta, dict) else ""
    if symbol not in {ticker, exchange + ticker, "D" + exchange + ticker}:
        return dict(result, status="symbol_unverified")
    raw_rows = payload.get("output2")
    if not isinstance(raw_rows, list):
        return result
    seen = set()
    for raw in raw_rows[:120]:
        try:
            at = pd.to_datetime(str(raw["xymd"]) + str(raw["xhms"]), format="%Y%m%d%H%M%S").tz_localize("America/New_York")
            if at > pd.Timestamp(now) or at in seen:
                raise ValueError("future_or_duplicate")
            if raw.get("kymd") and raw.get("khms"):
                kr = pd.to_datetime(str(raw["kymd"]) + str(raw["khms"]), format="%Y%m%d%H%M%S").tz_localize("Asia/Seoul")
                if kr != at:
                    raise ValueError("clock_mismatch")
            o, h, l, c = [float(str(raw[k]).replace(",", "")) for k in ("open", "high", "low", "last")]
            value = raw.get("evol")
            v = None if value is None or not str(value).strip() else float(str(value).replace(",", ""))
            if not all(math.isfinite(n) for n in (o,h,l,c)) or not 0 < l <= min(o,c) <= max(o,c) <= h or (v is not None and (not math.isfinite(v) or v < 0)):
                raise ValueError("invalid_bar")
            seen.add(at)
            result["rows"].append({"봉 시각(KST)": at.tz_convert("Asia/Seoul").isoformat(),
                                   "봉 시각(ET)": at.isoformat(), "Open": o, "High": h, "Low": l,
                                   "Close": c, "Volume": v})
        except (KeyError, TypeError, ValueError, OverflowError):
            result["rejected"] += 1
    result["rows"].sort(key=lambda r: r["봉 시각(KST)"])
    result["status"] = "received" if result["rows"] else "no_verified_bars"
    if result["rows"]:
        result["last_bar_age_minutes"] = (pd.Timestamp(now) - pd.Timestamp(result["rows"][-1]["봉 시각(KST)"])).total_seconds() / 60
    return result


def probe(ticker, exchange, minutes=5):
    """One bounded quote request; existing token cache, no orders, no pagination."""
    from stock_lab_core import prices
    ticker = str(ticker).strip().upper()
    if not ticker or not all(c.isalnum() or c in '.-' for c in ticker) or exchange not in {"NAS", "NYS", "AMS"} or minutes not in {0,1,5,30,60}:
        return {"status": "invalid_input", "rows": []}
    key, secret = prices._kis_credentials()
    if not key or not secret:
        return {"status": "credentials_missing", "rows": []}
    if prices._kis_base_url() != "https://openapi.koreainvestment.com:9443":
        return {"status": "production_quote_endpoint_required", "rows": []}
    token = prices._kis_access_token()
    if not token:
        return {"status": "token_unavailable", "rows": []}
    params = dict(AUTH="", EXCD=exchange, SYMB=ticker, NMIN=str(minutes), PINC="1", NEXT="", NREC="120", FILL="", KEYB="")
    endpoint, tr_id = "inquire-time-itemchartprice", "HHDFS76950200"
    if minutes == 0:
        endpoint, tr_id = "dailyprice", "HHDFS76240000"
        params = dict(AUTH="", EXCD=exchange, SYMB=ticker, GUBN="0", BYMD="", MODP="1")
    url = prices._kis_base_url() + "/uapi/overseas-price/v1/quotations/" + endpoint + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"authorization": "Bearer " + token, "appkey": key,
        "appsecret": secret, "tr_id": tr_id, "custtype": "P", "Content-Type": "application/json; charset=utf-8"})
    now = pd.Timestamp.now(tz="UTC")
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read())
        parser = parse_daily if minutes == 0 else parse_bars
        result = parser(payload, ticker, exchange, pd.Timestamp.now(tz="UTC"))
    except urllib.error.HTTPError as exc:
        result = {"status": "http_" + str(exc.code), "rows": []}
    except (urllib.error.URLError, TimeoutError, ValueError):
        result = {"status": "request_failed", "rows": []}
    return dict(result, ticker=ticker, exchange=exchange, interval_minutes=minutes,
                requested_at=now.isoformat(), source="한국투자증권 해외주식기간별시세" if minutes == 0 else "한국투자증권 해외주식분봉조회",
                coverage="공급처 일봉·수정주가 요청·시간외 반영 가능·정규장 종가 보장 안 됨" if minutes == 0 else "시간외 포함·거래량 집계 범위 미확인")


def parse_daily(payload, ticker, exchange, now):
    """Daily date is not a trade timestamp. Reuse OHLCV/symbol validation only."""
    if not isinstance(payload, dict) or not isinstance(payload.get("output2"), list):
        return {"status": "invalid_response", "rows": [], "rejected": 0}
    adapted = dict(payload, output2=[dict(xymd=row.get("xymd"), xhms="000000",
        open=row.get("open"), high=row.get("high"), low=row.get("low"),
        last=row.get("clos"), evol=row.get("tvol")) for row in payload["output2"][:100] if isinstance(row, dict)])
    result = parse_bars(adapted, ticker, exchange, now)
    result.pop("last_bar_age_minutes", None)
    for row in result["rows"]:
        row["기준일(ET)"] = row.pop("봉 시각(ET)")[:10]
        row.pop("봉 시각(KST)")
    return result


def render_probe(st, ticker, key):
    import streamlit as streamlit

    with st.expander("한국투자 분봉 연결 확인 · 읽기 전용"):
        st.caption("현재 차트·투자판정에 합치지 않고 실제 봉·거래량·시각을 대조합니다. 거래량 집계 범위와 시세 지연은 확인 전입니다.")
        exchange = st.selectbox("한국투자 거래소", ("NAS", "NYS", "AMS"), key=key+"_kis_exchange")
        if st.button("한국투자 5분봉 확인", key=key+"_kis_probe"):
            streamlit.session_state[key+"_kis_result"] = probe(ticker, exchange)
        result = streamlit.session_state.get(key+"_kis_result")
        if result:
            st.write({k:v for k,v in result.items() if k != "rows"})
            if result.get("rows"):
                st.dataframe(pd.DataFrame(result["rows"]), hide_index=True, width="stretch")
            st.download_button("한국투자 조회 결과 JSON", json.dumps(result, ensure_ascii=False, indent=2),
                               file_name=f"kis_probe_{ticker}.json", mime="application/json", key=key+"_kis_download")


from stock_lab_core.report_build import register_loaded_source
register_loaded_source(__name__, __file__)
