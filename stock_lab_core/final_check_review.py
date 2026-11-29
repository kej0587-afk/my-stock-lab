"""Portable, allowlisted historical inputs for partial final checks. No I/O/orders."""
from collections import Counter
from functools import lru_cache
import hashlib
import inspect
import json
import re
import types

import numpy as np
import pandas as pd

from stock_lab_core import final_check_rows, today_result_observation as observation
from stock_lab_core.financial_check_rule import build_financial_check_row
from stock_lab_core.rr_check_rule import RR_FIELDS, replay_rr_check
from stock_lab_core.extended_check_review import (
    DECISION_FIELDS as EXTENDED_DECISION_FIELDS, WORKFLOW_FIELDS as EXTENDED_WORKFLOW_FIELDS,
    OUTER_FIELDS as EXTENDED_OUTER_FIELDS, replay_extended_check,
)
from stock_lab_core.portfolio import portfolio_flow_ticker_key
from stock_lab_core.today_restore_inputs import encode_snapshot_value, decode_snapshot_value
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)
SCHEMA = 'final-check-review/v1'
FILE = '14_final_check_replay.csv'
MAX_BYTES = 100_000
DECISION_FIELDS = frozenset(('core_dca_rate dd day_ret mfi rsi pct_b live_gap_shock '
    'structure_risk bucket trend rs_label mtf_bias_label mtf_bias_text core_dca_label '
    'target_w current_w buy_amt effective_total_asset').split())
OUTER_FIELDS = frozenset(('price_input_id has_pos macro cash_input_krw '
    'reserve_input_krw fx_input').split())
ROW_FIELDS = frozenset(('가격입력ID 계산시각 가격자료기준일 지표마지막봉 가격신선도 데이터상태').split())
FINANCIAL_FIELDS = frozenset(('is_etf fin_score source auto_score manual_score '
                              '재무자료상태 재무자료기간 재무계산시각').split())
# Free account objects, names, emails, account IDs, signatures and branch locals
# never enter this format. These fields are generated scalars, not user notes.
_PRIVATE_TEXT = re.compile(r'@|https?://|[A-Za-z]:[\\/]|\\\\|\b(?:bearer|password|secret|token)\b|\d{6,}', re.I)
_ID = re.compile(r'[A-Za-z0-9_.:-]{1,128}\Z')
_TIME = re.compile(r'[0-9T: .+Z-]{8,40}(?: KST| UTC)?\Z')


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _code(value):
    # marshal encodes process-dependent string sharing; canonical values do not.
    if isinstance(value, types.CodeType):
        return {key: _code(getattr(value, key)) for key in (
            'co_code', 'co_consts', 'co_names', 'co_varnames', 'co_freevars', 'co_cellvars',
            'co_argcount', 'co_posonlyargcount', 'co_kwonlyargcount', 'co_flags')}
    if isinstance(value, bytes):
        return {'bytes': value.hex()}
    if isinstance(value, tuple):
        return [_code(v) for v in value]
    if isinstance(value, frozenset):
        return {'frozenset': sorted(_json(_code(v)) for v in value)}
    if value is Ellipsis:
        return {'ellipsis': True}
    return value


@lru_cache(maxsize=1)
def implementation_id():
    """Loaded function identities, independent of checkout location; no disk reads."""
    pending = [observation.replay_retained_final_checks, observation.retained_final_check_inputs,
               final_check_rows.build_risk_check_rows, final_check_rows.build_portfolio_check_rows,
               replay_financial_check, build_financial_check_row, replay_rr_check, replay_extended_check]
    seen = {}
    while pending:
        fn = pending.pop()
        name = fn.__module__ + '.' + fn.__qualname__
        if name in seen:
            continue
        seen[name] = fn
        for key in fn.__code__.co_names:
            value = fn.__globals__.get(key)
            if inspect.isfunction(value) and value.__module__.startswith('stock_lab_core.'):
                pending.append(value)
    digest = hashlib.sha256()
    for name, fn in sorted(seen.items()):
        digest.update(name.encode())
        digest.update(_json(_code(fn.__code__)).encode())
        digest.update(_json(encode_snapshot_value((fn.__defaults__, fn.__kwdefaults__))).encode())
    digest.update(_json([observation.FULL_CHECK_GAPS, observation.UNVERIFIED]).encode())
    return digest.hexdigest()


def _scalar(key, value):
    if isinstance(value, np.generic):
        native = value.item()
    else:
        native = value
    if native is None or native is pd.NA or native is pd.NaT:
        return value
    if isinstance(native, (bool, int, float)):
        return value
    if not isinstance(native, str) or len(native) > 500:
        raise ValueError('unsupported scalar')
    if key == 'price_input_id' or key == '가격입력ID':
        valid = bool(_ID.fullmatch(native))
    elif key in ('계산시각', '가격자료기준일', '지표마지막봉', 'calculation_at'):
        valid = bool(_TIME.fullmatch(native))
    else:
        valid = not _PRIVATE_TEXT.search(native)
    if not valid:
        raise ValueError('private or invalid text')
    return value


