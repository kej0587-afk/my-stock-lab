"""Calendar-date aggregation of received ex-date history, never a tail fallback."""

import pandas as pd


def summarize_distribution_window(dividends, asof):
    end = pd.Timestamp(asof).tz_localize(None).normalize()
    start = end - pd.DateOffset(years=1)
    dates = pd.DatetimeIndex(dividends.index).tz_localize(None).normalize()
    past = dividends.loc[dates <= end].sort_index()
    recent = dividends.loc[(dates > start) & (dates <= end)].sort_index()
    period = f"{(start + pd.Timedelta(days=1)):%Y-%m-%d} ~ {end:%Y-%m-%d}"
    if recent.empty:
        last = str(past.index[-1])[:10] if not past.empty else "없음"
        return {"ok": False, "reason": f"최근1년 수신 이력 없음({period}, 마지막 배당락일 {last}) · 지급 없음 확정 아님"}
    return {
        "ok": True, "latest_date": past.index[-1].strftime("%Y-%m-%d"),
        "latest_amount": float(past.iloc[-1]),
        "annual_total": float(recent.sum()), "annual_count": int(len(recent)),
        "distribution_window": f"{period} · 배당락일 기준 수신 {len(recent)}건",
    }
