"""Share successful Yahoo metadata and throttling across dashboard views."""

from collections import Counter, OrderedDict
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from copy import deepcopy
from datetime import datetime, timezone
import logging
import threading
import time

from yfinance.exceptions import YFRateLimitError
from stock_lab_core.performance import count_event, measure

_DIAGNOSTIC_SCOPE = ContextVar("yahoo_metadata_diagnostic_scope", default="")


@contextmanager
def metadata_diagnostic_scope(label):
    """Label measurements only; never alter request/cache keys or policy."""
    token = _DIAGNOSTIC_SCOPE.set(label)
    try:
        yield
    finally:
        _DIAGNOSTIC_SCOPE.reset(token)


def is_rate_limit_error(exc):
    return isinstance(exc, YFRateLimitError) or getattr(exc, "code", None) == 429 or getattr(
        getattr(exc, "response", None), "status_code", None
    ) == 429


class YahooMetadataReader:
    def __init__(self, *, clock=time.monotonic, sleep=time.sleep, cooldown=180,
                 min_interval=0.1, max_entries=512, stale_ttl=7 * 86400):
        self._clock, self._sleep = clock, sleep
        self._cooldown, self._min_interval = cooldown, min_interval
        self._max_entries, self._stale_ttl = max_entries, stale_ttl
        self._lock = threading.RLock()
        self._successes, self._failures = OrderedDict(), OrderedDict()
        self._retry_after, self._last_started = 0.0, float("-inf")
        self._rate_limit_streak = 0
        self._counts = Counter()
        # Optional persistent last-success store (stock_lab_core.yahoo_metadata_store).
        self._store, self._writer = None, None
        self._persisted, self._persisted_loaded = {}, False
        self.store_status = ""

    def configure_store(self, store, writer=None):
        """Install (or clear with None) the persistent last-success store."""
        from stock_lab_core.yahoo_metadata_store import BackgroundWriter
        with self._lock:
            same_client = (store is not None and self._store is not None and type(store) is type(self._store)
                           and getattr(store, "_client", None) is getattr(self._store, "_client", None))
            if same_client:
                return  # Streamlit reruns app.py on every interaction; keep the loaded snapshot.
            self._store = store
            self._writer = writer if writer is not None else (BackgroundWriter(store) if store is not None else None)
            self._persisted, self._persisted_loaded = {}, False
            self.store_status = ""

    def _load_persisted(self):
        if self._persisted_loaded or self._store is None:
            return
        self._persisted_loaded = True
        try:
            self._persisted = self._store.load_all()
            self.store_status = f"loaded:{len(self._persisted)}"
            count_event("yahoo_metadata.store.loaded")
        except Exception as exc:
            self._persisted = {}
            self.store_status = str(exc) if str(exc) in {"schema_unavailable", "store_unavailable", "invalid_data"} else "store_unavailable"
            count_event("yahoo_metadata.store.unavailable")

    def _remember(self, store, key, value):
        store[key] = value
        store.move_to_end(key)
        while len(store) > self._max_entries:
            store.popitem(last=False)

    def _unavailable(self, key, status, allow_stale):
        entry = self._successes.get(key)
        if allow_stale and entry and self._clock() - entry[0] <= self._stale_ttl:
            self._counts["stale_hits"] += 1
            return {"ok": False, "status": "stale", "data": deepcopy(entry[2]),
                    "fetched_at": entry[1], "stale": True, "reason": status}
        if allow_stale and self._store is not None:
            self._load_persisted()
            stored = self._persisted.get(key)
            if stored:
                stamp, payload = stored
                age = (datetime.now(timezone.utc) - stamp).total_seconds()
                if 0 <= age <= self._stale_ttl:
                    self._counts["persisted_stale_hits"] += 1
                    count_event("yahoo_metadata.store.stale_hit")
                    return {"ok": False, "status": "stale", "data": deepcopy(payload),
                            "fetched_at": stamp.isoformat(), "stale": True, "reason": status,
                            "persisted": True}
        return {"ok": False, "status": status, "data": {}, "fetched_at": "", "stale": False}

    def read(self, operation, ticker, fetch, *, ttl=86400, failure_ttl=60,
             is_success=bool, allow_stale=True):
        key = (operation, str(ticker or "").strip().upper())
        diagnostic_operation = f"{_DIAGNOSTIC_SCOPE.get()}:{operation}" if _DIAGNOSTIC_SCOPE.get() else operation
        # Hold the lock through HTTP completion so only one view probes Yahoo.
        count_event(f"yahoo_metadata.{diagnostic_operation}.lookup")
        with ExitStack() as stack:
            with measure("external_data", f"yahoo_metadata_lock_wait[{diagnostic_operation}]"):
                stack.enter_context(self._lock)
            now = self._clock()
            entry = self._successes.get(key)
            if entry and now - entry[0] < ttl:
                self._counts["cache_hits"] += 1
                count_event(f"yahoo_metadata.{diagnostic_operation}.cache_hit")
                return {"ok": True, "status": "available", "data": deepcopy(entry[2]),
                        "fetched_at": entry[1], "stale": False}
            if now < self._retry_after:
                self._counts["blocked"] += 1
                count_event(f"yahoo_metadata.{diagnostic_operation}.blocked")
                result = self._unavailable(key, "rate_limited", allow_stale)
                result["cooldown_remaining"] = round(self._retry_after - now)
                return result
            failure = self._failures.get(key)
            if failure and now < failure[0]:
                self._counts["blocked"] += 1
                count_event(f"yahoo_metadata.{diagnostic_operation}.blocked")
                return self._unavailable(key, failure[1], allow_stale)
            delay = self._min_interval - (now - self._last_started)
            if delay > 0:
                with measure("external_data", f"yahoo_metadata_throttle_wait[{diagnostic_operation}]"):
                    self._sleep(delay)
            self._last_started = self._clock()
            self._counts["attempts"] += 1
            count_event(f"yahoo_metadata.{diagnostic_operation}.provider_attempt")
            try:
                with measure("external_data", f"yahoo_metadata_provider[{diagnostic_operation}]"):
                    value = fetch(key[1])
                success = is_success(value)
            except Exception as exc:
                if is_rate_limit_error(exc):
                    self._rate_limit_streak = min(self._rate_limit_streak + 1, 5)
                    pause = min(self._cooldown * 2 ** (self._rate_limit_streak - 1), 1800)
                    self._retry_after = self._clock() + pause
                    self._counts["rate_limits"] += 1
                    count_event(f"yahoo_metadata.{diagnostic_operation}.rate_limit")
                    logging.warning("Yahoo metadata rate limited; pausing requests for %ss", pause)
                    result = self._unavailable(key, "rate_limited", allow_stale)
                    result["cooldown_remaining"] = round(pause)
                    result["provider_called"] = True
                    return result
                success, value, status = False, None, "error"
            else:
                status = "no_data"
            if success:
                fetched_at = datetime.now(timezone.utc).isoformat()
                self._remember(self._successes, key, (self._clock(), fetched_at, deepcopy(value)))
                self._failures.pop(key, None)
                self._rate_limit_streak = 0
                if self._writer is not None:
                    self._writer.submit(key[0], key[1], fetched_at, value)
                return {"ok": True, "status": "available", "data": deepcopy(value),
                        "fetched_at": fetched_at, "stale": False}
            self._remember(self._failures, key, (self._clock() + failure_ttl, status))
            return self._unavailable(key, status, allow_stale)

    def clear_cache(self):
        # Manual refresh must not bypass the provider's active rate limit.
        with self._lock:
            self._successes.clear()
            self._failures.clear()

    def counts(self):
        with self._lock:
            return dict(self._counts)


yahoo_metadata_reader = YahooMetadataReader()
