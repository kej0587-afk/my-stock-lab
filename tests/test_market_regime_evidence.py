"""Observation-only C-1 provenance: no extra fetching or historical backfill."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
import io
import json
import zipfile

import pandas as pd
import pytest

from stock_lab_core import market_regime as mr
from stock_lab_core.decision_workflow import build_decision_workflow
from stock_lab_core.precision_review_export import build_precision_review_export_zip


def series(up=True, count=260):
    return pd.Series([100 + i * .5 if up else 300 - i * .5 for i in range(count)],
                     index=pd.bdate_range('2025-01-01', periods=count))


def decision(**changes):
    return dict(dict(decision_code='NEW_ENTRY_LEADER', dec='신규진입: 대장주 포착',
                     decision_group='buyish', grade='A', cur_p=100., rr_stop=90., rr_target=120.,
                     rr_ratio=2., rr_target_is_projection=True, target_w=5., current_w=0.,
                     buy_amt=50000., mfi=55., rsi=55., pct_b=.5), **changes)


@pytest.mark.parametrize('up,count', [(True,260),(False,260),(True,100)])
def test_same_provider_frame_preserves_regime_and_call_count(monkeypatch, up, count):
    prices=series(up,count); calls=[]
    def provider(ticker):
        calls.append(ticker)
        return mr.classify_observed_regime(prices, mr.regime_benchmark(ticker))
    monkeypatch.setitem(mr._PROVIDER,'fn',provider)
    d=decision(); original=deepcopy(d)
    actual=build_decision_workflow('Synthetic','TEST',d)
    assert calls==['TEST']
    event=actual['장세검토근거'][0]
    assert event['regime']==mr.classify_regime(prices)
    assert event['benchmark']=='SPY' and event['last_price_at']==prices.index[-1].isoformat()
    assert event['observations']==count and event['status']=='captured'
    assert d==original
    # Disable only capture, retaining the same provider and unmodified decisions.
    @contextmanager
    def disabled():
        yield []
    monkeypatch.setattr(mr,'capture_regime_calls',disabled)
    baseline=build_decision_workflow('Synthetic','TEST',d)
    assert calls==['TEST','TEST']
    assert {k:v for k,v in actual.items() if k!='장세검토근거'}==baseline


@pytest.mark.parametrize('attached,fn,status', [
    ('상승',None,'basis_missing'), ('',None,'provider_missing'),
    ('',lambda _: '상승','basis_missing'),
    ('',lambda _: 1/0,'provider_error'),
])
def test_missing_historical_basis_is_never_invented(monkeypatch, attached, fn, status):
    monkeypatch.setitem(mr._PROVIDER,'fn',fn)
    with mr.capture_regime_calls() as events:
        result=mr.regime_for('TEST', {'market_regime':attached})
    assert events[0]['status']==status
    assert events[0]['last_price_at'] is None and events[0]['benchmark'] is None
    assert events[0]['regime']==result


def test_parallel_and_nested_scopes_do_not_share_evidence(monkeypatch):
    def provider(ticker):
        return mr.classify_observed_regime(series(up=ticker=='US'),mr.regime_benchmark(ticker))
    monkeypatch.setitem(mr._PROVIDER,'fn',provider)
    def run(ticker):
        with mr.capture_regime_calls() as events:
            mr.regime_for(ticker)
        return events
    with ThreadPoolExecutor(2) as pool:
        us,kr=list(pool.map(run,['US','005930.KS']))
    assert us[0]['benchmark']=='SPY' and us[0]['regime']=='상승'
    assert kr[0]['benchmark']=='^KS11' and kr[0]['regime']=='하락'
    with mr.capture_regime_calls() as outer:
        inner=run('US')
        mr.regime_for('005930.KS')
    assert len(inner)==len(outer)==1 and outer[0]['benchmark']=='^KS11'
    mr.regime_for('US')
    assert len(outer)==1


def test_non_c1_and_held_do_not_add_a_lookup(monkeypatch):
    monkeypatch.setitem(mr._PROVIDER,'fn',lambda _: pytest.fail('unexpected lookup'))
    for d,held in [(decision(),True),(decision(decision_code='HOLD'),False)]:
        row=build_decision_workflow('Synthetic','TEST',d,has_pos=held)
        assert '장세검토근거' not in row


def test_export_keeps_actual_evidence_without_export_lookup(monkeypatch):
    monkeypatch.setitem(mr._PROVIDER,'fn',lambda t: mr.classify_observed_regime(series(),mr.regime_benchmark(t)))
    d=decision(); d['execution_workflow']=build_decision_workflow('Synthetic','TEST',d)
    original=deepcopy(d)
    monkeypatch.setitem(mr._PROVIDER,'fn',lambda _: pytest.fail('export fetched a regime'))
    archive=zipfile.ZipFile(io.BytesIO(build_precision_review_export_zip(
        selected_ticker='TEST',result_ticker='TEST',decision=d)))
    result=json.loads(archive.read('snapshot.json'))
    assert result['sections']['execution_workflow']['장세검토근거']==d['execution_workflow']['장세검토근거']
    assert b'last_price_at' in archive.read('execution_workflow.csv')
    assert d==original and archive.testzip() is None


def test_app_provider_loads_same_frame_once(app_module, monkeypatch):
    prices=series(); calls=[]
    def load(ticker,period):
        calls.append((ticker,period))
        return pd.DataFrame({'Close':prices})
    monkeypatch.setattr(app_module,'load_price_df',load)
    monkeypatch.setitem(mr._PROVIDER,'fn',app_module._benchmark_market_regime)
    with mr.capture_regime_calls() as events:
        assert mr.regime_for('005930.KS')==mr.classify_regime(prices)
    assert calls==[('^KS11','2y')]
    assert events[0]['last_price_at']==prices.index[-1].isoformat()
