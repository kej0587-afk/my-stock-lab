"""Original R/R rule parity, price provenance and restart-safe review packets."""
import ast
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

import numpy as np
import pytest

from stock_lab_core.formatters import finite_num, format_rr_ratio
from stock_lab_core.rr_check_rule import build_rr_check_row, capture_rr_check_inputs, replay_rr_check
from stock_lab_core.final_check_review import build_final_check_review, replay_final_check_review, _json
from stock_lab_core.today_restore_inputs import encode_snapshot_value, decode_snapshot_value
from stock_lab_core.today_result_observation import capture_observation_inputs
from tests.test_final_check_review import frames


def values(**changes):
    result = dict(cur_p=100., rr_stop=90., rr_target=120., rr_ratio=99., workflow_rr=2.,
                rr_target_is_projection=False, rr_target_source='차트 구조: 최근 내부고점',
                rr_stop_source='변동성 손절: 현재가 - 2ATR', workflow_kind='차트구조')
    result.update(changes)
    return result


def export(inputs):
    raw, shown, env = frames()
    env['rr_check_inputs'] = inputs
    before = encode_snapshot_value(raw)
    text = build_final_check_review(raw, shown).iloc[0]['재검증입력']
    assert encode_snapshot_value(raw) == before
    return text


@pytest.fixture(scope='module')
def original_block():
    source = subprocess.check_output(['git', 'show', '354966f8:app.py'], encoding='utf-8-sig')
    fn = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef)
              and n.name == 'build_pre_buy_final_checks')
    return next(n for n in fn.body if isinstance(n, ast.If)
                and ast.unparse(n.test) == 'finite_num(rr_ratio)')


@pytest.mark.parametrize('ratio', [None, np.nan, np.inf, 0., .99, .9999999, 1., 1.499999, 1.5, 2.])
@pytest.mark.parametrize('projection', [False, True])
def test_original_status_and_text_unchanged(original_block, ratio, projection):
    rows = []
    ns = dict(rr_ratio=ratio, c={'rr_target_is_projection': projection}, finite_num=finite_num,
              format_rr_ratio=format_rr_ratio, add_check=lambda k,s,t: rows.append(dict(점검항목=k, 상태=s, 해석=t)))
    exec(compile(ast.Module(body=[deepcopy(original_block)], type_ignores=[]), '<old-rr>', 'exec'), ns)
    assert build_rr_check_row(rr_ratio=ratio, target_is_projection=projection) == rows[0]


@pytest.mark.parametrize('projection,expected', [(False, '통과'), (True, '주의')])
def test_actual_workflow_ratio_precedes_engine_ratio_and_keeps_target_type(projection, expected, monkeypatch):
    data = values(); data['rr_target_is_projection'] = np.bool_(projection)
    data['workflow_kind'] = '추세청산'  # independent of whether price target is projected
    monkeypatch.setattr(socket.socket, 'connect', lambda *a: pytest.fail('network forbidden'))
    result = replay_final_check_review(export(data))
    rr = result['rr_check']
    assert rr['status'] == 'R/R 산식·규칙 재현' and rr['recomputed_ratio'] == 2
    assert rr['row']['상태'] == expected and rr['ratio_source'] == 'workflow_rr'
    assert rr['basis']['rr_ratio'] == 99 and rr['basis']['workflow_kind'] == '추세청산'
    assert result['execution_allowed'] is None


@pytest.mark.parametrize('key,bad', [('cur_p',None),('cur_p',True),('rr_stop',100),('rr_stop',0),
    ('rr_target',100),('rr_target',np.inf),('workflow_rr',None),('workflow_rr',1.99),
    ('rr_target_is_projection','False'),('rr_target_is_projection',0),('rr_target_source','')])
def test_invalid_missing_and_disagreeing_prices_do_not_grant_check(key,bad):
    data = values(); data[key] = bad
    rr = replay_final_check_review(export(data))['rr_check']
    assert rr['status'] == '미확인' and rr['row'] is None


@pytest.mark.parametrize('key', ['cur_p','rr_stop','rr_target','rr_target_is_projection','rr_target_source'])
def test_absent_evidence_stays_absent(key):
    data = values(); del data[key]
    result = replay_final_check_review(export(data))
    assert result['rr_check']['status'] == '미확인'
    assert key not in result['rr_check']['basis']
    assert result['execution_allowed'] is None


def test_absent_workflow_ratio_uses_original_fallback_but_null_does_not():
    data = values(); del data['workflow_rr']; data['rr_ratio'] = 2.
    assert replay_rr_check(data)['ratio_source'] == 'rr_ratio'
    assert replay_rr_check(data)['status'] == 'R/R 산식·규칙 재현'
    data['workflow_rr'] = np.nan
    assert replay_rr_check(data)['status'] == '미확인'


