"""Personal observations reused in Stock Lab views, held only in this owner's session."""
import pandas as pd
import streamlit as st

from stock_lab_core.security_master import security_record
from stock_lab_core.public_market_data import read_index_investor_observations
from stock_lab_core.toss_chart import render_candles
from stock_lab_core.toss_market import TossError, now
from stock_lab_core.toss_observations import CYBER, FUNDS, complete_us_day, flow_rows, issuer_articles, relative_rows, session_at
from stock_lab_core.toss_panel import allowed, connection, pc_enabled

NAMES = {"rank": "산업 순위", "members": "구성 기업", "etfs": "관련 ETF", "sector": "산업", "index_flow": "시장 수급",
         "stock_flow": "종목 수급", "program": "프로그램", "candles": "시세 봉", "trades": "최근 체결", "calendar": "거래시간"}


def _store(mode, owner):
    if not pc_enabled() or not allowed(mode, owner):
        return None
    probe = st.session_state.get("toss_probe", {})
    if probe.get("owner") != owner or not probe.get("price") or probe.get("error"):
        return None
    state = st.session_state.get("_private_toss")
    if not state or state["owner"] != owner:
        state = {"owner": owner, "results": {}, "errors": {}}
        st.session_state["_private_toss"] = state
    return state


def _fetch(state, client, key, operation, **params):
    try:
        value, audit = client.read(operation, **params)
        state["results"][key] = (value, audit["at"])
        state["errors"].pop(key, None)
    except TossError as err:
        state["errors"][key] = str(err)


def _value(state, key, field=None):
    pair = state["results"].get(key)
    if not pair:
        return None
    data = pair[0]
    return data.get(field) if field and isinstance(data, dict) else data


def _stamp(state, key):
    if key in state["errors"]:
        st.warning("미갱신 · " + state["errors"][key])
    value = state["results"].get(key)
    if value:
        st.caption(f"토스 {NAMES.get(key[0], key[0])} · 마지막 정상 조회 {value[1]}")


