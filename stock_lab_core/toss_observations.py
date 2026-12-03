"""Date- and provider-scoped display helpers for private Toss observations."""
from decimal import Decimal, InvalidOperation
import re

import pandas as pd

from stock_lab_core.toss_chart import chart_frame

CYBER = ("OKTA", "CRWD", "PANW", "ZS", "FTNT")
FUNDS = ("BUG", "CIBR")
INVESTORS = {"foreigner": "외국인", "institution": "기관", "individual": "개인", "otherCorporation": "기타법인"}


def session_at(calendar, timestamp):
    stamp = pd.Timestamp(timestamp)
    if pd.isna(stamp) or stamp.tzinfo is None:
        return "세션 미확인"
    for day in calendar.values():
        if not isinstance(day, dict):
            continue
        periods = day.get("integrated", day)
        for key, label in (("dayMarket", "주간장"), ("preMarket", "프리"), ("regularMarket", "정규"), ("afterMarket", "애프터")):
            times = periods.get(key) or {}
            if times.get("startTime") and times.get("endTime") and pd.Timestamp(times["startTime"]) <= stamp < pd.Timestamp(times["endTime"]):
                return label
    return "세션 미확인"


def complete_us_day(calendar, received_at):
    # Regular-session OHLC is the basis for US returns. The current day is excluded until close.
    ended = []
    for day in calendar.values():
        hours = day.get("regularMarket", {}) if isinstance(day, dict) else {}
        if hours and hours.get("endTime") and pd.Timestamp(hours["endTime"]) <= pd.Timestamp(received_at):
            ended.append(day["date"])
    return max(ended, default=None)


def relative_rows(histories, as_of):
    if not as_of or not histories.get("SPY"):
        return []
    series = {}
    for symbol, bars in histories.items():
        frame, _market = chart_frame(bars, symbol, "1d")
        closes = frame.Close.copy()
        closes.index = [v.date().isoformat() for v in closes.index]
        series[symbol] = closes.loc[:as_of]
    bench = series["SPY"]
    output = []
    for symbol, closes in series.items():
        if symbol == "SPY":
            continue
        row = {"종목": symbol, "가격 기준일": as_of}
        for n in (5, 20, 63):
            b, s = bench.tail(n + 1), closes.tail(n + 1)
            active = (len(s) == len(b) == n + 1 and b.index[-1] == as_of and b.index.equals(s.index))
            ret = 100 * (s.iloc[-1] / s.iloc[0] - 1) if active else None
            row[f"{n}일 수익률(%)"] = ret
            row[f"{n}일 SPY 대비(%p)"] = ret - 100 * (b.iloc[-1] / b.iloc[0] - 1) if active else None
        output.append(row)
    return output


def _integer(value):
    if value is None:
        return None
    try:
        number = Decimal(str(value))
        return int(number) if number.is_finite() and number == number.to_integral_value() else None
    except (ValueError, InvalidOperation):
        return None


def flow_rows(record, scope, *, program=False):
    if program:
        groups = {"arbitrage": "차익", "nonArbitrage": "비차익"}
    else:
        groups = INVESTORS
    amounts = scope in ("KOSPI", "KOSDAQ")
    def entry(label, data):
        data = data or {}
        suffix = "Amount" if amounts else "Volume"
        buy, sell = (_integer(data.get(prefix + suffix)) for prefix in ("buy", "sell"))
        net = (buy - sell if buy is not None and sell is not None else None) if amounts else _integer(data.get("netBuyVolume"))
        return {"범위": scope, "구분": label, "일자": record.get("date"), "갱신": record.get("updatedAt") or "미제공",
                "매수": buy, "매도": sell, "순매수": net, "단위": "원" if amounts else "주"}
    result = [entry(label, record.get(k)) for k, label in groups.items()]
    breakdown = (record.get("institution") or {}).get("breakdown")
    if not program and isinstance(breakdown, dict):
        result.extend(entry(f"기관 중 {k}", v) for k, v in breakdown.items())
    return result


def issuer_articles(news, symbols):
    accepted = set(symbols)
    rows = []
    for item in news:
        identity = str(item.get("종목") or "").strip()
        match = re.fullmatch(r"(?:[^()]*\()?([A-Z][A-Z0-9.-]{0,10})\)?", identity)
        ticker = str(item.get("ticker") or (match[1] if match else "")).upper()
        title = item.get("제목") or item.get("title")
        if ticker in accepted and title:
            rows.append({"기업": ticker, "기사": title, "출처": item.get("출처") or item.get("source"),
                         "발행일": item.get("시간") or item.get("published"), "사건일": item.get("event_date"),
                         "원문": item.get("링크") or item.get("link")})
    return rows
