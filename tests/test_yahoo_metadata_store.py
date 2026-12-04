from datetime import datetime, timedelta, timezone

from yfinance.exceptions import YFRateLimitError

from stock_lab_core.yahoo_metadata import YahooMetadataReader
from stock_lab_core import yahoo_metadata_store as ys


class FakeStore:
    def __init__(self, rows=None, fail=None):
        self.rows = dict(rows or {})
        self.saved = []
        self.fail = fail
        self.loads = 0
        self._client = object()

    def load_all(self):
        self.loads += 1
        if self.fail:
            raise ys.YahooMetadataStoreError(self.fail)
        return self.rows

    def save(self, operation, ticker, fetched_at, value):
        self.saved.append((operation, ticker, value))


class SyncWriter:
    def __init__(self, store):
        self.store = store

    def submit(self, operation, ticker, fetched_at, value):
        if operation in ys.PERSISTED_OPERATIONS and ys.encode_payload(value):
            self.store.save(operation, ticker, fetched_at, value)


def _boom(_):
    raise YFRateLimitError()


def _reader(store):
    clock = [1000.0]
    reader = YahooMetadataReader(clock=lambda: clock[0], sleep=lambda s: None)
    reader.configure_store(store, writer=SyncWriter(store))
    return reader, clock


def test_success_is_persisted_and_later_served_as_labelled_stale():
    store = FakeStore()
    reader, _ = _reader(store)
    ok = reader.read("info", "rsp", lambda s: {"netExpenseRatio": 0.2})
    assert ok["ok"] and store.saved == [("info", "RSP", {"netExpenseRatio": 0.2})]

    # A fresh process (reboot) with the stored row and a rate-limited Yahoo.
    stamp = datetime.now(timezone.utc) - timedelta(hours=3)
    store2 = FakeStore({("info", "RSP"): (stamp, {"netExpenseRatio": 0.2})})
    reader2, _ = _reader(store2)
    out = reader2.read("info", "RSP", _boom)
    assert out["ok"] is False and out["status"] == "stale" and out["stale"] is True
    assert out["persisted"] is True and out["data"] == {"netExpenseRatio": 0.2}
    assert out["fetched_at"] == stamp.isoformat()
    # Loaded once per process, even while the reader stays paused.
    reader2.read("info", "VTV", _boom)
    assert store2.loads == 1


def test_stored_rows_never_used_when_caller_refuses_stale_or_too_old():
    old = datetime.now(timezone.utc) - timedelta(days=8)
    store = FakeStore({("info", "OLD"): (old, {"x": 1}),
                       ("info", "NEW"): (datetime.now(timezone.utc), {"x": 2})})
    reader, _ = _reader(store)
    assert reader.read("info", "OLD", _boom)["status"] == "rate_limited"
    refused = reader.read("info", "NEW", _boom, allow_stale=False)
    assert refused["status"] == "rate_limited" and refused["data"] == {}


def test_missing_table_keeps_previous_behaviour():
    store = FakeStore(fail="schema_unavailable")
    reader, _ = _reader(store)
    out = reader.read("info", "RSP", _boom)
    assert out["status"] == "rate_limited" and out["data"] == {}
    assert reader.store_status == "schema_unavailable"


def test_configure_is_idempotent_across_streamlit_reruns():
    store = FakeStore({("info", "RSP"): (datetime.now(timezone.utc), {"x": 1})})
    reader, _ = _reader(store)
    reader.read("info", "RSP", _boom)
    again = FakeStore()
    again._client = store._client
    reader.configure_store(again)
    assert reader.read("info", "RSP", _boom)["persisted"] is True  # snapshot kept


def test_non_persistable_payloads_are_skipped():
    assert ys.encode_payload({}) is None
    assert ys.encode_payload("text") is None
    assert ys.encode_payload({"a": "x" * (ys.MAX_PAYLOAD_CHARS + 1)}) is None
    store = FakeStore()
    reader, _ = _reader(store)
    reader.read("quarterly_earnings", "AMZN", lambda s: {"q": 1})
    assert store.saved == []


class FakeQuery:
    def __init__(self, sink, data=None, error=None):
        self.sink, self.data, self.error = sink, data, error

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.sink.append((name, args, kwargs))
            return self
        return call

    def execute(self):
        if self.error:
            raise self.error
        return type("R", (), {"data": self.data})()


class FakeClient:
    def __init__(self, data=None, error=None):
        self.calls, self.data, self.error = [], data, error

    def table(self, name):
        self.calls.append(("table", name))
        return FakeQuery(self.calls, self.data, self.error)


def test_supabase_store_round_trip_and_error_codes():
    rows = [{"operation": "info", "ticker": "rsp", "fetched_at": "2026-12-04T01:00:00+00:00",
             "payload": {"netExpenseRatio": 0.2}},
            {"operation": "bogus", "ticker": "X", "fetched_at": "2026-12-04T01:00:00+00:00", "payload": {"a": 1}}]
    store = ys.SupabaseYahooMetadataStore(FakeClient(rows))
    loaded = store.load_all()
    assert list(loaded) == [("info", "RSP")] and loaded[("info", "RSP")][1] == {"netExpenseRatio": 0.2}
    client = FakeClient([])
    ys.SupabaseYahooMetadataStore(client).save("info", "rsp", "2026-12-04T01:00:00+00:00", {"a": 1})
    upsert = next(c for c in client.calls if c[0] == "upsert")
    assert upsert[1][0]["ticker"] == "RSP" and upsert[2] == {"on_conflict": "operation,ticker"}

    class Missing(Exception):
        code = "42P01"
    try:
        ys.SupabaseYahooMetadataStore(FakeClient(error=Missing("secret dsn"))).load_all()
    except ys.YahooMetadataStoreError as exc:
        assert str(exc) == "schema_unavailable"


def test_background_writer_saves_off_thread():
    store = FakeStore()
    writer = ys.BackgroundWriter(store)
    assert writer.submit("info", "RSP", "t", {"a": 1})
    writer.flush()
    assert store.saved == [("info", "RSP", {"a": 1})] and writer.status == "saved"
