"""Korean robotics observations from an established theme and a fixed ETF proxy."""

import re

from stock_lab_core.market_observation import build_sector_rotation
from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.report_evidence import first, number, price_observation, safe_link, stamp, text, KST
from stock_lab_core.report_leadership import price_reading

register_loaded_source(__name__, __file__)

THEME = "휴머노이드·로봇"
ETF = "445290.KS"
BENCHMARK = "^KS11"
HEADLINE = re.compile(r"로봇|로보틱스|로보티즈|휴머노이드|\brobot(?:s|ic|ics)?\b|\bhumanoids?\b", re.I)


def domestic_members():
    from stock_lab_core.money_flow import IMAGE_THEME_UNIVERSE

    return {row["ticker"] for row in IMAGE_THEME_UNIVERSE
            if row["테마"] == THEME and row["ticker"].endswith((".KS", ".KQ"))}


def theme_observation(frames, sessions, now, *, fetch):
    from stock_lab_core.kr_regular_history import load_regular_payload, regular_close_frame

    day = sessions.get("KR")
    if not day:
        return {}
    payload = load_regular_payload(ETF) if fetch else {}
    frame = regular_close_frame(payload, now) if fetch else frames.get(ETF)
    if frame is None or frame.attrs.get("price_basis") != "KRX_regular":
        return {}
    daily = price_observation(frame, ETF, now)
    benchmark = price_observation(frames.get(BENCHMARK), BENCHMARK, now)
    if (daily.get("date") != day or daily.get("return") is None or benchmark.get("date") != day
            or benchmark.get("return") is None or daily.get("previous_date") != benchmark.get("previous_date")):
        return {}
    rotation = build_sector_rotation({ETF: frame, BENCHMARK: frames.get(BENCHMARK)}, sessions=sessions, as_of=now,
                                     sector_map={ETF: {"kind": "sector_etf", "market": "KR", "sector": THEME}})
    trends = rotation["markets"].get("KR", {}).get("rows", [])
    activity = next((row for row in payload.get("items", [])
                     if isinstance(row, dict) and row.get("tradingDateKst") == day), {})
    return {"date": day, "return": daily["return"], "source": daily.get("source"), "trend": trends[0] if trends else {},
            "volume": number(activity.get("tradingVolume")), "amount": number(activity.get("tradingValue"))}


def robot_watch_lines(context, digest):
    day = context.get("sessions", {}).get("KR")
    if not day:
        return []
    lines = [f"**국내 로봇 테마 관찰 · {day} 확정 종가**", ""]
    obs = context.get("kr_robot_observation", {})
    if obs.get("date") == day and number(obs.get("return")) is not None:
        trend = obs["trend"]
        lines.append(f"KODEX 로봇액티브({ETF}) {obs['return']:+.2%} · {price_reading(trend)[0]} · {obs['source']}.")
        if trend:
            lines.append(f"KOSPI 대비 상대강도 변화 5거래일 {trend['rs_5d_change']:+.2%} / "
                         f"20거래일 {trend['rs_20d_change']:+.2%}.")
        if obs["volume"] is not None and obs["amount"] is not None:
            lines.append(f"Npay 일별 집계 거래량 {obs['volume']:,.0f}주 · 거래대금 {obs['amount']/1e8:,.1f}억원.")
    else:
        lines.append("KODEX 로봇액티브의 동일 거래일 정규장 종가 또는 비교지수 미확보.")
    articles = digest.get("kr_robot_articles", [])
    if articles:
        row = articles[0]
        at = stamp(first(row, "published_at", "published")).astimezone(KST)
        url = safe_link(first(row, "link", "url"))
        lines.append(f"최근 7일 국내 로봇 보도 {len(articles)}건 · 최근 제목({at:%m/%d %H:%M} KST) "
                     f"[{text(row.get('title'))}]({url}).")
    else:
        lines.append("최근 7일 수집 기사 중 출처·시각을 확인한 국내 로봇 제목 미확보.")
    return [*lines, "ETF 한 종목으로 테마 가격을 관찰합니다. 매수 허용 여부는 오늘 점검에서 확인합니다.", ""]

