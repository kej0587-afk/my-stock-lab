"""Presentation-only last-success retention; never a price cache or trading input."""

from copy import deepcopy
import hashlib
import json

import pandas as pd


def short_trend_input_key(holdings, watchlist, period):
    payload = [period, holdings.to_json(orient="split", force_ascii=False) if holdings is not None else None,
               watchlist or []]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, default=str, sort_keys=True).encode()).hexdigest()


def reconcile_short_trend(current, charts, previous, *, input_key, attempted_at):
    """Keep a failed row/chart together only within the exact input scope.

    attempted_at is computation time, not an external fetch/market timestamp.
    Prior values are historical display only; this never suppresses a new query.
    """
    previous = previous if isinstance(previous, dict) and previous.get("input_key") == input_key else {}
    old = previous.get("rows", pd.DataFrame())
    old_rows = {str(r["티커"]): r for r in old.to_dict("records")} if not old.empty else {}
    old_charts = previous.get("charts", {})
    out, chart_out = [], {}
    for row in current.to_dict("records"):
        ticker = str(row["티커"])
        frame = charts.get(ticker)
        success = row.get("단기전망") != "데이터부족" and frame is not None and not frame.empty
        failure = str(row.get("핵심근거") or "자료 부족")
        if success:
            row["자료상태"] = "계산 완료 · 일봉 기준 확인"
            row["원계산시각(KST)"] = attempted_at
            row["일봉기준일"] = str(frame.index[-1])[:10]
            row["조회실패사유"] = ""
            evidence = frame.attrs.get("history_download", {})
            row["일봉조회경로"] = evidence.get("source", "미기록")
            row["조회결과반환시각(UTC)"] = evidence.get("returned_at", "")
            row["정리전마지막일봉"] = evidence.get("last_index", "")
            row["정리전유효종가일"] = evidence.get("last_positive_close_index", "")
            row["일봉보완출처"] = frame.attrs.get("daily_tail_repair", {}).get("source", "")
            attempt = frame.attrs.get("daily_tail_attempt", {})
            if attempt and not frame.attrs.get("daily_tail_repair"):
                row["자료상태"] = "이력 보완 미완료 · 이전 일봉"
                invalid = attempt.get("invalid_bar", {})
                detail = ("공급처 일봉 결측 " + invalid.get("date", "") + " "
                          + "/".join(invalid.get("fields", []))) if invalid else (
                          "보완조회 " + attempt.get("validation", attempt.get("status", "미확인")))
                row["조회실패사유"] = detail.strip()
            chart_out[ticker] = frame.copy(deep=True)
        elif ticker in old_rows and ticker in old_charts and old_rows[ticker].get("단기전망") != "데이터부족":
            row = deepcopy(old_rows[ticker])
            row["자료상태"] = "조회/계산 실패 · 이전 정상값(현재 아님)"
            row["조회실패사유"] = failure
            chart_out[ticker] = old_charts[ticker].copy(deep=True)
        else:
            row["자료상태"] = "자료 부족 · 이전 정상값 없음"
            row["원계산시각(KST)"] = ""
            row["일봉기준일"] = str(frame.index[-1])[:10] if frame is not None and not frame.empty else ""
            row["조회실패사유"] = failure
        row["이번계산시각(KST)"] = attempted_at
        out.append(row)
    return {"input_key": input_key, "rows": pd.DataFrame(out), "charts": chart_out,
            "attempted_at": attempted_at}
