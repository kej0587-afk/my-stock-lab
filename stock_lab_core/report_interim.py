"""Interim summary shown while a new report is still being generated.

Display only. It reads the price observations that collection has already
verified (same objects the final report uses), never fetches, never fills a
missing value, and is never saved as a completed report: the caller renders it
into a placeholder that the finished report (or a failure notice) replaces.
"""

from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.report_evidence import first, is_held, number, records, text
from stock_lab_core.report_presentation import kst_time

register_loaded_source(__name__, __file__)

STATUS_LABEL = "새 시황 생성 중 · 임시 요약(완성본 아님)"
INDICES = (("^KS11", "코스피"), ("^KQ11", "코스닥"), ("^GSPC", "S&P500"), ("^IXIC", "나스닥종합"), ("^DJI", "다우"))
MACRO = (("^VIX", "VIX"), ("^TNX", "미국 10년 금리"), ("USDKRW=X", "원/달러"), ("CL=F", "WTI 유가"))
MAX_HOLDINGS = 12


def _cell(observation):
    """Close and 1-day change exactly as observed; missing or stale stays visible."""
    if not observation or not observation.get("date"):
        return "미연결", "미연결", "미연결"
    price = number(observation.get("price"))
    change = number(observation.get("return"))
    price_text = f"{price:,.2f}" if price is not None else "미연결"
    if change is None:
        change_text = "비교 보류" if observation.get("stale") else "미연결"
    else:
        change_text = f"{change * 100:+.2f}%" + (" (기준일 확인 필요)" if observation.get("stale") else "")
    return text(observation.get("date")), price_text, change_text


def _rows(prices, pairs):
    lines = []
    for ticker, label in pairs:
        date, price, change = _cell(prices.get(ticker))
        lines.append(f"| {label} | {date} | {price} | {change} |")
    return lines


def interim_summary_markdown(partial, previous_label=""):
    """Markdown for the generating-state placeholder; every number is a collected observation."""
    prices = partial.get("prices") or {}
    sessions = partial.get("sessions") or {}
    checked = kst_time(partial.get("quote_checked_at"))
    previous = (f"이전 완료본({text(previous_label)})은 새 완성본이 나올 때까지 그대로 유지됩니다."
                if text(previous_label) else "이전 완료본이 있으면 새 완성본이 나올 때까지 그대로 유지됩니다.")
    lines = [f"#### ⏳ {STATUS_LABEL}",
             f"시세 기준시각 {checked} · 기준 거래일 미국 {text(sessions.get('US')) or '미확인'} / 한국 {text(sessions.get('KR')) or '미확인'}. "
             "매크로·공시·실적·뉴스는 아직 수집 중이라 해석과 판단 문장은 완성본에서만 제공합니다. " + previous,
             "", "| 지수 | 기준일 | 종가 | 1일 |", "| --- | --- | --- | --- |", *_rows(prices, INDICES),
             "", "| 금리·환율·원자재·심리 | 기준일 | 값 | 1일 |", "| --- | --- | --- | --- |", *_rows(prices, MACRO)]
    held = []
    for row in records(partial.get("summary_rows")):
        ticker = text(first(row, "티커", "ticker"))
        if ticker and is_held(row) and ticker not in {t for t, _ in held}:
            held.append((ticker, text(first(row, "종목명", "name", "자산명")) or ticker))
    if held:
        lines += ["", "| 보유 자산(종가 기준) | 기준일 | 종가 | 1일 |", "| --- | --- | --- | --- |",
                  *_rows(prices, held[:MAX_HOLDINGS])]
        if len(held) > MAX_HOLDINGS:
            lines.append(f"보유 자산 {len(held) - MAX_HOLDINGS}개는 완성본에서 표시합니다.")
    lines += ["", "값이 없으면 '미연결', 비교 기준일이 맞지 않으면 '비교 보류'로 둡니다. 이 요약은 저장되지 않습니다."]
    return "\n".join(lines)