def _pick(data, fields):
    return {key: _scalar(key, data[key]) for key in sorted(fields) if key in data}


def _extended_inputs(data, *, validate=False):
    if not isinstance(data, dict):
        raise ValueError('invalid extended input')
    if not data:
        return {}
    fields = EXTENDED_OUTER_FIELDS | {'schema', 'workflow_stage'}
    if validate and set(data) - (fields | {'decision', 'workflow'}):
        raise ValueError('unexpected extended field')
    result = _pick(data, fields)
    for key, allowed in (('decision', EXTENDED_DECISION_FIELDS), ('workflow', EXTENDED_WORKFLOW_FIELDS)):
        source = data.get(key, {})
        if not isinstance(source, dict) or (validate and set(source) - allowed):
            raise ValueError('invalid extended section')
        result[key] = _pick(source, allowed)
    return result


def replay_financial_check(inputs):
    """Replay the stored score rule, not score computation or full execution approval."""
    # Snapshot codec retains dict insertion order: stable across Python hash seeds/reboots.
    basis = {key: inputs[key] for key in sorted(FINANCIAL_FIELDS - {'is_etf', 'fin_score'}) if key in inputs}
    missing = [key for key in ('재무자료상태', '재무자료기간', '재무계산시각')
               if not isinstance(inputs.get(key), str) or not inputs[key].strip()
               or '미저장' in inputs[key] or '미확인' in inputs[key]]
    result = dict(status='미확인', row=None, basis=basis, basis_missing=missing,
                  reason='당시 is_etf/fin_score 미보존 또는 부적합 · 현재 값 대체 없음')
    flag, score = inputs.get('is_etf'), inputs.get('fin_score')
    if not isinstance(flag, (bool, np.bool_)):
        return result
    if not bool(flag):
        try:
            if isinstance(score, (bool, np.bool_)) or not np.isfinite(float(score)):
                return result
            int(score)  # exactly the precision rule's conversion, not float-string coercion
        except (TypeError, ValueError, OverflowError):
            return result
    return dict(result, status='재무/상품 규칙 재현',
                row=build_financial_check_row(is_etf=flag, fin_score=score),
                reason='당시 적용 점수/상품 규칙만 재현 · 재무 산식·최신성·전체 실행 허용 검증 아님')


def _eligibility(row, envelope):
    if not row.get('가격입력ID') or envelope.get('price_input_id') != row['가격입력ID']:
        return '가격입력ID 불일치/미보존'
    if not row.get('계산시각') or not row.get('가격자료기준일'):
        return '원계산 시각/기준일 미보존'
    if (row.get('가격신선도') != 'current' or row.get('지표마지막봉') != row['가격자료기준일']
            or row.get('데이터상태') not in ('OK', 'NORMAL', '정상')):
        return '원계산 당시 자료 정합성 미확인'
    return ''


def build_final_check_review(original, displayed):
    """Use only explicitly supplied pre-display inputs; never borrow session/latest data."""
    original = original if isinstance(original, pd.DataFrame) else pd.DataFrame()
    raw_rows = original.to_dict('records')
    keys = [portfolio_flow_ticker_key(row.get('티커')) for row in raw_rows]
    counts = Counter(keys)
    sources = dict(zip(keys, raw_rows))
    shown = displayed.to_dict('records')
    shown_counts = Counter(portfolio_flow_ticker_key(row.get('티커')) for row in shown)
    envelopes = original.attrs.get(observation.INPUTS_KEY, {})
    envelopes = envelopes if isinstance(envelopes, dict) else {}
    reference = original.attrs.get('queue_measurement', {})
    measurement_id = reference.get('measurement_id') if isinstance(reference, dict) else None
    if not isinstance(measurement_id, str) or not re.fullmatch(r'[a-fA-F0-9-]{32,36}', measurement_id):
        measurement_id = None
    rows = []
    for index, row in enumerate(shown):
        ticker = str(row.get('티커', ''))
        item = {'사례ID': f'R{index + 1:04d}', '티커': ticker if re.fullmatch(r'[A-Za-z0-9.^=_-]{1,24}', ticker) else '',
                '보존상태': '미확인', '사유': '원입력 미보존', '재검증입력': ''}
        key = portfolio_flow_ticker_key(ticker)
        raw, envelope = sources.get(key), envelopes.get(key)
        if not item['티커'] or counts[key] != 1 or shown_counts[key] != 1 or not isinstance(envelope, dict):
            rows.append(item)
            continue
        if (not isinstance(row.get('점검입력맥락'), str) or row['점검입력맥락'] != '일치'
                or any(not isinstance(raw.get(f), str) or not raw[f]
                       or not isinstance(row.get(f), str) or row[f] != raw[f]
                for f in ('계산시각', '가격입력ID', '가격자료기준일'))):
            item['사유'] = '계산/가격/입력맥락 불일치'
            rows.append(item)
            continue
        try:
            clean = _pick(envelope, OUTER_FIELDS)
            clean['decision'] = _pick(envelope.get('decision', {}), DECISION_FIELDS)
            clean['financial_check_inputs'] = _pick(envelope.get('financial_check_inputs', {}), FINANCIAL_FIELDS)
            clean['rr_check_inputs'] = _pick(envelope.get('rr_check_inputs', {}), RR_FIELDS)
            clean['extended_check_inputs'] = _extended_inputs(envelope.get('extended_check_inputs', {}))
            inputs = {'row': _pick(raw, ROW_FIELDS), 'envelope': clean}
            reason = _eligibility(inputs['row'], clean)
            # A missing field stays missing. Do not normalize/round/default inputs.
            expected = observation.replay_retained_final_checks(clean, inputs['row']) if not reason else None
            financial_expected = replay_financial_check(clean['financial_check_inputs']) if not reason else None
            rr_expected = replay_rr_check(clean['rr_check_inputs']) if not reason else None
            extended_expected = replay_extended_check(clean['extended_check_inputs']) if not reason else None
            payload = encode_snapshot_value({'inputs': inputs, 'expected': expected, 'financial_expected': financial_expected,
                'rr_expected': rr_expected,
                'extended_expected': extended_expected,
                'calculation': {'measurement_id': measurement_id, 'row_calculated_at': inputs['row'].get('계산시각')}})
            packet = {'schema': SCHEMA, 'implementation': implementation_id(), 'payload': payload,
                      'sha256': hashlib.sha256(_json(payload).encode()).hexdigest()}
            text = _json(packet)
            if len(text.encode()) > MAX_BYTES:
                raise ValueError('too large')
            item.update(보존상태='보존 · 부분체크 전용', 사유=reason or observation.FULL_CHECK_GAPS, 재검증입력=text)
        except (ValueError, TypeError, AttributeError, OverflowError):
            item['사유'] = '허용 필드 형식/개인정보 검사 미통과'
        rows.append(item)
    return pd.DataFrame(rows, columns=['사례ID', '티커', '보존상태', '사유', '재검증입력'])


