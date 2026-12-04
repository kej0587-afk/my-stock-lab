"""Persistent last-success Yahoo metadata (public market data only), via an injected client.

Production loses every in-memory Yahoo success on reboot, and the production IP
is often rate limited from the first request, so the screens fall back to 미확인.
This store keeps the last successful public payload per (operation, ticker) so the
reader can offer it through its existing *stale* path: callers already label stale
values "이전 자료 · 재조회 필요" and keep them out of decisions. Nothing here makes a
stored value look fresh, and no account data is ever written.

Schema: docs/20261204_yahoo_metadata_snapshots.sql (run once by the owner). Until it
exists every call reports ``schema_unavailable`` and the reader behaves as before.
Database exception text is never retained because it can contain connection details.
"""

from datetime import datetime, timezone
import json
import queue
import threading

from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)

TABLE_NAME = "yahoo_metadata_snapshots"
COLUMNS = "operation,ticker,fetched_at,payload"
PERSISTED_OPERATIONS = frozenset({"info", "analyst_direct", "analyst_targets"})
MAX_PAYLOAD_CHARS = 65_536
MAX_ROWS = 2_000


class YahooMetadataStoreError(ValueError):
    """Fixed codes only."""


def _database_error(error):
    return YahooMetadataStoreError("schema_unavailable" if getattr(error, "code", None) in
                                   {"42P01", "PGRST204", "PGRST205"} else "store_unavailable")


def encode_payload(value):
    """Canonical JSON text for a public metadata dict, or None if it cannot be stored."""
    if not isinstance(value, dict) or not value:
        return None
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return None
    return text if len(text) <= MAX_PAYLOAD_CHARS else None


def _parse_time(value):
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


class SupabaseYahooMetadataStore:
    """One row per (operation, ticker): the latest successful live payload."""

    def __init__(self, client):
        if client is None:
            raise YahooMetadataStoreError("client_required")
        self._client = client

    def load_all(self):
        """Return {(operation, ticker): (fetched_at datetime, payload dict)}."""
        try:
            response = (self._client.table(TABLE_NAME).select(COLUMNS)
                        .in_("operation", sorted(PERSISTED_OPERATIONS)).limit(MAX_ROWS).execute())
        except Exception as error:
            raise _database_error(error) from None
        rows = getattr(response, "data", None)
        if not isinstance(rows, list):
            raise YahooMetadataStoreError("invalid_data")
        out = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("operation") not in PERSISTED_OPERATIONS:
                continue
            ticker = str(row.get("ticker") or "").strip().upper()
            stamp = _parse_time(row.get("fetched_at"))
            payload = row.get("payload")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except ValueError:
                    payload = None
            if ticker and stamp and isinstance(payload, dict) and payload:
                out[(row["operation"], ticker)] = (stamp, payload)
        return out

    def save(self, operation, ticker, fetched_at, value):
        text = encode_payload(value)
        if operation not in PERSISTED_OPERATIONS or text is None:
            raise YahooMetadataStoreError("not_persistable")
        row = {"operation": operation, "ticker": str(ticker).strip().upper(),
               "fetched_at": fetched_at, "payload": json.loads(text)}
        try:
            self._client.table(TABLE_NAME).upsert(row, on_conflict="operation,ticker").execute()
        except Exception as error:
            raise _database_error(error) from None


class BackgroundWriter:
    """Fire-and-forget writes so a Supabase round trip never sits inside the Yahoo lock."""

    def __init__(self, store, *, max_pending=500):
        self._store = store
        self._queue = queue.Queue(maxsize=max_pending)
        self._thread = None
        self._lock = threading.Lock()
        self.status = ""

    def submit(self, operation, ticker, fetched_at, value):
        if operation not in PERSISTED_OPERATIONS or encode_payload(value) is None:
            return False
        try:
            self._queue.put_nowait((operation, ticker, fetched_at, value))
        except queue.Full:
            self.status = "queue_full"
            return False
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="yahoo-metadata-store", daemon=True)
                self._thread.start()
        return True

    def _run(self):
        while True:
            try:
                item = self._queue.get(timeout=5)
            except queue.Empty:
                return
            try:
                self._store.save(*item)
                self.status = "saved"
            except YahooMetadataStoreError as error:
                self.status = str(error)
                if self.status == "schema_unavailable":
                    # No table yet: drain quietly instead of retrying every success.
                    with self._queue.mutex:
                        self._queue.queue.clear()
                    return
            finally:
                self._queue.task_done()

    def flush(self, timeout=5):
        """Test helper: wait until queued writes finish."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
