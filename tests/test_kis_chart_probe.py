import json
import pandas as pd
import pytest
from stock_lab_core.kis_chart_probe import parse_bars, probe


def payload(**changes):
    row=dict(xymd="20261202",xhms="080000",kymd="20261202",khms="220000",
             open="190",high="201",low="189",last="200",evol="1234")
    row.update(changes)
    return dict(rt_cd="0",output1={"rsym":"DNASOKTA"},output2=[row])


def test_verified_symbol_clocks_and_volume():
    out=parse_bars(payload(),"OKTA","NAS",pd.Timestamp("2026-12-02 13:06Z"))
    assert out['status']=='received' and out['rows'][0]['Volume']==1234
    assert out['last_bar_age_minutes']==6
    assert parse_bars(payload(),"SOXL","AMS",pd.Timestamp("2026-12-02 13:06Z"))['status']=='symbol_unverified'


@pytest.mark.parametrize('bad',[dict(khms='220100'),dict(low='210'),dict(evol=''),dict(evol='-1'),dict(last='nan'),dict(xhms='100000')])
def test_rejects_unverified_bars(bad):
    out=parse_bars(payload(**bad),'OKTA','NAS',pd.Timestamp('2026-12-02 13:06Z'))
    assert not out['rows'] and out['rejected']==1


def test_no_key_means_no_external_request(monkeypatch):
    from stock_lab_core import prices
    monkeypatch.setattr(prices,'_kis_credentials',lambda: ('',''))
    monkeypatch.setattr(prices,'_kis_access_token',lambda: pytest.fail('token request without credentials'))
    assert probe('OKTA','NAS')['status']=='credentials_missing'


def test_single_bounded_request_no_secrets_in_result(monkeypatch):
    from stock_lab_core import prices
    import stock_lab_core.kis_chart_probe as module
    monkeypatch.setattr(prices,'_kis_credentials',lambda: ('test-key','test-secret'))
    monkeypatch.setattr(prices,'_kis_access_token',lambda: 'test-token')
    monkeypatch.setattr(prices,'_kis_base_url',lambda: 'https://openapi.koreainvestment.com:9443')
    calls=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self): return json.dumps(payload()).encode()
    monkeypatch.setattr(module.urllib.request,'urlopen',lambda request,timeout: calls.append((request,timeout)) or Response())
    result=probe('OKTA','NAS')
    assert len(calls)==1 and calls[0][1]==8
    assert 'NREC=120' in calls[0][0].full_url and 'NMIN=5' in calls[0][0].full_url
    assert all(s not in json.dumps(result) for s in ['test-key','test-secret','test-token'])


def test_container_render_and_manual_probe_only(monkeypatch):
    from streamlit.testing.v1 import AppTest
    import stock_lab_core.kis_chart_probe as module
    calls = []
    monkeypatch.setattr(module, 'probe', lambda ticker, exchange: calls.append((ticker, exchange)) or {'status':'received','rows':[]})
    app = AppTest.from_string('''
import streamlit as st
from stock_lab_core.kis_chart_probe import render_probe
render_probe(st.expander("설정"), "OKTA", "test")
''').run()
    assert not app.exception and calls == []
    app.button[0].click().run()
    assert not app.exception and calls == [('OKTA', 'NAS')]
    app.run()
    assert not app.exception and calls == [('OKTA', 'NAS')]
    assert app.session_state['test_kis_result']['status'] == 'received'
