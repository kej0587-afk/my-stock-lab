from copy import deepcopy
from functools import partial
from types import SimpleNamespace

import pandas as pd
import pytest

from stock_lab_core.today_snapshot import (
    load_today_queue_summary_snapshot as load_local,
    save_today_queue_summary_snapshot as save_local,
    clear_today_queue_summary_snapshot as clear_local,
)
from stock_lab_core.today_snapshot_store import (
    TodaySnapshotIO, STATUS_KEY, SnapshotStoreError, pack_payload, unpack_payload,
)
from stock_lab_core.today_restore_inputs import encode_snapshot_value
from stock_lab_core.today_queue_session import SUMMARY_KEY, STALE_KEY
from tests.test_today_restore_session import fixture, restore


class DB:
    def __init__(self):
        self.rows, self.reads, self.writes, self.failure = {}, 0, 0, False

    def table(self, name):
        assert name == "today_queue_snapshots"
        return Query(self)


class Query:
    def __init__(self, db):
        self.db, self.filters, self.op, self.row = db, {}, "read", None

    def select(self, columns):
        return self

    def eq(self, name, value):
        self.filters[name] = value
        return self

    def limit(self, n):
        assert n == 1
        return self

    def insert(self, row):
        self.op, self.row = "insert", deepcopy(row)
        return self

    def update(self, row):
        self.op, self.row = "update", deepcopy(row)
        return self

    def execute(self):
        if self.db.failure:
            raise RuntimeError("private backend credentials must not be exposed")
        if self.op == "read":
            self.db.reads += 1
            assert set(self.filters) == {"owner_email", "account_key"}
            row = self.db.rows.get((self.filters["owner_email"], self.filters["account_key"]))
            return SimpleNamespace(data=[deepcopy(row)] if row else [])
        self.db.writes += 1
        key = (self.row["owner_email"], self.row["account_key"])
        old = self.db.rows.get(key)
        if self.op == "insert" and old:
            exc = RuntimeError("duplicate")
            exc.code = "23505"
            raise exc
        if self.op == "update":
            assert set(self.filters) == {"owner_email", "account_key", "revision"}
            if not old or any(old[k] != v for k, v in self.filters.items()):
                return SimpleNamespace(data=[])
        self.db.rows[key] = deepcopy(self.row)
        return SimpleNamespace(data=[deepcopy(self.row)])


def adapter(tmp_path, db, state=None, *, owner="user", accounts=()):
    state = state if state is not None else {}
    path = tmp_path / "snapshot.json"
    return TodaySnapshotIO(state, owner=owner, accounts=accounts, client=db, path=path,
                           load=partial(load_local, path=path), save=partial(save_local, path=path),
                           clear=partial(clear_local, path=path))


def completed(tmp_path, age=0):
    base, auto, _, _, sig, at, load = fixture(tmp_path, age=age)
    frame = load(owner_scope="user")[0]
    return base, auto, frame, sig, at


def persist(io, frame, sig, at):
    io.begin_calculation()
    io.save(frame, sig, at, owner_scope="user")
    assert io.state[STATUS_KEY]["status"] == "saved"


def test_fresh_server_restores_exact_104_original_inputs_display_and_amounts(tmp_path):
    base, auto, frame, sig, at = completed(tmp_path / "original")
    db = DB()
    first = adapter(tmp_path / "server1", db)
    persist(first, frame, sig, at)
    state = {}
    second = adapter(tmp_path / "server2", db, state)
    restored = restore(state, base, second.load)
    assert restored == (base + auto, auto)
    assert len(state[SUMMARY_KEY]) == 104
    pd.testing.assert_frame_equal(state[SUMMARY_KEY], frame, check_exact=True)
    assert encode_snapshot_value(state[SUMMARY_KEY].attrs) == encode_snapshot_value(frame.attrs)
    assert state["today_queue_summary_last_run"] == at
    assert second.load(owner_scope="user")[1:] == (sig, at)
    assert db.reads == 2  # calculation generation + one cold load, no repeated remote load
    assert "104종목" in second.notice()
    assert second.load(owner_scope="user", expected_signature="changed")[0].empty
    local = load_local(path=tmp_path / "server2/snapshot.json", owner_scope="user")[0]
    pd.testing.assert_frame_equal(local, frame, check_exact=True)


@pytest.mark.parametrize("change", ["expired", "watch", "account_context"])
def test_existing_expiry_and_input_guards_still_reject(tmp_path, change):
    base, auto, frame, sig, at = completed(tmp_path / "source", age=121 if change == "expired" else 0)
    db = DB()
    persist(adapter(tmp_path / "server1", db), frame, sig, at)
    state = {}
    restored = restore(state, base[:-1] if change == "watch" else base,
                       adapter(tmp_path / "server2", db, state).load,
                       context="changed" if change == "account_context" else "account-context")
    assert restored is None
    assert STALE_KEY in state[SUMMARY_KEY].attrs
    assert len(state[SUMMARY_KEY]) == 104


def test_partial_failed_and_unstarted_calculation_do_not_overwrite(tmp_path):
    _, _, frame, sig, at = completed(tmp_path / "source")
    db = DB()
    io = adapter(tmp_path / "server", db)
    raw = frame.copy(deep=True)
    raw.attrs.pop("today_saved_display")
    io.begin_calculation()
    io.save(raw, sig, at, owner_scope="user")
    assert db.writes == 0
    persist(io, frame, sig, at)
    old = deepcopy(db.rows)
    fresh = adapter(tmp_path / "other", db)
    fresh.save(frame, sig, at, owner_scope="user")
    assert fresh.state[STATUS_KEY]["status"] == "write_not_started"
    assert db.rows == old