def _sector(state, client, get_snapshot, jump):
    country = st.selectbox("산업 시장", ("US", "KR"))
    period = st.selectbox("산업 순위 기간", ("1d", "1w", "1mo", "3mo", "6mo", "1y"))
    rank_key = ("rank", country, period)
    if st.button("강세 산업 순위 조회"):
        _fetch(state, client, rank_key, "rank", marketCountry=country, type="TOP_GAINERS", duration=period)
    _stamp(state, rank_key)
    ranks = _value(state, rank_key, "rankings") or []
    if ranks:
        st.dataframe([{"순위": r["rank"], "산업": r["name"], "수익률(%)": float(r["changeRate"])*100,
                      "거래대금": r.get("tradingAmount"), "시가총액": r.get("marketCapitalization"),
                      "통화": r.get("currency")} for r in ranks], hide_index=True)
    elif rank_key in state["results"]:
        st.caption("해당 시장·기간 순위에 포함된 산업 없음")
    names = {str(r["sectorId"]): r["name"] for r in ranks}
    names.setdefault("401", "보안")
    sector = st.selectbox("관찰 산업", list(names), index=list(names).index("401"), format_func=names.get)
    def key(kind):
        return kind, country, sector
    if st.button("산업 수익률·구성 기업·관련 ETF 조회"):
        for kind in ("sector", "members", "etfs"):
            _fetch(state, client, key(kind), kind, path_args={"sector": sector}, marketCountry=country)
    for kind in ("sector", "members", "etfs"):
        _stamp(state, key(kind))
    detail = _value(state, key("sector")) or {}
    if detail:
        st.caption(f"토스 산업 {detail.get('name')} · 분류 ID {sector} · 상위 ID {detail.get('parentSectorId') or '없음'}")
        st.dataframe([{"토스 기간": r["duration"], "산업 등락률(%)": float(r["changeRate"])*100 if r.get("changeRate") is not None else None}
                      for r in (detail.get("performance") or {}).get("changeRates", [])], hide_index=True)
    members = _value(state, key("members"), "stocks") or []
    funds = _value(state, key("etfs"), "etfs") or []
    choices = list(dict.fromkeys(r["symbol"] for r in members + funds))
    if not choices:
        return
    selected = st.selectbox("구성 종목", choices, index=choices.index("OKTA") if "OKTA" in choices else 0)
    if sector == "401" and country == "US":
        # CIBR is explicitly mapped in Stock Lab. Do not promote the ETF to an industry index.
        snap = get_snapshot() or {}
        f = snap.get("flow_df")
        if isinstance(f, pd.DataFrame) and "ticker" in f:
            rows = f[f["ticker"] == "CIBR"]
            cols = [c for c in ("ticker", "섹터", "5일수익률", "1개월수익률", "3개월수익률", "돈흐름점수") if c in f]
            if not rows.empty:
                st.write("Stock Lab 기존 돈흐름 · CIBR ETF 대용 기준")
                st.dataframe(rows[cols], hide_index=True)
        st.caption("5·20·63거래일 기업·ETF 비교는 SPY와 같은 날짜의 토스 수정 일봉을 사용합니다. 토스 산업 순위는 공급처가 제공하는 거래일 기간 수익률입니다.")
        hist_symbols = [s for s in (*CYBER, *FUNDS) if s in choices]
        cal_key = ("calendar", "rs")
        if st.button("구성 종목 5·20·63일 비교"):
            _fetch(state, client, cal_key, "calendar", path_args={"country": "US"}, date=now()[:10])
            for sym in ["SPY", *hist_symbols]:
                _fetch(state, client, ("history", sym), "candles", symbol=sym, interval="1d", count=75, adjusted="true")
            calendar = _value(state, cal_key)
            as_of = complete_us_day(calendar, state["results"][cal_key][1]) if calendar else None
            histories = {s: _value(state, ("history", s), "candles") for s in ("SPY", *hist_symbols)}
            state["relative"] = relative_rows({k: v for k, v in histories.items() if v}, as_of)
        for k in [cal_key, *(("history", s) for s in ("SPY", *hist_symbols))]:
            if k in state["errors"]:
                _stamp(state, k)
        if state.get("relative"):
            st.dataframe(state["relative"], hide_index=True)
    st.write(f"구성 기업 {len(members)}곳 · 토스 시가총액 순")
    st.dataframe([{"종목": r["symbol"], "기업": r["name"], "시가총액": r.get("marketCapitalization"),
                   "거래대금": r.get("tradingAmount"), "누적 거래량(주)": r.get("volume"), "금액 통화": r.get("currency")}
                  for r in members], hide_index=True)
    st.write(f"관련 ETF {len(funds)}개")
    st.caption(" · ".join(r["symbol"] for r in funds) or "목록 미수신")
    if country == "US":
        record = security_record(selected)
        st.caption(f"Stock Lab {selected} · 기본 업종 {record.get('sector') or '미연결'} · 비교지수 {record.get('benchmark') or '미연결'}"
                   f" · 등록 테마 {', '.join('/'.join(pair) for pair in record.get('themes', ())) or '미연결'}")
        if st.button(f"{selected} 정밀관측소 열기") and jump(selected):
            st.session_state["_pending_main_page_nav"] = "precision"
            st.rerun()
    articles = issuer_articles(st.session_state.get("today_action_news_rows", []), [r["symbol"] for r in members])
    if country == "US" and selected in {r["symbol"] for r in members} and st.button("선택 기업의 기존 뉴스·공시 확인"):
        from datetime import datetime
        from stock_lab_core.earnings_filing_sources import collect_filing_earnings
        from stock_lab_core.toss_market import KST
        filings = collect_filing_earnings([selected], datetime.now(KST), dart_api_key="")
        state["results"][("filing", selected)] = (filings, now())
        from stock_lab_core.news import get_ticker_news
        name = next(r["name"] for r in members if r["symbol"] == selected)
        original, _logs = get_ticker_news(selected, name)
        state["results"][("issuer", selected)] = ([a for a in original if a.get("category") == "종목 직접"], now())
    filings = _value(state, ("filing", selected)) or {}
    if filings:
        if filings.get("events"):
            st.write("공식 실적 공시")
            st.dataframe([{"기업": selected, "공시": (e.get("official_discovery") or {}).get("title") or e.get("status"),
                           "회계기간": e.get("fiscal_period"), "공시 접수": (e.get("official_discovery") or {}).get("accepted_at"),
                           "실적 발표일": e.get("date"), "원문": e.get("source_url")} for e in filings["events"]], hide_index=True)
        else:
            reasons = sorted({str(r.get("reason")) for r in filings.get("sources", []) if r.get("reason")})
            st.caption("공식 실적 공시 미확인" + (" · " + ", ".join(reasons) if reasons else ""))
    extra = _value(state, ("issuer", selected)) or []
    if extra:
        st.caption(f"{selected} · 기존 종목 뉴스 경로 조회 {state['results'][('issuer', selected)][1]} · 기사 발행일과 가격 기준일은 개별 기록 기준")
        st.dataframe([{"기사": a.get("title"), "출처": a.get("publisher") or a.get("source"),
                       "발행일": a.get("published") or a.get("providerPublishTime"), "사건일": a.get("event_date"),
                       "원문": a.get("link")} for a in extra if a.get("title")], hide_index=True)
    if articles:
        st.write("기존 시황에서 기업이 연결된 보도")
        st.dataframe(articles, hide_index=True)
    else:
        st.caption("현재 시황 자료에서 해당 기업에 연결된 기사·실적 발표 미확인")


