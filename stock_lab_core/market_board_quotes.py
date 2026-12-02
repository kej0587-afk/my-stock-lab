"""Display-only market-board session quotes; never alter bars or decisions."""
import pandas as pd

from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.report_quotes import (
    raw_number, regular_quote_observation, extended_quote_observation,
    extended_quote_status,
)
from stock_lab_core.market_quick_view import regular_live

register_loaded_source(__name__, __file__)


def build_session_snapshot(snapshot, frames, quotes, market, period, now):
    """Project quotes into a display-only copy; missing active quotes stay grey."""
    from stock_lab_core.market_board import completed_close_series
    from stock_lab_core.market_quick_view import last_close
    from stock_lab_core.report_session import us_extended_session
    now = pd.Timestamp(now)
    result = snapshot.copy(deep=True)
    result["regular_close"] = float("nan")
    for column in ("as_of", "retrieved_at", "source"):
        result[column] = ""
    for i, row in result.iterrows():
        ticker = row["ticker"]
        raw = quotes.get(ticker, {})
        selected, close = {}, {}
        reason = "시세 미수신"
        if market == "CRYPTO":
            view = quote_row(ticker, row["name"], raw, now, crypto=True)
            reason = view["상태"]
            if view["세션 최근가"] is not None:
                selected = {"price": view["세션 최근가"], "return": (view["등락률(%)"] / 100 if view["등락률(%)"] is not None else None),
                            "as_of": pd.Timestamp(raw_number(raw["regularMarketTime"]), unit="s", tz="UTC").isoformat(),
                            "kind": reason, "source": view["출처"], "previous_date": view["비교 기준"]}
        else:
            close = regular_quote_observation(raw, ticker, now)
            selected = regular_live(raw, ticker, now)
            if row["kind"] == "index":
                selected = selected or close or last_close(frames.get(ticker), "US", now)
                if selected and "kind" not in selected:
                    selected = dict(selected, kind="확정 종가 · 현물지수")
            elif not selected:
                selected = extended_quote_observation(raw, ticker, now, allow_delayed=True)
                if selected and selected.get("delayed"):
                    selected = dict(selected, kind="지연 시세 · " + selected["kind"])
                if not selected and not us_extended_session(now):
                    selected = dict(close, kind="확정 종가 · 세션 종료") if close else {}
            reason = extended_quote_status(raw, ticker, now) if not selected else selected["kind"]
        result.at[i, "regular_close"] = close.get("price", raw_number(raw.get("regularMarketPreviousClose")) if selected and "정규장" in selected.get("kind", "") else float("nan"))
        result.at[i, "retrieved_at"] = raw.get("_retrieved_at", "")
        result.at[i, "source"] = selected.get("source", "Yahoo Finance")
        result.at[i, "status"] = reason
        result.at[i, "close"] = selected.get("price", float("nan"))
        result.at[i, "return_pct"] = float("nan")
        result.at[i, "base_close"] = float("nan")
        result.at[i, "base_date"] = None
        result.at[i, "close_date"] = None
        if not selected:
            continue
        at = pd.Timestamp(selected["as_of"])
        result.at[i, "as_of"] = at.isoformat()
        local = at.tz_convert("UTC" if market == "CRYPTO" else "America/New_York")
        result.at[i, "close_date"] = local.date().isoformat()
        result.at[i, "base_date"] = selected.get("previous_date", "직전 정규장 종가")
        change = selected.get("return")
        if period == "1D":
            result.at[i, "base_close"] = selected.get("previous_price", result.at[i, "regular_close"])
        else:
            series, _ = completed_close_series(frames.get(ticker), market, now=now)
            offset = pd.Timedelta(days=7) if period == "1W" else pd.DateOffset(months=1 if period == "1M" else 3)
            target = local.tz_localize(None).normalize() - offset
            base = series.loc[(series.index <= target) & (series.index >= target-pd.Timedelta(days=10))].tail(1)
            change = None
            if not base.empty and pd.notna(base.iloc[-1]) and base.iloc[-1] > 0:
                change = selected["price"] / base.iloc[-1] - 1
                result.at[i, "base_close"] = base.iloc[-1]
                result.at[i, "base_date"] = base.index[-1].date().isoformat()
            else:
                result.at[i, "status"] += " · 비교 일봉 부족"
        if change is not None and "지연" not in selected.get("kind", ""):
            result.at[i, "return_pct"] = change*100
    return result


def quote_clock(value):
    try:
        at = pd.Timestamp(value)
        return at.tz_convert("Asia/Seoul").strftime("%m/%d %H:%M:%S") if at.tzinfo else "—"
    except (TypeError, ValueError):
        return "—"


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
