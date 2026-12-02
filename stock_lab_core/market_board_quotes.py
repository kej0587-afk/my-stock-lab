"""Market-board reference quotes; never alter daily bars or decision inputs."""
import pandas as pd

from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.report_quotes import (
    raw_number, regular_quote_observation, extended_quote_observation,
    extended_quote_status, _quote_direction_issue,
)
from stock_lab_core.market_quick_view import regular_live

register_loaded_source(__name__, __file__)


def quote_row(ticker, name, payload, now, *, crypto=False):
    now = pd.Timestamp(now)
    row = {"상품": f"{name} ({ticker})", "직전 정규장 종가": None,
           "세션 최근가": None, "등락률(%)": None, "비교 기준": "직전 정규장 종가",
           "상태": "시세 미수신", "체결시각(KST)": "—", "공급처 조회시각(KST)": "—",
           "출처": "Yahoo Finance"}
    def clock(value):
        try:
            at = pd.Timestamp(value)
            return at.tz_convert("Asia/Seoul").strftime("%m/%d %H:%M:%S") if at.tzinfo else "—"
        except (TypeError, ValueError):
            return "—"
    row["공급처 조회시각(KST)"] = clock(payload.get("_retrieved_at"))
    if payload.get("symbol") != ticker:
        return row
    if crypto:
        row["비교 기준"] = "공급처 등락 기준(UTC 일봉 전일 종가와 다름)"
        price, base = (raw_number(payload.get(k)) for k in ("regularMarketPrice", "regularMarketPreviousClose"))
        epoch = raw_number(payload.get("regularMarketTime"))
        at = pd.Timestamp(epoch, unit="s", tz="UTC") if epoch is not None else pd.NaT
        if pd.isna(at) or at > now or not price or price <= 0:
            return row
        row.update({"세션 최근가": price, "체결시각(KST)": clock(at),
                    "상태": "지연 시세 · 24시간 거래" if (now-at).total_seconds() > 1200 else "24시간 거래 · 최근 체결"})
        change, pct = (raw_number(payload.get(k)) for k in ("regularMarketChange", "regularMarketChangePercent"))
        implied = price-change if change is not None else None
        if implied and implied > 0 and pct is not None and abs((price/implied-1)*100-pct) < .05:
            row["등락률(%)"] = pct
        else:
            row["비교 기준"] = "비교가격 미확인"
        return row
    close = regular_quote_observation(payload, ticker, now)
    live = regular_live(payload, ticker, now)
    # During regular trading the supplier previous close is the reference.
    row["직전 정규장 종가"] = close.get("price") if close else (
        raw_number(payload.get("regularMarketPreviousClose")) if live else None)
    selected = live or extended_quote_observation(payload, ticker, now, allow_delayed=True)
    if selected:
        row.update({"세션 최근가": selected["price"], "등락률(%)": selected["return"]*100,
                    "체결시각(KST)": clock(selected["as_of"]),
                    "상태": ("지연 시세 · " if selected.get("delayed") else "") + selected["kind"]})
    else:
        row["상태"] = extended_quote_status(payload, ticker, now)
    return row


def render_reference_quotes(st, market, instruments, *, key):
    """Refresh only this small panel, using the existing 60s/15s quote cache."""
    from stock_lab_core.report_quotes import load_report_quotes
    names = {item.ticker: item.name for item in instruments if not item.ticker.startswith("^")}
    if market == "US":
        names = {"SPY": "S&P 500 추종 ETF", "QQQ": "나스닥100 추종 ETF", **names}
    if not names:
        return
    def body():
        st.markdown("**세션 시세 · 일봉 히트맵과 별도**")
        selected = st.multiselect("실시간 참고 종목 (최대 6개)", list(names),
                                  default=list(names)[:2], max_selections=6,
                                  format_func=lambda t: f"{names[t]} ({t})", key=key+"_quotes")
        st.button("세션 시세 다시 확인", key=key+"_quote_refresh")
        if selected:
            payload = load_report_quotes(tuple(selected))
            now = pd.Timestamp.now(tz="UTC")
            rows = [quote_row(t, names[t], payload["US"].get(t, {}), now, crypto=market=="CRYPTO") for t in selected]
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                         column_config={"등락률(%)": st.column_config.NumberColumn(format="%+.2f%%")})
            # Keep clocks visible on narrow screens without horizontal scrolling.
            for ticker, row in zip(selected, rows):
                st.caption(f"{ticker} · {row['상태']} · 체결 {row['체결시각(KST)']} KST · "
                           f"조회 {row['공급처 조회시각(KST)']} KST")
            st.caption(f"화면 확인 {now.tz_convert('Asia/Seoul'):%m/%d %H:%M:%S} KST · 60초 자동 재조회, 기존 캐시 유지. "
                       "체결시각이 오래되면 지연 표시. 미수신을 종가로 대체하지 않습니다. 가격 USD.")
    st.fragment(run_every=60)(body)()
