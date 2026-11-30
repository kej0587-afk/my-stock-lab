"""Display projections of already computed rows. Never fetch or calculate an order."""
import pandas as pd

from stock_lab_core.decision_brief import text
from stock_lab_core.execution_readiness import build_execution_readiness


def _join(*values):
    parts = dict.fromkeys(text(v, "") for v in values)
    return " · ".join(p for p in parts if p) or "미확인"


def review_row(source, *, final=None, plan=None):
    ready = build_execution_readiness(source, final)
    quote_time = text(source.get("현재가관측시각"), "")
    if not quote_time:
        quote_time = "시세시각 미확인"
    basis = text(source.get("가격자료기준일"), "")
    price_session = text(source.get("현재가세션"), "")
    freshness = text(source.get("가격신선도근거"), "")
    warnings = [text(source.get("자료주의"), "")]
    if any(x in freshness for x in ("이전", "누락", "오래", "미확인", "부족", "지연")):
        warnings.append(freshness)
    if any(x in price_session for x in ("시간외", "오버나이트", "프리", "애프터", "미확인")):
        warnings.append(price_session)
    if not text(source.get("현재가"), "") or not basis:
        warnings.append("가격 또는 기준일 미확인")
    amounts = {r.get("구분"): r.get("값") for r in (plan or {}).get("amount_split", [])}
    plan_amount = text(amounts.get("오늘 실행가능액"), "정밀계획 미산출")
    # The original plan sometimes includes the full repeated blocking reason after the zero.
    if plan_amount.startswith("0 · "):
        plan_amount = "0"
    return {
        "종목": _join(source.get("종목명"), source.get("티커"), source.get("유형")),
        "현재가·시세시각": _join(source.get("현재가"), quote_time, price_session),
        "가격 기준일": basis or "미확인",
        "후보등급": text(source.get("📌후보등급")),
        "기업품질": text(source.get("기업품질")),
        "기술적 타점": text(source.get("🔥기술적 타점")),
        "패턴·근거": _join(source.get("패턴타점"), source.get("패턴근거")),
        "시장 대비 RS": text(source.get("RS")),
        "R/R": text(source.get("R/R")),
        "목표·손절": _join("목표 " + text(source.get("차트목표")), "손절 " + text(source.get("손절가"))),
        "현재 실행": _join(ready["label"], ready["reason"]),
        "오늘 실행가능액": plan_amount,
        "진입계획": _join(source.get("1차기준"), source.get("현재진입조건") or source.get("1차조건")),
        "자료 주의": _join(*warnings) if any(warnings) else "—",
    }


def render_precision_summary(st, decision, final, *, name, ticker, is_etf, quality, plan=None):
    from stock_lab_core.formatters import format_currency

    source = {**(decision.get("input_basis") or {}), **(decision.get("execution_workflow") or {})}
    source.update({"종목명": name, "티커": ticker, "유형": "ETF/ETN" if is_etf else "개별주",
                   "기업품질": quality, "📌후보등급": source.get("📌후보등급") or decision.get("grade")})
    if not text(source.get("현재가"), "") and decision.get("cur_p", 0) > 0:
        source["현재가"] = format_currency(decision["cur_p"], ticker)
    if "현재진입조건" not in source and not build_execution_readiness(source, final)["execution_allowed"]:
        source["현재진입조건"] = "실행 제한 해소 후 원계획 재검토"
    data = review_row(source, final=final, plan=plan)
    st.text(data["종목"])
    # Keep each value in its own cell. The chart and the download retain full source details.
    st.table(pd.DataFrame([
        {"가격·판정": "현재가·시세시각", "결과": data["현재가·시세시각"], "근거·계획": "가격 기준일", "내용": data["가격 기준일"]},
        {"가격·판정": "후보등급", "결과": data["후보등급"], "근거·계획": "기업품질", "내용": data["기업품질"]},
        {"가격·판정": "기술적 타점", "결과": data["기술적 타점"], "근거·계획": "패턴·근거", "내용": data["패턴·근거"]},
        {"가격·판정": "시장 대비 RS", "결과": data["시장 대비 RS"], "근거·계획": "R/R · 목표·손절", "내용": _join(data["R/R"], data["목표·손절"])},
        {"가격·판정": "오늘 실행가능액", "결과": data["오늘 실행가능액"], "근거·계획": "진입계획", "내용": data["진입계획"]},
    ]))
    if data["자료 주의"] != "—":
        st.warning(data["자료 주의"])