def test_capture_exact_sources_without_rounded_or_private_table_fields():
    c = values(); c['private'] = 'PRIVATE_ACCOUNT'
    workflow = {'RR값':2., 'R/R':'rounded', 'R/R성격':'추세청산', 'R/R출처':'차트 구조', 'owner':'PRIVATE_OWNER'}
    record = {'post': c, 'rr_check_inputs': capture_rr_check_inputs(c, workflow)}
    envelope = capture_observation_inputs({'TEST':record}, cash=1,reserve=0,fx=1,macro=5,mode='test')['TEST']
    assert envelope['rr_check_inputs']['workflow_rr'] == 2.
    c['cur_p'] = 999
    assert envelope['rr_check_inputs']['cur_p'] == 100
    text = export(dict(envelope['rr_check_inputs'], account_id='PRIVATE_ACCOUNT'))
    assert 'PRIVATE_' not in text and 'rounded' not in text
    del record['rr_check_inputs']
    legacy = capture_observation_inputs({'TEST':record},cash=1,reserve=0,fx=1,macro=5,mode='test')['TEST']
    assert legacy['rr_check_inputs'] == {}  # do not infer old inputs from post


def test_actual_app_sink_retains_price_and_workflow_without_changing_row():
    fn = next(n for n in ast.parse(Path('app.py').read_text(encoding='utf-8-sig')).body
              if isinstance(n, ast.FunctionDef) and n.name == '_compute_summary_item')
    capture = next(n for n in fn.body if isinstance(n, ast.If)
                   and '_record_sink[tkr] =' in ast.unparse(n))
    row = {'최종게이트': '방어우선', '최종매수금액': 0, '재무점수': 4}
    c = values(); c.pop('workflow_rr'); c.pop('workflow_kind')
    workflow = {'RR값': 2., 'R/R성격': '추세청산', 'R/R출처': '차트 구조'}
    ns = dict(_record_sink={}, tkr='TEST', row=row, engine_view={}, c=c, workflow=workflow,
              has_p=False, branch_trace={}, is_etf=False, f_score=4, financial_meta={}, summary_sideways_product=False)
    before = deepcopy((row, c, workflow))
    exec(compile(ast.Module(body=[capture], type_ignores=[]), '<actual-rr-sink>', 'exec'), ns)
    inputs = ns['_record_sink']['TEST']['rr_check_inputs']
    assert inputs['rr_ratio'] == 99 and inputs['workflow_rr'] == 2
    assert inputs['cur_p'] == 100 and inputs['rr_stop'] == 90 and inputs['rr_target'] == 120
    assert inputs['workflow_kind'] == '추세청산'
    assert replay_rr_check(inputs)['row']['상태'] == '통과'
    assert (row, c, workflow) == before


def test_real_storage_and_expected_result_integrity(tmp_path):
    from stock_lab_core.today_snapshot import save_today_queue_summary_snapshot, decode_snapshot_payload
    from stock_lab_core.today_snapshot_store import pack_payload, unpack_payload
    raw, shown, env = frames(); env['rr_check_inputs'] = values()
    before = build_final_check_review(raw,shown).iloc[0]['재검증입력']
    payload = save_today_queue_summary_snapshot(raw,'fixed','2026-11-29 15:00',path=tmp_path/'snapshot.json',owner_scope='test')
    restored,_,_ = decode_snapshot_payload(unpack_payload(pack_payload(payload)),owner_scope='test')
    assert before == build_final_check_review(restored,shown).iloc[0]['재검증입력']
    packet = json.loads(before); body = decode_snapshot_value(packet['payload'])
    body['inputs']['envelope']['rr_check_inputs']['rr_target_is_projection'] = True
    packet['payload'] = encode_snapshot_value(body)
    packet['sha256'] = hashlib.sha256(_json(packet['payload']).encode()).hexdigest()
    assert 'R/R 산식·규칙 결과 불일치' in replay_final_check_review(_json(packet))['reason']
    raw['가격신선도'] = shown['가격신선도'] = 'stale'
    held = replay_final_check_review(build_final_check_review(raw,shown).iloc[0]['재검증입력'])
    assert held['status'] == '미확인' and held['rr_check']['row'] is None


@pytest.mark.parametrize('seed',['1','2'])
def test_actual_export_survives_a_new_process(seed):
    code = 'import sys,json; from stock_lab_core.final_check_review import replay_final_check_review; print(json.dumps(replay_final_check_review(sys.stdin.read()),ensure_ascii=False))'
    run = subprocess.run([sys.executable,'-X','utf8','-c',code], input=export(values()), encoding='utf8',
                         capture_output=True, check=True, env=dict(os.environ,PYTHONHASHSEED=seed))
    replay = json.loads(run.stdout)
    assert replay['status'] == '부분체크 일치' and replay['rr_check']['row']['상태'] == '통과'
    assert replay['execution_allowed'] is None
