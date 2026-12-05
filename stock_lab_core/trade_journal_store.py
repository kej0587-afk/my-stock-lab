"""Supabase storage for the manual buy/sell journal. Insert-only; reads return (rows, status).

Status is "ok", "table_missing" or "error"; on anything but "ok" the caller shows the journal as
미확인 and never as an empty (zero-trade) record.
"""
import logging

TABLE = "trade_journal"
_COLUMNS = ("trade_key", "event", "trade_date", "month_key", "account", "ticker", "side")


def _table_missing(exc):
    text = str(exc)
    return TABLE in text and ("does not exist" in text or "PGRST205" in text or "schema cache" in text)


def _duplicate(exc):
    text = str(exc)
    return "23505" in text or "duplicate key" in text


def _row(record):
    payload = record.get("payload") or {}
    return {**payload, **{k: record.get(k) for k in _COLUMNS if record.get(k) is not None}}


def load_all(client, *, owner_email):
    """Every row of the owner (FIFO matching needs the full history)."""
    rows = []
    try:
        query = client.table(TABLE).select("*").eq("owner_email", owner_email).order("id")
        while True:
            page = getattr(query.range(len(rows), len(rows) + 499).execute(), "data", None)
            if not isinstance(page, list):
                raise ValueError("trade journal read returned no row list")
            rows.extend(page)
            if len(page) < 500:
                return [_row(r) for r in rows], "ok"
    except Exception as exc:
        if _table_missing(exc):
            return [], "table_missing"
        logging.warning("trade journal read failed: %s", exc)
        return [], "error"


def insert(client, *, owner_email, row):
    record = {"owner_email": owner_email, **{k: row.get(k) for k in _COLUMNS},
              "payload": {k: v for k, v in row.items() if k not in _COLUMNS}}
    if record["side"] is None:
        record["side"] = ""
    try:
        client.table(TABLE).insert(record).execute()
        return "ok"
    except Exception as exc:
        if _table_missing(exc):
            return "table_missing"
        if _duplicate(exc):
            return "duplicate"
        logging.warning("trade journal insert failed: %s", exc)
        return "error"


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
