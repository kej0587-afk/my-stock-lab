"""Owner/account-bound durable Today results. No scoring or expiry policy here.

Only final completed display snapshots are persisted. Optimistic revision checks
prevent a calculation started before another save/clear from replacing it.
"""
from base64 import b64decode, b64encode
from copy import deepcopy
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
from uuid import uuid4
import zlib

import pandas as pd

from stock_lab_core.report_latest import account_key
from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.today_snapshot import decode_snapshot_payload, hydrate_snapshot_payload

TABLE = "today_queue_snapshots"
STATUS_KEY = "_today_durable_snapshot_status"
MAX_RAW_BYTES = 64 * 1024 * 1024
MAX_PACKED_BYTES = 8 * 1024 * 1024
_UNREAD = object()


class SnapshotStoreError(Exception):
    pass


def _error(exc):
    code = getattr(exc, "code", "")
    return SnapshotStoreError("schema_unavailable" if code in {"42P01", "PGRST205", "PGRST204"}
                              else "store_unavailable")


def pack_payload(payload):
    raw = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(raw) > MAX_RAW_BYTES:
        raise SnapshotStoreError("payload_too_large")
    compressed = gzip.compress(raw, mtime=0)
    if len(compressed) > MAX_PACKED_BYTES:
        raise SnapshotStoreError("payload_too_large")
    return {"codec": "json-gzip-v1", "sha256": hashlib.sha256(raw).hexdigest(),
            "raw_bytes": len(raw), "data": b64encode(compressed).decode("ascii")}


