"""Financial rule parity and original-input retention, never order permission."""
import ast
from copy import deepcopy
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import numpy as np
import pytest

from stock_lab_core.final_check_review import build_final_check_review, replay_final_check_review
from stock_lab_core.today_restore_inputs import encode_snapshot_value, decode_snapshot_value
from stock_lab_core.today_result_observation import capture_observation_inputs, INPUTS_KEY
from tests.test_final_check_review import frames


def packet(financial):
    raw, shown, env = frames()
    env['financial_check_inputs'] = financial
    before = encode_snapshot_value(raw)
    restored = decode_snapshot_value(before)
    exported = build_final_check_review(restored, shown)
    assert encode_snapshot_value(raw) == before
    return exported.iloc[0]['재검증입력']


@pytest.mark.parametrize('is_etf,score', [(False, n) for n in (0, 1, 2, 2.9, 3, 3.9, 4, 5, '3')]
                         + [(True, None), (True, 0), (np.bool_(True), np.nan)])
def test_rule_matches_immutable_app_block(is_etf, score, monkeypatch):
    from stock_lab_core.financial_check_rule import build_financial_check_row
    source = subprocess.check_output(['git', 'show', '3c8b6c3f:app.py'], encoding='utf-8-sig')
    fn = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)
              and n.name == 'build_pre_buy_final_checks')
    block = next(n for n in fn.body if isinstance(n, ast.If) and ast.dump(n.test) == ast.dump(ast.Name(id='is_etf', ctx=ast.Load())))
    expected = []
    ns = dict(is_etf=is_etf, fin_score=score,
              add_check=lambda category, status, detail: expected.append(dict(점검항목=category, 상태=status, 해석=detail)))
    exec(compile(ast.Module(body=[block], type_ignores=[]), '<original-financial-rule>', 'exec'), ns)
    assert build_financial_check_row(is_etf=is_etf, fin_score=score) == expected[0]
    monkeypatch.setattr(socket.socket, 'connect', lambda *a: pytest.fail('no network'))
    result = replay_final_check_review(packet(dict(is_etf=is_etf, fin_score=score)))
    assert result['financial_check']['row'] == expected[0]
    assert result['execution_allowed'] is None
    assert result['financial_check']['status'] == '재무/상품 규칙 재현'
    assert result['financial_check']['basis_missing']  # rule match is not financial-data validation


@pytest.mark.parametrize('values', [{}, {'fin_score': 4}, {'is_etf': 'False', 'fin_score': 4},
    {'is_etf': 0, 'fin_score': 4}, {'is_etf': False}, {'is_etf': False, 'fin_score': None},
    {'is_etf': False, 'fin_score': True}, {'is_etf': False, 'fin_score': float('nan')},
    {'is_etf': False, 'fin_score': float('inf')}, {'is_etf': False, 'fin_score': '3.9'}])
def test_missing_invalid_input_does_not_infer_a_financial_pass(values):
    result = replay_final_check_review(packet(values))
    assert result['financial_check']['status'] == '미확인'
    assert result['financial_check']['row'] is None
    assert result['execution_allowed'] is None


def test_capture_uses_actual_call_inputs_not_post_score_or_display_inference():
    basis = {'재무자료상태': '자동 미계산 · 수동/임시 점수', '재무자료기간': '분기 2026-09-30',
             '재무계산시각': '2026-11-29T01:00:00+00:00'}
    explicit = dict(is_etf=False, fin_score=2, **basis, source='manual', manual_score=2)
    record = {'post': {'fin_score': 4, 'is_etf': True}, 'financial_check_inputs': explicit,
              'row': {'가격입력ID': 'fixed'}, 'has_pos': False}
    before = deepcopy(record)
    env = capture_observation_inputs({'TEST': record}, cash=1, reserve=0, fx=1, macro=5, mode='test')['TEST']
    assert env['financial_check_inputs'] == explicit and record == before
    explicit['fin_score'] = 4
    assert env['financial_check_inputs']['fin_score'] == 2
    del record['financial_check_inputs']
    legacy = capture_observation_inputs({'TEST': record}, cash=1, reserve=0, fx=1, macro=5, mode='test')['TEST']
    assert legacy['financial_check_inputs'] == {}
    result = replay_final_check_review(packet(env['financial_check_inputs']))
    assert result['financial_check']['row']['상태'] == '차단'
    assert result['financial_check']['basis'] == dict(basis, source='manual', manual_score=2)
    assert not result['financial_check']['basis_missing']


