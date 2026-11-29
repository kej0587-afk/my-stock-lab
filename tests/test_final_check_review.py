from copy import deepcopy
import ast
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import MagicMock
import zipfile

import numpy as np
import pandas as pd
import pytest

from stock_lab_core.final_check_review import FILE, build_final_check_review, replay_final_check_review
from stock_lab_core.today_result_observation import INPUTS_KEY, replay_retained_final_checks
from stock_lab_core.today_restore_inputs import encode_snapshot_value, decode_snapshot_value
from tests.test_retained_final_check_inputs import retained
from tests.test_today_result_observation import observe


def frames(**changes):
    raw, envelope = retained(**changes)
    raw.attrs[INPUTS_KEY] = {'EXAMPLE': envelope}
    return raw, observe(raw), envelope


def test_roundtrip_preserves_original_checks_types_and_no_permission(monkeypatch):
    raw, shown, envelope = frames(structure_risk=np.bool_(True), mfi=np.float64(55))
    before = encode_snapshot_value(raw)
    monkeypatch.setattr(socket.socket, 'connect', lambda *a: pytest.fail('network forbidden'))
    exported = build_final_check_review(raw, shown)
    encoded_csv = exported.to_csv(index=False)
    loaded = pd.read_csv(io.StringIO(encoded_csv), keep_default_na=False)
    text = loaded.iloc[0]['재검증입력']
    result = replay_final_check_review(text)
    expected = replay_retained_final_checks(envelope, raw.iloc[0].to_dict())
    assert result['status'] == '부분체크 일치'
    assert (result['checks'], result['verified'], result['reason']) == expected
    assert result['execution_allowed'] is None
    restored = decode_snapshot_value(json.loads(text)['payload'])
    assert isinstance(restored['inputs']['envelope']['decision']['structure_risk'], np.bool_)
    assert encode_snapshot_value(raw) == before


def test_unknown_private_keys_and_entire_account_objects_never_exported():
    raw, shown, env = frames()
    raw.attrs.update(owner_email='PRIVATE_EMAIL', watchlist=['PRIVATE_WATCH'])
    env.update(owner='PRIVATE_OWNER', branch_trace={'private': 'PRIVATE_TRACE'}, account_number='PRIVATE_ACCOUNT')
    env['decision']['notes'] = 'PRIVATE_NOTE'
    shown['종목명'] = 'PRIVATE_NAME'
    text = build_final_check_review(raw, shown).to_csv(index=False)
    assert 'PRIVATE_' not in text
    assert replay_final_check_review(build_final_check_review(raw, shown).iloc[0]['재검증입력'])['status'] == '부분체크 일치'


def test_snapshot_restore_preserves_exact_export_and_missing_inputs_stay_missing():
    raw, shown, env = frames(structure_risk=np.bool_(False))
    del env['decision']['buy_amt']
    restored = decode_snapshot_value(encode_snapshot_value(raw))
    before = build_final_check_review(raw, shown)
    after = build_final_check_review(restored, shown)
    pd.testing.assert_frame_equal(before, after)
    result = replay_final_check_review(after.iloc[0]['재검증입력'])
    assert 'buy_amt' in result['reason'] and result['execution_allowed'] is None


def test_only_original_measurement_id_is_retained_not_account_or_latest_trace():
    raw, shown, _ = frames()
    raw.attrs['queue_measurement'] = {'measurement_id': 'a' * 32, 'owner_email': 'PRIVATE_EMAIL'}
    shown.attrs['queue_measurement'] = {'measurement_id': 'b' * 32}
    text = build_final_check_review(raw, shown).iloc[0]['재검증입력']
    decoded = decode_snapshot_value(json.loads(text)['payload'])
    assert decoded['calculation']['measurement_id'] == 'a' * 32
    assert decoded['calculation']['row_calculated_at'] == raw.iloc[0]['계산시각']
    assert 'PRIVATE_EMAIL' not in text
    raw.attrs['queue_measurement']['measurement_id'] = 'person@example.com'
    text = build_final_check_review(raw, shown).iloc[0]['재검증입력']
    assert decode_snapshot_value(json.loads(text)['payload'])['calculation']['measurement_id'] is None