def unpack_payload(packed):
    try:
        if (not isinstance(packed, dict) or packed.get("codec") != "json-gzip-v1"
                or type(packed.get("raw_bytes")) is not int
                or not 0 < packed["raw_bytes"] <= MAX_RAW_BYTES
                or not isinstance(packed.get("data"), str)
                or len(packed["data"]) > (MAX_PACKED_BYTES + 2) // 3 * 4):
            raise ValueError()
        compressed = b64decode(packed["data"], validate=True)
        if len(compressed) > MAX_PACKED_BYTES:
            raise ValueError()
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as stream:
            raw = stream.read(packed["raw_bytes"] + 1)
        if len(raw) != packed["raw_bytes"] or hashlib.sha256(raw).hexdigest() != packed.get("sha256"):
            raise ValueError()
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError()
        return payload
    except (ValueError, TypeError, KeyError, OSError, EOFError, zlib.error):
        raise SnapshotStoreError("invalid_payload") from None


class TodaySnapshotIO:
    def __init__(self, state, *, owner, accounts, client, load, save, clear, path=None):
        self.state, self.owner = state, str(owner or "").strip().lower()
        self.account = account_key(accounts)
        self.client = client if self.owner else None
        self.local_load, self.local_save, self.local_clear = load, save, clear
        self.path = path
        self.loaded = _UNREAD
        self.started = _UNREAD

    def _check(self, owner_scope):
        if str(owner_scope or "").strip().lower() != self.owner:
            raise SnapshotStoreError("owner_scope_mismatch")

    def _status(self, status, **metrics):
        self.state[STATUS_KEY] = {"owner_hash": hashlib.sha256(self.owner.encode()).hexdigest(),
                                  "account": self.account, "status": status, **metrics}

    def _read(self):
        try:
            rows = self.client.table(TABLE).select("owner_email,account_key,revision,payload,cleared").eq(
                "owner_email", self.owner).eq("account_key", self.account).limit(1).execute().data
        except Exception as exc:
            raise _error(exc) from None
        if not isinstance(rows, list) or len(rows) > 1:
            raise SnapshotStoreError("invalid_response")
        if not rows:
            return None
        row = rows[0]
        if (not isinstance(row, dict) or row.get("owner_email") != self.owner
                or row.get("account_key") != self.account or not row.get("revision")
                or type(row.get("cleared")) is not bool):
            raise SnapshotStoreError("scope_or_revision_mismatch")
        if (row["cleared"] and row.get("payload") is not None
                or not row["cleared"] and not isinstance(row.get("payload"), dict)):
            raise SnapshotStoreError("invalid_payload")
        return row

    def _write(self, expected, packed, *, cleared=False):
        revision = str(uuid4())
        row = {"owner_email": self.owner, "account_key": self.account, "revision": revision,
               "payload": packed, "cleared": cleared, "updated_at": datetime.now(timezone.utc).isoformat()}
        try:
            query = self.client.table(TABLE)
            if expected is None:
                response = query.insert(row).execute()
            else:
                response = query.update(row).eq("owner_email", self.owner).eq(
                    "account_key", self.account).eq("revision", expected["revision"]).execute()
        except Exception as exc:
            if getattr(exc, "code", "") == "23505":
                raise SnapshotStoreError("write_conflict") from None
            raise _error(exc) from None
        rows = getattr(response, "data", None)
        if (not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict)
                or rows[0].get("owner_email") != self.owner or rows[0].get("account_key") != self.account
                or rows[0].get("revision") != revision or rows[0].get("cleared") is not cleared):
            raise SnapshotStoreError("write_unconfirmed_or_conflict")
        return row

    def begin_calculation(self):
        if self.client is None:
            return
        try:
            self.started = self._read()
        except SnapshotStoreError as exc:
            self._status(str(exc))

    def load(self, *, owner_scope, expected_signature=None):
        self._check(owner_scope)
        if self.client is None:
            return self.local_load(owner_scope=owner_scope, expected_signature=expected_signature)
        if self.loaded is _UNREAD:
            try:
                row = self._read()
                if row is None:
                    self._status("not_saved")
                    self.loaded = self.local_load(owner_scope=owner_scope, expected_signature=None)
                elif row["cleared"]:
                    self.loaded = (pd.DataFrame(), "", "")
                    self._status("cleared")
                else:
                    payload = unpack_payload(row["payload"])
                    decoded = self._validate_complete(payload)
                    self.loaded = decoded
                    self._status("restored", rows=len(decoded[0]), calculated_at=decoded[2],
                                 raw_bytes=row["payload"]["raw_bytes"])
                    try:
                        hydrate_snapshot_payload(payload, owner_scope=self.owner, path=self.path)
                    except (OSError, ValueError):
                        self._status("restored_local_write_failed", rows=len(decoded[0]), calculated_at=decoded[2])
            except SnapshotStoreError as exc:
                self._status(str(exc))
                # Availability fallback uses the unchanged local decoder/expiry gate.
                self.loaded = self.local_load(owner_scope=owner_scope, expected_signature=None)
        frame, sig, at = self.loaded
        if expected_signature is not None and expected_signature != sig:
            return pd.DataFrame(), "", ""
        return frame.copy(deep=True), sig, at

    def _validate_complete(self, payload):
        decoded = decode_snapshot_payload(payload, owner_scope=self.owner)
        frame, sig, at = decoded
        envelope = frame.attrs.get("today_restore_inputs", {})
        inputs = envelope.get("account_inputs") if isinstance(envelope, dict) else None
        accounts = inputs.get("acc_filter") if isinstance(inputs, dict) else None
        if (frame.empty or not sig or not at or not isinstance(envelope, dict)
                or not isinstance(inputs, dict) or accounts is not None and not isinstance(accounts, (list, tuple))
                or not isinstance(frame.attrs.get("today_saved_display"), pd.DataFrame)
                or envelope.get("calculated_at") != at
                or account_key(accounts) != self.account):
            raise SnapshotStoreError("incomplete_or_scope_mismatch")
        return decoded

    def save(self, frame, signature="", last_run="", *, owner_scope):
        self._check(owner_scope)
        payload = self.local_save(frame, signature, last_run, owner_scope=owner_scope)
        if self.client is None or "today_saved_display" not in frame.attrs:
            return
        if payload is None:
            self._status("local_save_failed")
            return
        if self.started is _UNREAD:
            self._status("write_not_started")
            return
        try:
            self._validate_complete(payload)
            packed = pack_payload(payload)
            if self.started and not self.started["cleared"]:
                old = unpack_payload(self.started["payload"])
                if str(old.get("last_run", "")) > str(last_run):
                    raise SnapshotStoreError("older_calculation")
            self.started = self._write(self.started, packed)
            self._status("saved", rows=len(frame), calculated_at=last_run,
                         raw_bytes=packed["raw_bytes"], packed_bytes=len(packed["data"]))
        except (SnapshotStoreError, ValueError, TypeError) as exc:
            self._status(str(exc) if isinstance(exc, SnapshotStoreError) else "invalid_payload")

    def clear(self, *, owner_scope):
        self._check(owner_scope)
        if self.client is not None:
            try:
                self._write(self._read(), None, cleared=True)
                self._status("cleared")
            except SnapshotStoreError as exc:
                self._status(str(exc))
                return False
        self.local_clear(owner_scope=owner_scope)
        self.loaded = (pd.DataFrame(), "", "")
        return True

    def notice(self):
        if self.client is None:
            return ""
        status = self.state.get(STATUS_KEY, {})
        if (status.get("owner_hash") != hashlib.sha256(self.owner.encode()).hexdigest()
                or status.get("account") != self.account):
            return ""
        code = status.get("status")
        if code in {"saved", "restored", "restored_local_write_failed"}:
            label = "영구 저장 완료" if code == "saved" else "영구 저장본 복원"
            suffix = " · 서버 임시파일 쓰기 실패" if code.endswith("failed") else ""
            return f"{label} · {status.get('rows', 0)}종목 · 원계산 {status.get('calculated_at', '')} · 기존 입력·유효기간 검증 적용{suffix}"
        if code == "not_saved":
            return "영구 저장본 없음 · 다음 전체 계산이 끝나면 원입력과 최종 결과를 함께 저장합니다."
        if code == "cleared":
            return "결과 지움 · 이전 영구 저장본은 복원하지 않습니다."
        if code == "schema_unavailable":
            return "영구 저장 미연결 · today_queue_snapshots 테이블 설정 필요 · 현재 서버 저장만 사용"
        return f"영구 저장/복원 확인 필요({code or 'unknown'}) · 서버 저장본만으로 재시작 복원을 보장할 수 없습니다."


register_loaded_source(__name__, __file__)