def test_private_metadata_excluded_and_stale_replay_stays_unknown():
    values = dict(is_etf=False, fin_score=2, owner_email='PRIVATE_EMAIL', notes={'secret': 'PRIVATE_SECRET'})
    text = packet(values)
    assert 'PRIVATE_' not in text
    raw, shown, env = frames()
    env['financial_check_inputs'] = values
    raw['가격신선도'] = shown['가격신선도'] = 'stale'
    result = replay_final_check_review(build_final_check_review(raw, shown).iloc[0]['재검증입력'])
    assert result['status'] == '미확인'
    assert result['financial_check']['row'] is None


def test_actual_app_capture_is_bound_to_call_arguments():
    # Compile the actual sink assignment only; no full account or fin_meta retained.
    fn = next(n for n in ast.parse(Path('app.py').read_text(encoding='utf-8-sig')).body
              if isinstance(n, ast.FunctionDef) and n.name == '_compute_summary_item')
    capture = next(n for n in fn.body if isinstance(n, ast.If)
                   and '_record_sink[tkr] =' in ast.unparse(n))
    ns = dict(_record_sink={}, tkr='TEST', row={}, engine_view={}, c={'input_basis': {
        '재무자료상태': 'stored', '재무자료기간': '분기 2026-09-30', '재무계산시각': '2026-11-29',
        'private': 'PRIVATE_BASIS'}}, workflow={}, summary_sideways_product=False, has_p=False, branch_trace={}, is_etf=False, f_score=2,
        financial_meta={'source': 'manual', 'auto_score': None, 'manual_score': 2, 'notes': 'PRIVATE_META'})
    exec(compile(ast.Module(body=[capture], type_ignores=[]), '<actual-sink>', 'exec'), ns)
    saved = ns['_record_sink']['TEST']['financial_check_inputs']
    assert saved['is_etf'] is False and saved['fin_score'] == 2
    assert saved['manual_score'] == 2 and 'PRIVATE_' not in json.dumps(saved)


def test_financial_inputs_survive_real_durable_storage(tmp_path):
    from stock_lab_core.today_snapshot import save_today_queue_summary_snapshot, decode_snapshot_payload
    from stock_lab_core.today_snapshot_store import pack_payload, unpack_payload
    raw, shown, env = frames()
    env['financial_check_inputs'] = dict(is_etf=np.bool_(False), fin_score=np.int64(2),
        source='manual', manual_score=2, 재무자료상태='자동 미계산 · 수동/임시 점수',
        재무자료기간='분기 2026-09-30', 재무계산시각='2026-11-29T01:00:00+00:00')
    before = build_final_check_review(raw, shown).iloc[0]['재검증입력']
    payload = save_today_queue_summary_snapshot(raw, 'synthetic', '2026-11-29 13:55',
        path=tmp_path/'snapshot.json', owner_scope='synthetic')
    restored, _, _ = decode_snapshot_payload(unpack_payload(pack_payload(payload)), owner_scope='synthetic')
    after = build_final_check_review(restored, shown).iloc[0]['재검증입력']
    assert before == after
    assert replay_final_check_review(after)['financial_check']['row']['상태'] == '차단'


def test_financial_expected_mismatch_and_legacy_input_remain_unknown():
    import hashlib
    from stock_lab_core.final_check_review import _json
    data = json.loads(packet(dict(is_etf=False, fin_score=2)))
    body = decode_snapshot_value(data['payload'])
    body['inputs']['envelope']['financial_check_inputs']['fin_score'] = 4
    data['payload'] = encode_snapshot_value(body)
    data['sha256'] = hashlib.sha256(_json(data['payload']).encode()).hexdigest()
    result = replay_final_check_review(_json(data))
    assert result['status'] == '미확인' and result['financial_check']['row'] is None
    assert '결과 불일치' in result['reason']
    raw, shown, env = frames()
    assert 'fin_score' not in env['financial_check_inputs']
    legacy = replay_final_check_review(build_final_check_review(raw, shown).iloc[0]['재검증입력'])
    assert legacy['financial_check']['status'] == '미확인' and legacy['execution_allowed'] is None


@pytest.mark.parametrize('seed', ['1', '2'])
def test_same_packet_replays_after_process_restart(seed):
    text = packet(dict(is_etf=False, fin_score=2, source='manual', manual_score=2,
        재무자료상태='stored', 재무자료기간='분기 2026-09-30', 재무계산시각='2026-11-29'))
    code = ('import json,sys; from stock_lab_core.final_check_review import replay_final_check_review; '
            'print(json.dumps(replay_final_check_review(sys.stdin.read()),ensure_ascii=False))')
    result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code], input=text,
        encoding='utf8', capture_output=True, env=dict(os.environ, PYTHONHASHSEED=seed), check=True)
    restored = json.loads(result.stdout)
    assert restored['status'] == '부분체크 일치'
    assert restored['financial_check']['row']['상태'] == '차단'
    assert restored['execution_allowed'] is None
