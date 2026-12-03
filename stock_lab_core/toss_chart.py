"""Read-only presentation of a single Toss candle response."""
from decimal import Decimal, InvalidOperation

import pandas as pd

from stock_lab_core.intraday_chart_view import build_figure


def _number(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def chart_frame(rows, symbol, interval):
    """Toss minutes end at their timestamp. Daily dates use the exchange timezone."""
    if interval not in {"1m", "1d"}:
        raise ValueError("미지원 봉 주기")
    market = "KR" if len(symbol) == 6 and symbol.isdigit() else "US"
    zone = "Asia/Seoul" if market == "KR" else "America/New_York"
    fields = ("openPrice", "highPrice", "lowPrice", "closePrice", "volume")
    parsed = []
    for row in rows:
        at = pd.Timestamp(row["timestamp"])
        if at.tzinfo is None or row.get("currency") != ("KRW" if market == "KR" else "USD"):
            raise ValueError("시세 통화 또는 기준시각 미확인")
        stamp = at.tz_convert(zone)
        start = stamp - pd.Timedelta(minutes=1) if interval == "1m" else stamp.normalize()
        o, h, l, c, v = [_number(row.get(k)) for k in fields]
        if None in (o, h, l, c) or not 0 < l <= min(o, c) <= max(o, c) <= h:
            raise ValueError("OHLC 가격 미확인")
        parsed.append((start, float(o), float(h), float(l), float(c),
                       int(v) if v is not None and v >= 0 and v == v.to_integral_value() else None))
    frame = pd.DataFrame(parsed, columns=["시각", "Open", "High", "Low", "Close", "Volume"]).set_index("시각").sort_index()
    if not frame.index.is_unique:
        raise ValueError("중복 봉 시각")
    return frame, market


def render_candles(st, rows, symbol, interval, received_at, session_label):
    frame, market = chart_frame(rows, symbol, interval)
    if frame.empty:
        st.caption("토스 봉 미수신")
        return
    last = frame.iloc[-1]
    volume = f"{last.Volume:,.0f}주" if pd.notna(last.Volume) else "미확인"
    stamp = frame.index[-1]
    raw_close = max(rows, key=lambda row: pd.Timestamp(row["timestamp"]))["closePrice"]
    if interval == "1m":
        basis = f"{stamp:%Y-%m-%d %H:%M}~{stamp + pd.Timedelta(minutes=1):%H:%M} {stamp.tzname()}"
    else:
        basis = f"{stamp:%Y-%m-%d} 거래일 · 진행 중 거래일은 잠정"
    st.caption(f"토스증권 · {symbol} · {basis} · 봉 종가 {raw_close} {'KRW' if market == 'KR' else 'USD'}"
               f" · {'구간 거래량' if interval == '1m' else '일 집계 거래량'} {volume} · 조회 {received_at}")
    st.caption(session_label)
    st.plotly_chart(build_figure(frame, "1분" if interval == "1m" else "일봉", market, {}, {}), width="stretch")
