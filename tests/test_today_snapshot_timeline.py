"""Read-only rendering cannot renew calculation time, durable revision or TTL."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone, timedelta
from types import SimpleNamespace

from stock_lab_core import today_queue_session as session
from stock_lab_core import today_restore_inputs as inputs
from stock_lab_core import today_snapshot as local
from stock_lab_core import today_snapshot_store as durable
from stock_lab_core.today_restore_session import save_completed_display
from tests import test_today_restore_session as fixtures
from tests.test_today_snapshot_store import DB, adapter, completed, persist


class Clock(datetime):
    value = datetime(2026, 11, 28, 21, 18, tzinfo=timezone(timedelta(hours=9)))

    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(cls.value.timestamp(), tz)


def freeze(monkeypatch, hour, minute):
    Clock.value = Clock.value.replace(hour=hour, minute=minute)
    for module in (session, inputs, local, durable, fixtures):
        monkeypatch.setattr(module, "datetime", Clock)


def finalize(state, frame, sig, io, run=False):
    return session.finalize_summary(state, frame, sig, run, "user",
        dedupe_dashboard_summary_df=lambda df: df.copy(), save_today_queue_summary_snapshot=io.save)


def test_repeated_render_and_new_browser_do_not_write_or_renew_expiry(tmp_path, monkeypatch):
    freeze(monkeypatch, 21, 18)
    base, _, frame, sig, at = completed(tmp_path / "original")
    db = DB()
    persist(adapter(tmp_path / "first", db), frame, sig, at)
    original = deepcopy(db.rows)
    for hour, minute in [(21, 37), (22, 19), (23, 17)]:
        freeze(monkeypatch, hour, minute)
        state = {}
        io = adapter(tmp_path / f"browser-{hour}-{minute}", db, state)
        assert fixtures.restore(state, base, io.load)
        for _ in range(2):
            result = finalize(state, state[session.SUMMARY_KEY], sig, io)
            assert not result.attrs.get(session.STALE_KEY)
        assert state[session.LAST_RUN_KEY] == at
        assert state.get("_today_full_calculation_count", 0) == 0
        assert db.rows == original  # payload.saved_at, updated_at and revision all unchanged
        assert db.writes == 1
    freeze(monkeypatch, 23, 19)
    state = {}
    io = adapter(tmp_path / "expired", db, state)
    assert fixtures.restore(state, base, io.load) is None
    assert "2시간 경과" in state[session.SUMMARY_KEY].attrs[session.STALE_KEY]
    assert db.rows == original
    assert db.writes == 1


def test_calculation_changes_generation_but_old_session_render_cannot_overwrite(tmp_path, monkeypatch):
    freeze(monkeypatch, 21, 18)
    base, auto, frame, sig, at = completed(tmp_path / "original")
    db = DB()
    persist(adapter(tmp_path / "first", db), frame, sig, at)
    old_state = {}
    old_io = adapter(tmp_path / "old-session", db, old_state)
    assert fixtures.restore(old_state, base, old_io.load)
    old_revision = next(iter(db.rows.values()))["revision"]
    for hour, minute in [(21, 37), (22, 19)]:
        freeze(monkeypatch, hour, minute)
        # A fresh session presses calculate: the same callbacks used by the UI.
        state = {}
        io = adapter(tmp_path / f"calculation-{minute}", db, state)
        ui = SimpleNamespace(session_state=state, info=lambda *a: None,
            spinner=lambda *a: nullcontext())
        calls = []
        def calculate(*args):
            calls.append(args)
            state["_today_full_calculation_count"] = state.get("_today_full_calculation_count", 0) + 1
            return frame.copy(deep=True)
        io.begin_calculation()
        result, _, new_sig = session.refresh_today_summary(ui, "계좌", base, False, "test",
            build_today_queue_items=lambda items: base + auto,
            refresh_today_market_flow_snapshot=None, build_today_queue_items_with_flow_candidates=None,
            build_today_queue_signature=lambda *a, **k: sig,
            calculate_fresh_summary=calculate, measure=lambda *a: nullcontext())
        assert len(calls) == state["_today_full_calculation_count"] == 1
        expected_at = f"2026-11-28 {hour:02}:{minute:02}"
        assert state[session.LAST_RUN_KEY] == expected_at
        finalize(state, result, new_sig, io, run=True)
        save_completed_display(state, result, result, signature=sig, owner="user", save=io.save)
        row = next(iter(db.rows.values()))
        payload = durable.unpack_payload(row["payload"])
        assert payload["last_run"] == expected_at
        assert payload["saved_at"] == Clock.value.isoformat()
        assert row["updated_at"] == Clock.value.astimezone(timezone.utc).isoformat()
        assert row["revision"] != old_revision
        old_revision = row["revision"]
        before = deepcopy(db.rows)
        finalize(old_state, old_state[session.SUMMARY_KEY], sig, old_io)
        assert db.rows == before
        assert old_state[session.LAST_RUN_KEY] == at
