"""Existing precision R/R rule and read-only replay of retained price inputs."""
import math

import numpy as np

from stock_lab_core.formatters import clean_float, finite_num, format_rr_ratio
from stock_lab_core.report_build import register_loaded_source

register_loaded_source(__name__, __file__)

PRICE_FIELDS = ('cur_p', 'rr_stop', 'rr_target', 'rr_ratio', 'rr_target_is_projection',
                'rr_target_source', 'rr_stop_source')
RR_FIELDS = frozenset((*PRICE_FIELDS, 'workflow_rr', 'workflow_kind', 'workflow_target_source'))


def capture_rr_check_inputs(decision, workflow):
    """Only actual call values, not rounded table text, session state or new prices."""
    captured = {key: decision[key] for key in PRICE_FIELDS if key in decision}
    for source, target in (('RR값', 'workflow_rr'), ('R/R성격', 'workflow_kind'),
                           ('R/R출처', 'workflow_target_source')):
        if source in workflow:
            captured[target] = workflow[source]
    return captured


def build_rr_check_row(*, rr_ratio, target_is_projection):
    """Keep the original rule order, thresholds and text, including projection priority."""
    if finite_num(rr_ratio):
        if target_is_projection:
            status, detail = '주의', f"현재가 기준 R/R {format_rr_ratio(rr_ratio)}. +4ATR 투영값 기준이라 확정 목표가로 보지 말고 +1ATR/+2ATR 분할익절과 추적손절을 우선하세요."
        elif rr_ratio < 1.0:
            status, detail = '차단', f"현재가 기준 R/R {format_rr_ratio(rr_ratio)}. 기대수익보다 손절폭이 커서 현재가 실행은 보류가 맞습니다."
        elif rr_ratio < 1.5:
            status, detail = '주의', f"현재가 기준 R/R {format_rr_ratio(rr_ratio)}. 실행이 허용된 경우에만 풀비중보다 1차 정찰 중심으로 검토합니다. 방어·차단 상태에서는 추가매수 보류가 우선입니다."
        else:
            status, detail = '통과', f"현재가 기준 R/R {format_rr_ratio(rr_ratio)}. 최소 손익비 조건은 충족합니다."
    else:
        status, detail = '미확인', 'R/R을 산출하지 못했습니다. 목표가/손절가 확인 전에는 분할 규모를 낮추세요.'
    return {'점검항목': '손익비', '상태': status, '해석': detail}


def replay_rr_check(inputs):
    """Recompute the ratio only; never regenerate targets/ATR or grant execution."""
    basis = {key: inputs[key] for key in sorted(RR_FIELDS) if key in inputs}
    selected = 'workflow_rr' if 'workflow_rr' in inputs else 'rr_ratio'
    result = dict(status='미확인', row=None, basis=basis, recomputed_ratio=None,
                  ratio_source=selected if selected in inputs else '미보존',
                  reason='당시 R/R 가격·비율·목표유형 근거 미보존/부적합')
    flag = inputs.get('rr_target_is_projection')
    if not isinstance(flag, (bool, np.bool_)):
        return result
    if not isinstance(inputs.get('rr_target_source'), str) or not inputs['rr_target_source'].strip():
        return result
    values = []
    for key in ('cur_p', 'rr_stop', 'rr_target', selected):
        value = inputs.get(key)
        if isinstance(value, (bool, np.bool_)):
            return result
        value = clean_float(value, math.nan)
        if not finite_num(value):
            return result
        values.append(value)
    price, stop, target, ratio = values
    if not 0 < stop < price < target:
        return dict(result, reason='원가격 관계 부적합 · 0 < 손절 < 현재가 < 목표 확인 필요')
    recalculated = (target - price) / (price - stop)
    if not finite_num(recalculated) or recalculated != ratio:
        return dict(result, recomputed_ratio=recalculated if finite_num(recalculated) else None,
                    reason='원가격 재산출 R/R과 당시 최종체크 비율 불일치 · 임의 보정 없음')
    return dict(result, status='R/R 산식·규칙 재현', recomputed_ratio=recalculated,
                row=build_rr_check_row(rr_ratio=ratio, target_is_projection=bool(flag)),
                reason='보존 가격의 R/R 산식·개별 체크만 재현 · 목표/손절 생성·ATR·전체 실행 허용 검증 아님')
