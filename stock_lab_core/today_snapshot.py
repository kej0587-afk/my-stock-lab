"""Account-scoped, atomic storage for the last manual Today Queue calculation."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from stock_lab_core.report_build import register_loaded_source
from stock_lab_core.today_restore_inputs import (
    INPUTS_KEY, SCHEMA_VERSION, SAVED_ATTR_KEYS, encode_snapshot_value, decode_snapshot_value,
)

register_loaded_source(__name__, __file__)


TODAY_QUEUE_LOGIC_VERSION = "20261031_consensus_raw_price_v14"
TODAY_QUEUE_SUMMARY_SNAPSHOT_PATH = Path(__file__).resolve().parents[1] / "cache" / "today_queue_summary_snapshot.json"
_LOG = logging.getLogger(__name__)


def _calculation_measurement_id(value):
    # Preserve only the calculation's opaque ID, not the full trace/account data.
    return value if isinstance(value, str) and re.fullmatch(r"[a-fA-F0-9-]{32,36}", value) else ""


def invalidate_incompatible_summary_state(state) -> bool:
    """Drop only derived summary caches when execution validation changes."""
    version_key = "_decision_summary_logic_version"
    if state.get(version_key) == TODAY_QUEUE_LOGIC_VERSION:
        return False
    removed = False
    for key in (
        "dashboard_summary_df", "dashboard_summary_sig", "dashboard_summary_last_run",
        "today_queue_summary_df", "today_queue_summary_sig", "today_queue_summary_last_run",
        "today_queue_summary_last_nonempty_df", "today_queue_summary_last_nonempty_sig",
        "portfolio_today_signal_df",
        "portfolio_dashboard_signal_df",
    ):
        removed = key in state or removed
        state.pop(key, None)
    state[version_key] = TODAY_QUEUE_LOGIC_VERSION
    return removed


def _snapshot_location(path, owner_scope):
    scope = str(owner_scope or "").strip().lower()
    # Unauthenticated sessions must not read or replace a shared personal snapshot.
    if not scope and path is None:
        return None, ""
    base = Path(path) if path is not None else TODAY_QUEUE_SUMMARY_SNAPSHOT_PATH
    owner_hash = hashlib.sha256(scope.encode("utf-8")).hexdigest() if scope else ""
    if owner_hash:
        base = base.with_name(f"{base.stem}_{owner_hash}{base.suffix}")
    return base, owner_hash


def snapshot_storage_notice(*, owner_scope: str = "", path=None) -> str:
    """Explain an empty screen without interpreting absence as changed inputs.

    Reads file metadata only; never loads account contents or changes restoration.
    File presence does not imply a valid or current saved calculation.
    """
    snapshot_path, _ = _snapshot_location(path, owner_scope)
    if snapshot_path is None:
        return ""
    try:
        snapshot_path.stat()
    except FileNotFoundError:
        return ("서버 저장본 없음 · 오늘점검 결과는 현재 서버 임시파일에 저장됩니다. "
                "재배포·재시작으로 파일이 사라지면 이전 결과와 자동후보를 복원할 수 없습니다.")
    except OSError:
        return "서버 저장본 접근 실패 · 입력 변경 여부와 별개로 저장소 확인이 필요합니다."
    return "서버 저장 파일 있음 · 이번 화면에서는 복원되지 않았습니다. 파일 형식·버전·복원 경로 확인이 필요합니다."


def save_today_queue_summary_snapshot(
    summary_df: pd.DataFrame, signature: str = "", last_run: str = "", *,
    path: Path | str | None = None, owner_scope: str = "",
) -> dict | None:
    if not isinstance(summary_df, pd.DataFrame) or summary_df.empty:
        return
    snapshot_path, owner_hash = _snapshot_location(path, owner_scope)
    if snapshot_path is None:
        return
    temporary_path = None
    try:
        previous = {}
        try:
            old = json.loads(snapshot_path.read_text(encoding="utf-8"))
            if old.get("owner_hash") == owner_hash and old.get("version") == TODAY_QUEUE_LOGIC_VERSION:
                old_date = str(old.get("last_run", ""))[:10]
                new_date = str(last_run or "")[:10]
                if old_date and new_date and old_date < new_date:
                    previous = {"data": old.get("data"), "date": old_date}
                else:
                    previous = old.get("previous", {})
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        payload = {
            "version": TODAY_QUEUE_LOGIC_VERSION,
            "owner_hash": owner_hash,
            "signature": str(signature or ""),
            "last_run": str(last_run or ""),
            "saved_at": datetime.now(timezone(timedelta(hours=9))).isoformat(),
            "data": summary_df.to_json(orient="split", force_ascii=False, date_format="iso"),
            "previous": previous,
            "portfolio_signal_attrs": {
                key: summary_df.attrs[key]
                for key in ("portfolio_signal_context", "portfolio_signal_at")
                if isinstance(summary_df.attrs.get(key), str)
            },
            "restore_attrs": encode_snapshot_value({
                key: summary_df.attrs[key] for key in SAVED_ATTR_KEYS if key in summary_df.attrs
            }),
        }
        envelope = summary_df.attrs.get(INPUTS_KEY)
        reference = summary_df.attrs.get("queue_measurement", {})
        identity = _calculation_measurement_id(reference.get("measurement_id")) if isinstance(reference, dict) else ""
        if identity:
            payload["calculation_measurement_id"] = identity
        if isinstance(envelope, dict) and envelope.get("version") == SCHEMA_VERSION:
            # Keep legacy data for previous-date readers; use exact floats/types for new restores.
            exact_frame = summary_df.copy(deep=True)
            exact_frame.attrs = {}
            payload["encoded_frame"] = encode_snapshot_value(exact_frame)
        snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        # A failed or concurrent write must leave readers a complete previous/new file.
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=snapshot_path.parent,
            prefix=f".{snapshot_path.stem}_", suffix=".tmp", delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, snapshot_path)
        return payload
    except (OSError, ValueError, TypeError) as exc:
        _LOG.warning("Today Queue snapshot save failed (%s)", type(exc).__name__)
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError as exc:
                _LOG.warning("Today Queue temporary cleanup failed (%s)", type(exc).__name__)


def load_today_queue_summary_snapshot(
    path: Path | str | None = None, *, owner_scope: str = "",
    expected_signature: str | None = None,
):
    empty = (pd.DataFrame(), "", "")
    snapshot_path, owner_hash = _snapshot_location(path, owner_scope)
    if snapshot_path is None:
        return empty
    try:
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
        return decode_snapshot_payload(payload, owner_scope=owner_scope, expected_signature=expected_signature)
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, TypeError) as exc:
        _LOG.warning("Today Queue snapshot load failed (%s)", type(exc).__name__)
        return empty


def decode_snapshot_payload(payload, *, owner_scope, expected_signature=None):
    """Use the same decoder for local and durable storage; no expiry changes."""
    empty = (pd.DataFrame(), "", "")
    owner_hash = hashlib.sha256(str(owner_scope or "").strip().lower().encode()).hexdigest() if owner_scope else ""
    try:
        if not isinstance(payload, dict) or payload.get("version") != TODAY_QUEUE_LOGIC_VERSION:
            return empty
        if payload.get("owner_hash") != owner_hash:
            return empty
        signature = str(payload.get("signature", ""))
        if expected_signature is not None and signature != expected_signature:
            return empty
        raw_data = payload.get("data")
        if not isinstance(raw_data, str) or not raw_data:
            return empty
        split = json.loads(raw_data)
        if not isinstance(split, dict) or not all(
            isinstance(split.get(key), list) for key in ("columns", "index", "data")
        ):
            raise ValueError("Invalid snapshot frame structure")
        # Reject truncated rows instead of letting pandas fabricate missing cells.
        if len(split["data"]) != len(split["index"]) or any(
            not isinstance(row, list) or len(row) != len(split["columns"])
            for row in split["data"]
        ):
            raise ValueError("Invalid snapshot frame dimensions")
        # Preserve leading-zero domestic ticker strings across JSON restoration.
        frame = pd.read_json(io.StringIO(raw_data), orient="split", dtype=False)
        if "encoded_frame" in payload:
            exact_frame = decode_snapshot_value(payload["encoded_frame"])
            if (not isinstance(exact_frame, pd.DataFrame) or list(exact_frame.columns) != split["columns"]
                    or len(exact_frame) != len(split["index"])):
                raise ValueError("Invalid exact snapshot frame")
            frame = exact_frame
            frame.attrs = {}
        if frame.empty:
            return empty
        metadata = payload.get("portfolio_signal_attrs", {})
        if isinstance(metadata, dict):
            frame.attrs.update({key: metadata[key]
                                for key in ("portfolio_signal_context", "portfolio_signal_at")
                                if isinstance(metadata.get(key), str)})
        if "restore_attrs" in payload:
            try:
                extra = decode_snapshot_value(payload["restore_attrs"])
                if not isinstance(extra, dict) or any(key not in SAVED_ATTR_KEYS for key in extra):
                    raise ValueError("Invalid restore attributes")
                for key, value in extra.items():
                    expected = pd.DataFrame if key == "today_saved_display" else dict
                    if not isinstance(value, expected):
                        raise ValueError("Invalid restore attribute type")
                saved = extra.get("today_saved_display")
                if saved is not None and (
                    "티커" not in frame or "티커" not in saved
                    or saved["티커"].tolist() != frame["티커"].tolist()
                ):
                    raise ValueError("Saved display does not match calculation rows")
                frame.attrs.update(extra)
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
                # Keep the historical raw result readable; reject the entire optional restore route.
                _LOG.warning("Today Queue restore attributes invalid; raw snapshot only")
        identity = _calculation_measurement_id(payload.get("calculation_measurement_id"))
        if identity:
            frame.attrs["queue_measurement"] = {"measurement_id": identity}
        return frame, signature, str(payload.get("last_run", ""))
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError) as exc:
        _LOG.warning("Today Queue snapshot load failed (%s)", type(exc).__name__)
        return empty


def hydrate_snapshot_payload(payload, *, owner_scope, path=None):
    """Atomically materialize an already decoded durable snapshot for local readers."""
    if decode_snapshot_payload(payload, owner_scope=owner_scope)[0].empty:
        raise ValueError("Invalid durable snapshot")
    location, _ = _snapshot_location(path, owner_scope)
    if location is None:
        raise ValueError("Missing snapshot owner")
    location.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=location.parent,
                                         prefix=".today_restore_", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, location)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_previous_today_summary(*, owner_scope="", path=None):
    """Last earlier-date snapshot for this account, never another user's data."""
    snapshot_path, owner_hash = _snapshot_location(path, owner_scope)
    if snapshot_path is None:
        return pd.DataFrame(), ""
    try:
        payload = json.loads(snapshot_path.read_text(encoding="utf-8"))
        if payload.get("owner_hash") != owner_hash or payload.get("version") != TODAY_QUEUE_LOGIC_VERSION:
            return pd.DataFrame(), ""
        previous = payload.get("previous", {})
        if not previous.get("data") or not previous.get("date"):
            return pd.DataFrame(), ""
        return pd.read_json(io.StringIO(previous["data"]), orient="split", dtype=False), str(previous["date"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return pd.DataFrame(), ""


def clear_today_queue_summary_snapshot(path: Path | str | None = None, *, owner_scope: str = "") -> None:
    snapshot_path, _ = _snapshot_location(path, owner_scope)
    if snapshot_path is None:
        return
    try:
        snapshot_path.unlink(missing_ok=True)
    except OSError as exc:
        _LOG.warning("Today Queue snapshot delete failed (%s)", type(exc).__name__)
