"""Repair Yahoo KOSPI/KOSDAQ daily closes only from the same session's KRX index bar.

After the Korean close Yahoo keeps the newest ^KS11/^KQ11 daily row with an empty
Close (12/4 KST: Open/High/Low present, Close None until the next session) and
has skipped whole sessions before (11/30). The market guard aligns KR benchmarks on
their common dates, so one stale index pulled every KR benchmark back a session and
hid a -5% day. Naver's daily index feed (the supplier already used for KR ETFs)
carries the official close.

Rules: only completed XKRX sessions (exchange calendar, after the close); a row
Yahoo returned with an empty Close is filled only when Naver's Open/High/Low match
Yahoo's within 0.1%; a session Yahoo omitted entirely is inserted only between two
sessions where both suppliers agree on the close. Nothing is estimated or forward-filled.
"""

import math

import pandas as pd

from stock_lab_core.report_build import register_loaded_source

KR_INDEX_SYMBOLS = {"^KS11": "KOSPI", "^KQ11": "KOSDAQ"}
_TOLERANCE = 0.001
_FIELDS = ("Open", "High", "Low", "Close")


def _close(a, b):
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    return math.isfinite(a) and math.isfinite(b) and a > 0 and b > 0 and abs(a / b - 1) <= _TOLERANCE


def _completed(day, now, session_on_date):
    session = session_on_date("KR", day)
    return bool(session.get("known") and session.get("trading_day") and now >= session["close"])


def repair_kr_index_history(yahoo, naver, symbol, *, now=None, session_on_date=None):
    """Return (frame, repairs). ``yahoo`` is the raw download (before cleaning)."""
    if symbol not in KR_INDEX_SYMBOLS:
        return yahoo, []
    if session_on_date is None:
        from stock_lab_core.report_exchange_clock import session_on_date
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    try:
        if (not isinstance(yahoo, pd.DataFrame) or yahoo.empty or not isinstance(naver, pd.DataFrame)
                or naver.empty or not isinstance(yahoo.index, pd.DatetimeIndex)
                or not yahoo.index.is_unique or now.tzinfo is None
                or any(col not in yahoo.columns or col not in naver.columns for col in _FIELDS)):
            return yahoo, []
        tz = yahoo.index.tz
        out = yahoo.copy(deep=True)
        days = pd.DatetimeIndex(out.index).tz_localize(None).normalize() if tz is not None else pd.DatetimeIndex(out.index).normalize()
        by_day = dict(zip(days, out.index))
        nav = naver.copy()
        nav.index = pd.DatetimeIndex(nav.index).tz_localize(None).normalize() if nav.index.tz is not None else pd.DatetimeIndex(nav.index).normalize()
        nav = nav.loc[~nav.index.duplicated(keep="last")]
        repairs = []
        first, last = days.min(), days.max()
        for day, bar in nav.iterrows():
            if not _completed(day.date(), now, session_on_date):
                continue
            if not all(_close(bar[col], bar[col]) for col in _FIELDS):
                continue
            label = by_day.get(day)
            if label is not None:
                row = out.loc[label]
                close = pd.to_numeric(pd.Series([row["Close"]]), errors="coerce").iloc[0]
                if pd.notna(close) and close > 0:
                    continue
                if not all(_close(row[col], bar[col]) for col in ("Open", "High", "Low")):
                    continue
                out.loc[label, "Close"] = float(bar["Close"])
                if "Adj Close" in out.columns:
                    out.loc[label, "Adj Close"] = float(bar["Close"])
                repairs.append({"date": day.date().isoformat(), "field": "Close", "kind": "empty_close"})
            elif first < day < last:
                # Only bridge a gap when both neighbours already agree across suppliers.
                before = [d for d in days if d < day]
                after = [d for d in days if d > day]
                anchors = [before[-1], after[0]]
                ok = True
                for anchor in anchors:
                    yc = pd.to_numeric(pd.Series([out.loc[by_day[anchor], "Close"]]), errors="coerce").iloc[0]
                    if anchor not in nav.index or not _close(yc, nav.loc[anchor, "Close"]):
                        ok = False
                if not ok:
                    continue
                label = (pd.Timestamp(day).tz_localize(tz) if tz is not None else pd.Timestamp(day))
                new = {col: float(bar[col]) for col in _FIELDS}
                if "Adj Close" in out.columns:
                    new["Adj Close"] = float(bar["Close"])
                if "Volume" in out.columns:
                    new["Volume"] = pd.to_numeric(pd.Series([bar.get("Volume")]), errors="coerce").iloc[0]
                out.loc[label] = pd.Series(new)
                repairs.append({"date": day.date().isoformat(), "field": "OHLCV", "kind": "missing_session"})
        if not repairs:
            return yahoo, []
        out = out.sort_index()
        out.attrs = dict(yahoo.attrs)
        out.attrs["kr_index_close_repair"] = {
            "source": "Naver daily index (KRX)", "symbol": KR_INDEX_SYMBOLS[symbol],
            "repairs": repairs, "checked_at": now.isoformat(),
        }
        return out, repairs
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, OverflowError):
        return yahoo, []


register_loaded_source(__name__, __file__)
