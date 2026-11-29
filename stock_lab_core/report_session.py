"""Report time-of-day policy, independent of execution/market-risk gates."""

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.performance import timed_call

register_loaded_source(__name__, __file__)

KST = ZoneInfo("Asia/Seoul")
NEW_YORK = ZoneInfo("America/New_York")
MODE_LABELS = {"preopen": "개장 전", "intraday": "장중", "closed": "마감 후", "holiday": "휴장일", "unknown": "거래일정 미확인"}

# Display-only Nasdaq/NYSE Arca window; not execution hours for every venue.
# Confirmed for this date only, never inferred from an early regular close:
# https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-69
# https://www.nyse.com/trade/hours-calendars
_CONFIRMED_SHORT_POSTMARKET = {"2026-11-27": (time(13), time(17))}


def kst_now(now):
    return now.replace(tzinfo=KST) if now.tzinfo is None else now.astimezone(KST)


def us_extended_session(now):
    """Venue trading window, not proof that every symbol has a fresh quote."""
    from stock_lab_core.report_exchange_clock import session_on_date
    local = kst_now(now).astimezone(NEW_YORK)
    day, minute = local.date(), local.hour * 60 + local.minute
    confirmed = _CONFIRMED_SHORT_POSTMARKET.get(day.isoformat())
    if minute >= 1200 or minute < 240:
        target = day + timedelta(days=1) if minute >= 1200 else day
        start_day = target - timedelta(days=1)
        start, end, label = datetime.combine(start_day, time(20), NEW_YORK), datetime.combine(target, time(4), NEW_YORK), "데이마켓(미국 야간)"
    elif minute < 570:
        target = day
        start, end, label = datetime.combine(day, time(4), NEW_YORK), datetime.combine(day, time(9, 30), NEW_YORK), "프리마켓"
    elif confirmed and local.time() >= confirmed[0]:
        target = day
        start, end = (datetime.combine(day, value, NEW_YORK) for value in confirmed)
        if local >= end:
            return {}
        label = "애프터마켓"
    elif minute >= 960:
        target = day
        start, end, label = datetime.combine(day, time(16), NEW_YORK), datetime.combine(day, time(20), NEW_YORK), "애프터마켓"
    else:
        return {}
    session = session_on_date("US", target)
    if not session["known"] or not session["trading_day"]:
        return {}
    # Require a matching regular close as well as the explicit venue window.
    # Unregistered short days still cannot inherit a normal 16:00-20:00 window.
    if label == "애프터마켓" and session["close"].tz_convert(NEW_YORK).time() != start.time():
        return {}
    return {"label": label, "date": target.isoformat(), "start": start.isoformat(), "end": end.isoformat()}


def market_session_states(now, sessions=None):
    """One reporting clock, independent exchange-local regular sessions."""
    from stock_lab_core.report_exchange_clock import exchange_clock

    now = kst_now(now)
    result = {}
    for market in ("KR", "US"):
        reference = exchange_clock(market, now)
        phase = reference["phase"]
        label = MODE_LABELS[phase]
        if market == "KR" and phase == "preopen" and (sessions or {}).get("KR"):
            label = "마감 후·다음 개장 전"
        result[market] = {"phase": phase, "label": label, "last_close": (sessions or {}).get(market, ""),
                          "active_date": reference["local_date"] if phase == "intraday" else "",
                          "local_date": reference["local_date"], "as_of": now.isoformat(),
                          "calendar_note": reference["source"]}
    return result


def display_market_status(now, *, market=None):
    """UI clock only; it does not imply that a quote is available or current."""
    states = market_session_states(now)
    extended = us_extended_session(now)
    labels = {"KR": "한국 " + states["KR"]["label"],
              "US": "미국 " + (extended["label"] if extended else states["US"]["label"])}
    return (labels[market] if market in labels else " / ".join(labels.values())) + " 시간대"


@timed_call("report_assembly", "report_mode")
def report_mode(now, *, is_trading_day=None):
    # Missing quotes alone cannot establish a holiday.
    if is_trading_day is False:
        return "holiday"
    return market_session_states(now)["KR"]["phase"]


def next_check(mode):
    return {
        "unknown": "거래소 일정 연결을 확인한 뒤 개장·마감 상태와 종가를 다시 확인합니다.",
        "closed": "오늘 밤 미국장 종가·반도체 흐름과 다음 한국 거래일의 실제 반영을 확인합니다. 오늘의 시나리오 비교는 내일 예측이 아닙니다.",
        "intraday": "오늘 한국장 마감과 오늘 밤 미국장 흐름을 확인합니다. 장중 등락은 종가와 달라질 수 있습니다.",
        "holiday": "다음 미국·한국 거래일의 개장과 최신 종가 반영을 확인합니다. 휴장 중 수치를 오늘 등락으로 해석하지 않습니다.",
        "preopen": "한국 개장 후 실제 등락과 장전 시나리오의 차이를 확인합니다.",
    }[mode]