def test_owner_account_and_foreign_response_isolation(tmp_path):
    _, _, frame, sig, at = completed(tmp_path / "source")
    db = DB()
    persist(adapter(tmp_path / "server", db), frame, sig, at)
    assert adapter(tmp_path / "different-owner", db, owner="other").load(owner_scope="other")[0].empty
    assert adapter(tmp_path / "different-account", db, accounts=["other"]).load(owner_scope="user")[0].empty
    io = adapter(tmp_path / "new", db)
    with pytest.raises(SnapshotStoreError, match="owner_scope_mismatch"):
        io.load(owner_scope="other")
    row = next(iter(db.rows.values()))
    row["owner_email"] = "wrong"
    assert io.load(owner_scope="user")[0].empty
    assert io.state[STATUS_KEY]["status"] == "scope_or_revision_mismatch"


@pytest.mark.parametrize("initial", [True, False])
def test_concurrent_save_conflict_preserves_first_writer(tmp_path, initial):
    _, _, frame, sig, at = completed(tmp_path / "source")
    db = DB()
    if initial:
        persist(adapter(tmp_path / "initial", db), frame, sig, at)
    a, b = adapter(tmp_path / "a", db), adapter(tmp_path / "b", db)
    a.begin_calculation()
    b.begin_calculation()
    a.save(frame, sig, at, owner_scope="user")
    saved = deepcopy(db.rows)
    b.save(frame, sig, at, owner_scope="user")
    assert "conflict" in b.state[STATUS_KEY]["status"]
    assert db.rows == saved


def test_clear_tombstone_blocks_old_local_file_and_inflight_save(tmp_path):
    _, _, frame, sig, at = completed(tmp_path / "source")
    db = DB()
    a, b = adapter(tmp_path / "a", db), adapter(tmp_path / "b", db)
    persist(a, frame, sig, at)
    b.begin_calculation()
    assert a.clear(owner_scope="user")
    b.save(frame, sig, at, owner_scope="user")
    assert "conflict" in b.state[STATUS_KEY]["status"]
    # b's local file survives, but an authoritative tombstone must suppress it.
    assert adapter(tmp_path / "b", db).load(owner_scope="user")[0].empty
    persist(adapter(tmp_path / "new-calculation", db), frame, sig, at)
    assert not adapter(tmp_path / "new-server", db).load(owner_scope="user")[0].empty


def test_failure_is_visible_and_clear_failure_preserves_local(tmp_path):
    _, _, frame, sig, at = completed(tmp_path / "source")
    db = DB()
    io = adapter(tmp_path / "server", db)
    persist(io, frame, sig, at)
    db.failure = True
    assert not io.clear(owner_scope="user")
    assert not load_local(path=tmp_path / "server/snapshot.json", owner_scope="user")[0].empty
    next_io = adapter(tmp_path / "server", db)
    assert not next_io.load(owner_scope="user")[0].empty
    assert "store_unavailable" in next_io.notice()
    assert "credentials" not in next_io.notice()


@pytest.mark.parametrize("damage", ["checksum", "size", "base64", "codec"])
def test_codec_rejects_corruption(damage):
    packed = pack_payload({"example": "값", "number": 1.12345678912345})
    assert unpack_payload(packed) == {"example": "값", "number": 1.12345678912345}
    if damage == "checksum":
        packed["sha256"] = "0" * 64
    elif damage == "size":
        packed["raw_bytes"] = 1
    elif damage == "base64":
        packed["data"] = "!invalid!"
    else:
        packed["codec"] = "pickle"
    with pytest.raises(SnapshotStoreError):
        unpack_payload(packed)


def test_sql_is_private_and_has_no_destructive_account_operations():
    from pathlib import Path
    sql = (Path(__file__).resolve().parents[1] / "docs/20261128_today_queue_snapshots.sql").read_text()
    assert "force row level security" in sql
    assert "from public, anon, authenticated" in sql
    assert "grant select, insert, update" in sql
    assert "drop table" not in sql.lower() and "delete from" not in sql.lower()


@pytest.mark.parametrize("broken", [None, [], {"acc_filter": 3}])
def test_malformed_account_inputs_fail_closed_without_ui_exception(tmp_path, broken):
    _, _, frame, sig, at = completed(tmp_path / "source")
    frame.attrs["today_restore_inputs"]["account_inputs"] = broken
    io = adapter(tmp_path / "server", DB())
    io.begin_calculation()
    io.save(frame, sig, at, owner_scope="user")
    assert io.state[STATUS_KEY]["status"] == "incomplete_or_scope_mismatch"
    assert not io.client.rows


def test_missing_remote_payload_is_reported_not_raised(tmp_path):
    _, _, frame, sig, at = completed(tmp_path / "source")
    db = DB()
    persist(adapter(tmp_path / "server1", db), frame, sig, at)
    next(iter(db.rows.values())).pop("payload")
    fresh = adapter(tmp_path / "server2", db)
    assert fresh.load(owner_scope="user")[0].empty
    assert fresh.state[STATUS_KEY]["status"] == "invalid_payload"
