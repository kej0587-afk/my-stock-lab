"""Read-only capture of real 오늘 점검 engine inputs for refactor parity (calc_scores S1-S5, 2026-11-30).

Off unless ``STOCK_LAB_ENGINE_CAPTURE_DIR`` is set (never set on Streamlit Cloud). When on, every
``calc_scores_and_decision`` call made by ``_compute_summary_item`` is recorded to one pickle per ticker:
- the exact positional/keyword inputs (price frame, prepared live-indicator context, macro snapshot,
  account weights/amounts as passed), deep-copied before the call;
- the result of each outside read the engine makes (RS, RS slope, benchmark info, sector flow state,
  missing-macro components, the clock-dependent live rebound text and live-quote decision), in call order;
- the returned dict and the opt-in branch trace;
- the downstream steps that consume the engine dict in the Today item (higher-timeframe guard, the two
  leveraged overrides with their watch-row reads, the decision workflow that carries the gate), with
  their other inputs and outputs.
Nothing is written anywhere else and no decision value is changed: each proxy returns exactly what the
real function returned. While capture is on, every Supabase write (REST/RPC/storage, not sign-in) is
refused and logged to ``blocked_writes.jsonl`` so a local capture run cannot change stored values. The folder must be inside a ``cache`` directory (Git-ignored) because the
records hold account weights and amounts. Replay: ``scripts/replay_engine_inputs.py``.
"""
import copy
import datetime as _dt
import json
import os
import pickle
import subprocess
import sys
import threading
from pathlib import Path

from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)

ENV = "STOCK_LAB_ENGINE_CAPTURE_DIR"
SCHEMA = "engine-input-capture/v1"
ENGINE = "calc_scores_and_decision"
CALLER = "_compute_summary_item"
# Outside reads made inside the engine (app globals), and inside a module the engine calls.
# The account reads (holdings table and cash/reserve in session state) are included so a replay never
# depends on the replaying machine's account; cash/reserve are only read when Today passes no snapshot.
# The display-name lookup (cache/network) feeds the benchmark lookup's arguments, so it is recorded too.
ENGINE_READS = ("get_rs_score", "get_rs_slope", "get_auto_benchmark_info", "get_sector_flow_state",
                "current_macro_missing_components", "build_live_rebound_context",
                "get_effective_weights", "get_effective_bucket",
                "get_cash_available_for_dca", "get_reserve_available_for_crash_buy",
                "resolve_display_name_for_ticker")
MODULE_READS = (("stock_lab_core.decision_inputs", "prepare_decision_quote_context"),)
# Steps after the engine in the Today item, and the outside read they make.
DOWNSTREAM = ("apply_precision_mtf_decision_guard", "apply_leveraged_dca_dashboard_override",
              "apply_leveraged_precision_decision_override", "build_decision_workflow")
# The L3 read rebuilds the cycle from 5y daily history (ticker, axis, SPY) and reads the stored L3 record and
# this month's planned DCA (account); added after the first office-PC run showed two leveraged rows whose
# downstream output could not be reproduced without them (2026-11-30).
DOWNSTREAM_READS = ("build_leveraged_precision_watch_rows", "load_price_df", "load_leverage_dca_record",
                    "current_month_monthly_plan_krw")
KST = _dt.timezone(_dt.timedelta(hours=9))

_tls = threading.local()
_lock = threading.Lock()
_state = {"run_dir": None, "seq": 0, "module_patched": False}


def _now():
    now = _dt.datetime.now(_dt.timezone.utc)
    return {"utc": now.isoformat(), "kst": now.astimezone(KST).isoformat()}


def _error(exc):
    return {"type": type(exc).__name__, "text": str(exc)[:500]}


class CallableRef:
    """Picklable stand-in for a function argument (Streamlit runs app.py as __main__, so functions
    cannot be pickled by reference); replay resolves it to the app attribute of the same name."""

    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return f"CallableRef({self.name!r})"


def _snapshot(value):
    """Deep copy with top-level function arguments replaced by ``CallableRef``."""
    if callable(value) and getattr(value, "__name__", None) and not isinstance(value, type):
        return CallableRef(getattr(value, "__name__"))
    if isinstance(value, dict):
        return {k: _snapshot(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(_snapshot(v) for v in value)
    return copy.deepcopy(value)


def _brief(args, kwargs):
    """Short argument text for checking the replay order; values themselves are not needed."""
    def one(value):
        text = repr(value) if isinstance(value, (str, int, float, bool, type(None))) else type(value).__name__
        return text[:80]
    return [one(a) for a in args] + [f"{k}={one(v)}" for k, v in sorted(kwargs.items())]


def _proxy(name, function):
    if getattr(function, "_engine_capture_proxy", False):
        return function

    def proxy(*args, **kwargs):
        record = getattr(_tls, "record", None)
        if record is None or getattr(_tls, "inside", False):
            return function(*args, **kwargs)
        _tls.inside = True
        try:
            result = function(*args, **kwargs)
        except Exception as exc:
            record["reads"].append({"name": name, "args": _brief(args, kwargs), "status": "raise",
                                    "error": _error(exc), "at": _now()})
            raise
        finally:
            _tls.inside = False
        record["reads"].append({"name": name, "args": _brief(args, kwargs), "status": "ok",
                                "result": copy.deepcopy(result), "at": _now()})
        return result

    proxy._engine_capture_proxy = True
    proxy.__wrapped__ = function
    return proxy


def _caller_is_today(depth=2):
    try:
        return sys._getframe(depth).f_code.co_name == CALLER
    except ValueError:
        return False


def _run_dir():
    with _lock:
        if _state["run_dir"] is None:
            base = Path(os.environ[ENV]).resolve()
            if "cache" not in base.parts:
                raise RuntimeError(f"{ENV} must be inside a Git-ignored 'cache' folder: {base}")
            stamp = _dt.datetime.now(KST).strftime("%Y%m%d_%H%M%S")
            run = base / f"run_{stamp}_{os.getpid()}"
            run.mkdir(parents=True, exist_ok=True)
            root = Path(__file__).resolve().parents[1]
            try:
                commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, encoding="utf-8").strip()
            except Exception:  # noqa: BLE001 - recorded as unknown, never guessed
                commit = "미확인"
            (run / "manifest.json").write_text(json.dumps({
                "schema": SCHEMA, "started": _now(), "commit": commit, "python": sys.version,
                "engine_reads": ENGINE_READS, "module_reads": MODULE_READS, "downstream": DOWNSTREAM,
                "downstream_reads": DOWNSTREAM_READS,
                "note": "개인 검토 자료: 계좌 비중·금액 포함. Git에 올리지 않음.",
            }, ensure_ascii=False, indent=1), encoding="utf-8")
            _state["run_dir"] = run
        return _state["run_dir"]


def _write(item):
    run = _run_dir()
    with _lock:
        if "file" not in item:
            _state["seq"] += 1
            safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(item.get("ticker", "")))
            item["file"] = f"{_state['seq']:04d}_{safe}.pkl"
    with open(run / item["file"], "wb") as handle:
        pickle.dump(item, handle, protocol=pickle.HIGHEST_PROTOCOL)