def test_actual_durable_snapshot_path_preserves_exact_review_packet(tmp_path, monkeypatch):
    from stock_lab_core.today_snapshot import save_today_queue_summary_snapshot, decode_snapshot_payload
    from stock_lab_core.today_snapshot_store import pack_payload, unpack_payload
    from stock_lab_core.today_restore_inputs import INPUTS_KEY, SCHEMA_VERSION
    monkeypatch.setattr(socket.socket, 'connect', lambda *a: pytest.fail('network forbidden'))
    raw, shown, _ = frames(structure_risk=np.bool_(True))
    raw.attrs[INPUTS_KEY] = {'version': SCHEMA_VERSION}
    raw.attrs['queue_measurement'] = {'measurement_id': 'a' * 32, 'owner_email': 'PRIVATE_EMAIL',
                                    'measurement_status': 'running', 'trace': 'PRIVATE_TRACE'}
    before = build_final_check_review(raw, shown)
    payload = save_today_queue_summary_snapshot(raw, 'signature', '2026-11-29 13:43',
                                               path=tmp_path/'snapshot.json', owner_scope='synthetic')
    assert payload['calculation_measurement_id'] == 'a' * 32
    assert 'PRIVATE_' not in json.dumps(payload)
    # The durable store compression/JSON boundary, not just the generic frame codec.
    packed = pack_payload(payload)
    restored, sig, at = decode_snapshot_payload(unpack_payload(packed), owner_scope='synthetic')
    assert sig == 'signature' and at == '2026-11-29 13:43'
    assert restored.attrs['queue_measurement'] == {'measurement_id': 'a' * 32}
    pd.testing.assert_frame_equal(raw, restored)
    pd.testing.assert_frame_equal(before, build_final_check_review(restored, shown))
    assert replay_final_check_review(before.iloc[0]['재검증입력'])['status'] == '부분체크 일치'


@pytest.mark.parametrize('identity', [None, '', 'person@example.com', {'token': 'PRIVATE_TOKEN'}, 'invalid'])
def test_snapshot_invalid_or_legacy_measurement_id_is_not_inferred(tmp_path, identity):
    from stock_lab_core.today_snapshot import save_today_queue_summary_snapshot, decode_snapshot_payload
    raw, shown, _ = frames()
    raw.attrs['queue_measurement'] = {'measurement_id': identity}
    payload = save_today_queue_summary_snapshot(raw, 'signature', '2026-11-29 13:43',
                                               path=tmp_path/'snapshot.json', owner_scope='synthetic')
    assert 'calculation_measurement_id' not in payload
    payload['calculation_measurement_id'] = identity
    restored, _, _ = decode_snapshot_payload(payload, owner_scope='synthetic')
    assert 'queue_measurement' not in restored.attrs
    packet = build_final_check_review(restored, shown).iloc[0]['재검증입력']
    assert decode_snapshot_value(json.loads(packet)['payload'])['calculation']['measurement_id'] is None


@pytest.mark.parametrize('value', ['person@example.com', 'https://private.example', 'Bearer secret', '01012345678'])
def test_private_text_in_allowed_field_withholds_packet(value):
    raw, shown, env = frames()
    env['decision']['mtf_bias_text'] = value
    row = build_final_check_review(raw, shown).iloc[0]
    assert row['재검증입력'] == ''
    assert value not in row.to_json(force_ascii=False)