def _flow(state, client):
    scope = st.selectbox("수급 범위", ("KOSPI", "KOSDAQ", "005930", "000660"))
    index = scope in ("KOSPI", "KOSDAQ")
    kind = "index_flow" if index else "stock_flow"
    key = (kind, scope)
    if st.button("토스 투자자 수급 조회"):
        if index:
            _fetch(state, client, key, kind, path_args={"index": scope}, interval="1d", count=3)
        else:
            _fetch(state, client, key, kind, path_args={"symbol": scope}, count=3)
            _fetch(state, client, ("program", scope), "program", path_args={"symbol": scope}, count=3)
    _stamp(state, key)
    rows = _value(state, key, "records") or []
    if rows:
        st.caption("시장 전체 KRX · 원 · 등록/미등록 외국인 포함" if index else
                   "개별 종목 KRX+NXT · 주 · 등록외국인 · 당일 개인·기관 세부 미제공 가능")
        st.caption("당일 기록은 잠정입니다. 빈 수치는 미확인입니다.")
        st.dataframe([v for r in rows for v in flow_rows(r, scope)], hide_index=True)
        if index:
            if st.button("네이버 KRX와 같은 일자 대조"):
                state["naver"] = read_index_investor_observations()
            if "naver" in state:
                evidence, at, failure = state["naver"]
                day = rows[0].get("date")
                observations = evidence.get(scope, {})
                st.caption(f"토스 갱신 {rows[0].get('updatedAt', '미제공')} · 네이버 조회 {at} · KRX 잠정 순매수 원")
                comparison = []
                for r, investor in zip(flow_rows(rows[0], scope), ("foreign", "institution", "individual")):
                    obs = observations.get(investor, {})
                    matched = not failure and obs.get("asof") == day and obs.get("raw_unit") == "KRW" and obs.get("status") == "available"
                    comparison.append({"투자자": r["구분"], "거래일": day, "토스(원)": r["순매수"],
                                       "네이버(원)": obs.get("raw_value") if matched else None})
                st.dataframe(comparison, hide_index=True)
    if not index:
        k = ("program", scope)
        _stamp(state, k)
        program = _value(state, k, "records") or []
        if program:
            st.write("프로그램 매매 · KRX · 주")
            st.dataframe([v for r in program for v in flow_rows(r, scope, program=True)], hide_index=True)


def render(mode, owner, get_snapshot, jump):
    state = _store(mode, owner)
    if state is None:
        return
    client = connection(mode, owner)
    section = st.radio("토스 관찰", ("강세 산업", "투자자 수급", "시세·체결"), horizontal=True)
    if section == "강세 산업":
        _sector(state, client, get_snapshot, jump)
    elif section == "투자자 수급":
        _flow(state, client)
    else:
        symbol = st.selectbox("관찰 종목", ("OKTA", "CRWD", "PANW", "005930", "000660"))
        chart(mode, owner, symbol, "money")


def _security_evidence(state, symbol=None):
    """Read what this owner already loaded. No network on page transitions."""
    rows = []
    for k, (page, at) in state["results"].items():
        if k[0] != "members" or not isinstance(page, dict):
            continue
        _, country, sid = k
        detail = _value(state, ("sector", country, sid)) or {}
        for r in page.get("stocks", []):
            if (symbol and r["symbol"] == symbol) or (not symbol and r["symbol"] in CYBER):
                rows.append({"종목": r["symbol"], "토스 산업": detail.get("name") or sid, "시장": country,
                             "구성 조회": at, "갱신 상태": "미갱신" if k in state["errors"] else "수신"})
    if rows:
        st.dataframe(rows, hide_index=True)
    rs = [r for r in state.get("relative", []) if symbol in (None, r["종목"])]
    if rs:
        st.dataframe(rs, hide_index=True)
        if any(k[0] == "history" or k == ("calendar", "rs") for k in state["errors"]):
            st.caption("최근 일부 요청 미갱신 · 표는 마지막 수신 기준")