def replay_final_check_review(text):
    """Offline verification only. Never grants execution or changes saved results."""
    result = {'status': '미확인', 'checks': [], 'verified': [], 'execution_allowed': None,
              'financial_check': replay_financial_check({}),
              'rr_check': replay_rr_check({}),
              'extended_check': replay_extended_check({}),
              'reason': '원입력 미보존/형식 오류'}
    try:
        if not isinstance(text, str) or len(text.encode()) > MAX_BYTES:
            return result
        packet = json.loads(text)
        if packet['schema'] != SCHEMA or packet['sha256'] != hashlib.sha256(_json(packet['payload']).encode()).hexdigest():
            return result
        if packet['implementation'] != implementation_id():
            return dict(result, reason='재검증 코드 버전 불일치')
        decoded = decode_snapshot_value(packet['payload'])
        inputs = decoded['inputs']
        row, envelope = inputs['row'], inputs['envelope']
        if (set(row) - ROW_FIELDS or set(envelope) - (OUTER_FIELDS | {'decision', 'financial_check_inputs', 'rr_check_inputs', 'extended_check_inputs'})
                or set(envelope['decision']) - DECISION_FIELDS):
            return result
        financial = envelope.get('financial_check_inputs', {})
        if not isinstance(financial, dict) or set(financial) - FINANCIAL_FIELDS:
            return result
        _pick(financial, FINANCIAL_FIELDS)
        rr_inputs = envelope.get('rr_check_inputs', {})
        if not isinstance(rr_inputs, dict) or set(rr_inputs) - RR_FIELDS:
            return result
        _pick(rr_inputs, RR_FIELDS)
        extended_inputs = _extended_inputs(envelope.get('extended_check_inputs', {}), validate=True)
        _pick(row, ROW_FIELDS)
        _pick(envelope, OUTER_FIELDS)
        _pick(envelope['decision'], DECISION_FIELDS)
        reason = _eligibility(row, envelope)
        if reason:
            return dict(result, reason=reason)
        checks, verified, gaps = observation.replay_retained_final_checks(envelope, row)
        if encode_snapshot_value((checks, verified, gaps)) != encode_snapshot_value(decoded['expected']):
            return dict(result, reason='저장 당시 부분체크 결과 불일치')
        financial_result = replay_financial_check(financial)
        if encode_snapshot_value(financial_result) != encode_snapshot_value(decoded.get('financial_expected')):
            return dict(result, reason='저장 당시 재무/상품 규칙 결과 불일치')
        rr_result = replay_rr_check(rr_inputs)
        if encode_snapshot_value(rr_result) != encode_snapshot_value(decoded.get('rr_expected')):
            return dict(result, reason='저장 당시 R/R 산식·규칙 결과 불일치')
        extended_result = replay_extended_check(extended_inputs)
        if encode_snapshot_value(extended_result) != encode_snapshot_value(decoded.get('extended_expected')):
            return dict(result, reason='저장 당시 상품·횡보·단계별 workflow 결과 불일치')
        return dict(result, status='부분체크 일치' if verified else '미확인', checks=checks, verified=verified,
                    financial_check=financial_result, rr_check=rr_result, extended_check=extended_result, reason=gaps)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return result
