"""Recover multiple missing tail sessions from same-symbol Yahoo daily bars.

Never synthesize OHLC, use live quotes, overwrite valid closes or rescale history.
"""
import math

import pandas as pd

from stock_lab_core.report_exchange_clock import eligible_daily_dates
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)


def missing_tail_dates(frame, *, now=None):
    if (frame.empty or not frame.columns.is_unique or "Close" not in frame
            or not isinstance(frame.index, pd.DatetimeIndex)
            or not frame.index.is_unique or not frame.index.is_monotonic_increasing):
        return []
    close = pd.to_numeric(frame.Close, errors="coerce")
    valid = close.notna() & close.gt(0)
    if not valid.any() or valid.iloc[-1]:
        return []
    last = valid.to_numpy().nonzero()[0][-1]
    # yfinance can omit intermediate sessions entirely, leaving only one null
    # final row. Count real exchange sessions, not the remaining null rows.
    tail = pd.date_range(frame.index[last].normalize() + pd.Timedelta(days=1), frame.index[-1].normalize())
    clock = pd.Timestamp.now(tz="UTC") if now is None else pd.Timestamp(now)
    completed = list(tail[eligible_daily_dates(tail, "US", clock)])
    return completed if len(completed) >= 2 else []


def recover_tail(frame, ticker, result, *, now=None):
    pending = missing_tail_dates(frame, now=now)
    if not pending:
        return frame
    def reject(reason):
        frame.attrs.setdefault("daily_tail_attempt", {})["validation"] = reason
        return frame
    try:
        meta = result["meta"]
        if meta["symbol"].upper() != ticker.upper() or meta["exchangeTimezoneName"] != "America/New_York":
            return reject("identity_or_timezone")
        stamps = result["timestamp"]
        q = result["indicators"]["quote"][0]
        keys = {"Open": "open", "High": "high", "Low": "low", "Close": "close", "Volume": "volume"}
        if not stamps or any(len(q[k]) != len(stamps) for k in keys.values()):
            return reject("array_length")
        dates = pd.to_datetime(stamps, unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
        if not dates.is_unique or not dates.is_monotonic_increasing:
            return reject("duplicate_or_unsorted_dates")
        bars = pd.DataFrame({k: q[v] for k, v in keys.items()}, index=dates).apply(pd.to_numeric, errors="coerce")
        anchor = frame.loc[frame.Close.notna() & frame.Close.gt(0)].tail(3)
        if len(anchor) < 3:
            return reject("insufficient_anchors")
        for date, row in anchor.iterrows():
            at = pd.Timestamp(date).tz_localize(None).normalize()
            if at not in bars.index or not math.isclose(float(row.Close), float(bars.loc[at, "Close"]), rel_tol=1e-5):
                return reject("anchor_unit_mismatch")  # Split/unit mismatch: never join incompatible histories.
        replacement = {}
        for date in pending:
            at = pd.Timestamp(date).tz_localize(None).normalize()
            if at not in bars.index:
                return reject("missing_session")
            row = bars.loc[at]
            o, h, l, c, v = (float(row[k]) for k in keys)
            if not all(math.isfinite(x) and x > 0 for x in (o, h, l, c)) or not math.isfinite(v) or v < 0:
                frame.attrs.setdefault("daily_tail_attempt", {})["invalid_bar"] = {
                    "date": str(at)[:10],
                    "fields": [k for k, x in zip(keys, (o, h, l, c, v))
                               if not math.isfinite(x) or (x <= 0 if k != "Volume" else x < 0)],
                }
                return reject("invalid_ohlcv")
            if not l <= min(o, c) <= max(o, c) <= h:
                return reject("invalid_price_range")
            # Existing known cells must agree; null/zero cells may be supplied.
            for field in keys:
                old = frame.loc[date, field] if date in frame.index and field in frame else None
                if pd.notna(old) and float(old) > 0 and not math.isclose(float(old), float(row[field]), rel_tol=1e-5):
                    return reject("existing_cell_mismatch")
            replacement[date] = row
        # Add only sessions with verified supplier bars, inside the original
        # response's date span. Never manufacture absent calendar/holiday bars.
        out = frame.reindex(frame.index.union(pd.DatetimeIndex(pending)).sort_values()).copy(deep=True)
        out.index.name = frame.index.name
        adj = result["indicators"].get("adjclose", [{}])[0].get("adjclose", [])
        for date, row in replacement.items():
            for field in keys:
                out.loc[date, field] = row[field]
            if "Adj Close" in out and pd.isna(out.loc[date, "Adj Close"]) and len(adj) == len(stamps):
                value = adj[dates.get_loc(pd.Timestamp(date).tz_localize(None).normalize())]
                if value is not None and math.isfinite(float(value)) and float(value) > 0:
                    out.loc[date, "Adj Close"] = float(value)
        for field in frame.columns:
            if pd.api.types.is_integer_dtype(frame[field].dtype) and out[field].notna().all():
                restored = out[field].astype(frame[field].dtype)
                if restored.eq(out[field]).all():
                    out[field] = restored
        out.attrs["daily_tail_repair"] = {
            "source": "Yahoo chart daily", "symbol": ticker,
            "dates": [str(d)[:10] for d in replacement], "anchor_count": 3,
            "returned_at": pd.Timestamp.now(tz="UTC").isoformat(),
        }
        return out
    except (KeyError, IndexError, TypeError, ValueError, OverflowError):
        return reject("invalid_payload")