def chart(mode, owner, ticker, prefix):
    state = _store(mode, owner)
    if state is None:
        return
    symbol = ticker.upper().removesuffix(".KS").removesuffix(".KQ")
    market = "KR" if symbol.isdigit() and len(symbol) == 6 else "US"
    client = connection(mode, owner)
    interval = st.radio("토스 시세 봉", ("1m", "1d"), key=f"toss_interval_{prefix}", horizontal=True)
    k, t, c = ("candles", symbol, interval), ("trades", symbol), ("calendar", "chart", market)
    if st.button("토스 차트·체결 조회", key=f"toss_chart_{prefix}"):
        _fetch(state, client, k, "candles", symbol=symbol, interval=interval, count=75, adjusted="false")
        _fetch(state, client, t, "trades", symbol=symbol, count=1)
        _fetch(state, client, c, "calendar", path_args={"country": market}, date=now()[:10])
    for item in (k, t, c):
        _stamp(state, item)
    cal, trades = _value(state, c) or {}, _value(state, t) or []
    if trades:
        tr = trades[0]
        st.caption(f"최근 체결 {tr['price']} {tr['currency']} · {tr['volume']}주 · {tr['timestamp']} · {session_at(cal, tr['timestamp'])}")
    bars = _value(state, k, "candles")
    if bars:
        end = max(pd.Timestamp(r["timestamp"]) for r in bars)
        label = session_at(cal, end - pd.Timedelta(nanoseconds=1)) if interval == "1m" else "거래일 일봉"
        venue = ("국내 통합 시세 · 개별 체결 시장 미제공" if market == "KR" else
                 "미국 분봉은 일부 거래소 체결 · 일봉 OHLC는 정규장 · 일 거래량은 시간외를 포함할 수 있음")
        render_candles(st, bars, symbol, interval, state["results"][k][1], f"{label} · {venue} · 분봉 합계와 일 거래량의 집계 범위가 다릅니다.")
    if prefix == "precision":
        _security_evidence(state, symbol)
    w = ("ws", symbol)
    if st.button("실시간 체결 10초 확인", key=f"toss_ws_{prefix}"):
        try:
            result = client.sample_trade(symbol)
            state["results"][w] = (result, result["received_at"])
            state["errors"].pop(w, None)
        except TossError as err:
            state["errors"][w] = str(err)
    _stamp(state, w)
    data = _value(state, w)
    if data:
        tick = data["tick"]
        if tick:
            st.caption(f"웹소켓 체결 {tick['timestamp']} · {tick['price']} {tick['currency']} · {tick['volume']}주 · 수신 {data['received_at']}")
        else:
            st.caption("구독 승인 · 관측 구간 체결 미수신" if data["subscribed"] else "구독 미확인")


def summary(mode, owner):
    state = _store(mode, owner)
    if state is None:
        return
    with st.expander("내 토스 시세·강세 산업·수급"):
        probe = st.session_state["toss_probe"]
        p = probe["price"]
        st.caption(f"삼성전자 {p['lastPrice']} {p['currency']} · 시세 {p['timestamp']} · 조회 {probe['audit']['at']}")
        latest = []
        for k, (value, at) in state["results"].items():
            if k[0] == "trades" and value:
                tick = value[0]
            elif k[0] == "ws" and value.get("tick"):
                tick = value["tick"]
            else:
                continue
            latest.append({"종목": k[1], "출처": "토스 웹소켓" if k[0] == "ws" else "토스 REST 체결",
                           "가격": tick.get("price"), "통화": tick.get("currency"), "체결시각": tick.get("timestamp"),
                           "조회·수신": at, "상태": "미갱신" if k in state["errors"] else "수신"})
        if latest:
            st.dataframe(latest, hide_index=True)
        _security_evidence(state)
        for country in ("KR", "US"):
            k = ("rank", country, "1d")
            ranks = _value(state, k, "rankings") or []
            if ranks:
                st.write(country + " 1일 강세 산업 · " + " / ".join(r["name"] for r in ranks[:5]))
                _stamp(state, k)
        for market in ("KOSPI", "KOSDAQ"):
            key = ("index_flow", market)
            rows = _value(state, key, "records") or []
            if rows:
                st.dataframe(flow_rows(rows[0], market)[:4], hide_index=True)
                _stamp(state, key)
        st.caption("돈흐름 레이더에서 조회한 개인 관찰 자료입니다.")