def _wrap_engine(function):
    if getattr(function, "_engine_capture_wrapper", False):
        return function

    def engine(*args, **kwargs):
        if not _caller_is_today():
            return function(*args, **kwargs)
        sink = kwargs.get("_observation_sink")
        inputs = {k: v for k, v in kwargs.items() if k != "_observation_sink"}
        item = {"schema": SCHEMA, "ticker": kwargs.get("ticker", args[1] if len(args) > 1 else ""),
                "thread": threading.current_thread().name, "called_at": _now(),
                "args": _snapshot(args), "kwargs": _snapshot(inputs),
                "sink_given": isinstance(sink, dict), "reads": [], "downstream": []}
        _tls.record, _tls.item = item, None
        try:
            result = function(*args, **kwargs)
        except Exception as exc:
            item.update(status="raise", error=_error(exc))
            raise
        else:
            item.update(status="ok", result=copy.deepcopy(result),
                        sink=copy.deepcopy(sink) if isinstance(sink, dict) else None)
            return result
        finally:
            _tls.record, _tls.item = None, item
            _write(item)

    engine._engine_capture_wrapper = True
    engine.__wrapped__ = function
    return engine


def _wrap_downstream(name, function):
    if getattr(function, "_engine_capture_wrapper", False):
        return function

    def step(*args, **kwargs):
        item = getattr(_tls, "item", None)
        if item is None or not _caller_is_today():
            return function(*args, **kwargs)
        stage = {"name": name, "args": _snapshot(args), "kwargs": _snapshot(kwargs), "reads": []}
        _tls.record = stage
        try:
            result = function(*args, **kwargs)
        except Exception as exc:
            stage.update(status="raise", error=_error(exc))
            raise
        else:
            stage.update(status="ok", result=copy.deepcopy(result))
            return result
        finally:
            _tls.record = None
            item["downstream"].append(stage)
            _write(item)
            if name == DOWNSTREAM[-1]:
                _tls.item = None

    step._engine_capture_wrapper = True
    step.__wrapped__ = function
    return step


_READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _block_remote_writes():
    """Capture runs must not change stored values: refuse every non-read request to Supabase (REST, RPC,
    storage) except sign-in, and log the refused method and path (no query, no body) in the run folder.
    The request raises, so the app shows its usual save failure instead of a fake success."""
    import httpx

    def guard(original):
        def send(self, request, *args, **kwargs):
            url = request.url
            if (str(url.host).endswith(".supabase.co") and request.method.upper() not in _READ_METHODS
                    and not str(url.path).startswith("/auth/")):
                entry = {"method": request.method, "path": str(url.path), "at": _now()}
                log = _run_dir() / "blocked_writes.jsonl"
                try:
                    with _lock, open(log, "a", encoding="utf-8") as handle:
                        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
                finally:
                    raise RuntimeError(f"engine capture: Supabase write blocked ({request.method} {url.path})")
            return original(self, request, *args, **kwargs)
        send._engine_capture_guard = True
        return send

    for client in (httpx.Client, httpx.AsyncClient):
        if not getattr(client.send, "_engine_capture_guard", False):
            client.send = guard(client.send)


def refuse_writes_when_capturing():
    """Called at app import, before any page code can save; no-op when capture is off."""
    if os.environ.get(ENV):
        _block_remote_writes()
        return True
    return False


def install_engine_input_capture(app_globals):
    """Wrap the engine, its outside reads and the downstream Today steps in ``app_globals``; no-op when off."""
    if not os.environ.get(ENV):
        return False
    _block_remote_writes()
    for name in ENGINE_READS + DOWNSTREAM_READS:
        app_globals[name] = _proxy(name, app_globals[name])
    if not _state["module_patched"]:
        import importlib
        for module_name, attr in MODULE_READS:
            module = importlib.import_module(module_name)
            setattr(module, attr, _proxy(attr, getattr(module, attr)))
        _state["module_patched"] = True
    app_globals[ENGINE] = _wrap_engine(app_globals[ENGINE])
    for name in DOWNSTREAM:
        app_globals[name] = _wrap_downstream(name, app_globals[name])
    return True