@pytest.mark.parametrize('kind', ['legacy', 'changed_context', 'identity', 'duplicate', 'null_time', 'stale', 'missing_field'])
def test_missing_and_mismatched_input_is_never_inferred(kind):
    raw, shown, env = frames()
    if kind == 'legacy':
        raw.attrs.pop(INPUTS_KEY)
    elif kind == 'changed_context':
        shown['점검입력맥락'] = '미확인/불일치'
    elif kind == 'identity':
        env['price_input_id'] = 'another'
    elif kind == 'duplicate':
        raw = pd.concat([raw, raw])
    elif kind == 'null_time':
        raw['계산시각'] = pd.NA
    elif kind == 'stale':
        raw['가격신선도'] = 'stale'
    else:
        del env['decision']['structure_risk']
    exported = build_final_check_review(raw, shown)
    result = replay_final_check_review(exported.iloc[0]['재검증입력'])
    assert result['execution_allowed'] is None
    if kind == 'missing_field':
        assert not any(c['점검항목'] == '구조/추세' for c in result['checks'])
        assert 'structure_risk' in result['reason']
    else:
        assert result['status'] == '미확인' and result['checks'] == []


@pytest.mark.parametrize('kind', ['hash', 'code', 'schema', 'invalid', 'oversize'])
def test_corrupt_or_different_implementation_refused(kind):
    raw, shown, _ = frames()
    text = build_final_check_review(raw, shown).iloc[0]['재검증입력']
    packet = json.loads(text)
    if kind in ('hash', 'code', 'schema'):
        packet[{'hash': 'sha256', 'code': 'implementation', 'schema': 'schema'}[kind]] = 'bad'
        text = json.dumps(packet)
    else:
        text = 'x' * (100_001 if kind == 'oversize' else 1)
    assert replay_final_check_review(text)['status'] == '미확인'


def test_app_zip_roundtrip_and_cli_use_same_input_without_altering_existing_csv(app_module, monkeypatch, tmp_path):
    raw, shown, _ = frames()
    before = encode_snapshot_value(raw)
    monkeypatch.setattr(app_module, 'st', MagicMock())
    exports = []
    for original in (None, raw):
        app_module.render_today_review_export_download(shown, original_summary=original)
        exports.append(app_module.st.download_button.call_args.kwargs['data'])
    with zipfile.ZipFile(io.BytesIO(exports[0])) as old, zipfile.ZipFile(io.BytesIO(exports[1])) as new:
        for name in old.namelist():
            if name not in (FILE, '_manifest.csv'):
                assert old.read(name) == new.read(name)
        frame = pd.read_csv(io.BytesIO(new.read(FILE)), keep_default_na=False)
        assert replay_final_check_review(frame.iloc[0]['재검증입력'])['status'] == '부분체크 일치'
        assert FILE in pd.read_csv(io.BytesIO(new.read('_manifest.csv')))['file'].tolist()
    archive, output = tmp_path/'review.zip', tmp_path/'result.csv'
    archive.write_bytes(exports[1])
    run = subprocess.run([sys.executable, '-X', 'utf8', 'scripts/replay_final_check_review.py',
                          str(archive), '--output', str(output)], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    result = pd.read_csv(output)
    assert result.iloc[0]['재검증'] == '부분체크 일치'
    assert result.iloc[0]['실행가능'] == '미확인'
    assert encode_snapshot_value(raw) == before


def test_old_export_csv_unchanged_except_new_evidence_notes_and_manifest(app_module, monkeypatch):
    raw, shown, _ = frames()
    ui = MagicMock()
    monkeypatch.setattr(app_module, 'st', ui)
    old_source = subprocess.check_output(['git', 'show', '96f3de43:app.py'], encoding='utf-8')
    fn = next(n for n in ast.parse(old_source).body if isinstance(n, ast.FunctionDef)
              and n.name == 'render_today_review_export_download')
    env = dict(vars(app_module))
    exec(compile(ast.Module(body=[fn], type_ignores=[]), '<original-export>', 'exec'), env)
    env[fn.name](shown)
    old_bytes = ui.download_button.call_args.kwargs['data']
    app_module.render_today_review_export_download(shown, original_summary=raw)
    new_bytes = ui.download_button.call_args.kwargs['data']
    with zipfile.ZipFile(io.BytesIO(old_bytes)) as old, zipfile.ZipFile(io.BytesIO(new_bytes)) as new:
        assert set(new.namelist()) - set(old.namelist()) == {FILE}
        for name in old.namelist():
            if name not in ('_notes.csv', '_manifest.csv'):
                assert old.read(name) == new.read(name), name
