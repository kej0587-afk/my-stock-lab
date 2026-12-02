import copy
import json
import pandas as pd
import pytest
from stock_lab_core.kis_chart_probe import parse_daily
from stock_lab_core.kis_display_chart import to_frame, select_result


def daily_payload(**changes):
    row = dict(xymd="20261202", open="100", high="110", low="90", clos="105", tvol="123456")
    row.update(changes)
    return dict(rt_cd="0", output1={"rsym":"DNASOKTA"}, output2=[row])


def result():
    out = parse_daily(daily_payload(), "OKTA", "NAS", pd.Timestamp("2026-12-02 15:00Z"))
    out['requested_at'] = '2026-12-02T15:00:00+00:00'
    return out


def test_daily_has_date_not_fake_trade_time_and_keeps_input():
    raw = daily_payload(); before=copy.deepcopy(raw)
    out = parse_daily(raw, "OKTA", "NAS", pd.Timestamp("2026-12-02 15:00Z"))
    assert out['rows'][0] == {'기준일(ET)':'2026-12-02','Open':100.,'High':110.,'Low':90.,'Close':105.,'Volume':123456.}
    assert raw == before and 'last_bar_age_minutes' not in out


@pytest.mark.parametrize('bad',[{'xymd':'20261203'},{'clos':'nan'},{'tvol':'-1'},{'low':'111'}])
def test_bad_daily_refused(bad):
    assert not parse_daily(daily_payload(**bad),'OKTA','NAS',pd.Timestamp('2026-12-02 15:00Z'))['rows']


def test_failure_regression_and_adjustment_replace_without_mixing():
    old=result(); before=copy.deepcopy(old)
    selected,note=select_result({'status':'http_429','rows':[]},old,'일봉')
    assert selected == old and '미수신' in note
    fresh=copy.deepcopy(old);fresh['rows'][0]['기준일(ET)']='2026-12-01'
    assert select_result(fresh,old,'일봉')[0]==old
    fresh=copy.deepcopy(old);fresh['rows'][0]['Close']=52.5
    assert select_result(fresh,old,'일봉')[0]==fresh and old==before
    assert to_frame(old,'일봉').index[0].hour==0


def test_daily_request_uses_daily_fields_and_one_request(monkeypatch):
    from stock_lab_core import prices, kis_chart_probe as m
    monkeypatch.setattr(prices,'_kis_credentials',lambda:('key','secret'))
    monkeypatch.setattr(prices,'_kis_access_token',lambda:'token')
    monkeypatch.setattr(prices,'_kis_base_url',lambda:'https://openapi.koreainvestment.com:9443')
    calls=[]
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self): return json.dumps(daily_payload()).encode()
    monkeypatch.setattr(m.urllib.request,'urlopen',lambda request,timeout:calls.append(request) or Response())
    out=m.probe('OKTA','NAS',0)
    assert len(calls)==1 and '/dailyprice?' in calls[0].full_url
    assert 'MODP=1' in calls[0].full_url and 'GUBN=0' in calls[0].full_url
    assert out['rows'][0]['Volume']==123456
    assert '시간외 반영 가능' in out['coverage'] and '정규장 일봉' not in out['coverage']


def test_chart_routes_only_kis_preserves_decision_inputs(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from stock_lab_core import kis_display_chart as m, intraday_chart_view as v
    calls=[]
    def fetch(t,e,label):
        calls.append((t,e,label))
        out=result()
        if label=='5분':
            row=out['rows'][0]; row.pop('기준일(ET)'); row['봉 시각(ET)']='2026-12-02T09:55:00-05:00'
        return out
    monkeypatch.setattr(m,'load_live',fetch)
    monkeypatch.setattr(m,'load_closed',fetch)
    monkeypatch.setattr(v,'load_history',lambda *a,**k:pytest.fail('Yahoo called in KIS view'))
    app=AppTest.from_string('''
import pandas as pd
import streamlit as st
from stock_lab_core.intraday_chart_view import render_analysis_chart
st.session_state.setdefault('analysis_chart_OKTA_source','한국투자 (5분·일봉)')
st.session_state.setdefault('decision',{'gate':'방어우선','amount':0})
render_analysis_chart(st,'OKTA',now_fn=lambda:pd.Timestamp('2026-12-02 15:00Z'))
''').run()
    assert not app.exception and len(app.get('plotly_chart'))==1
    assert calls[-1]==('OKTA','NAS','5분')
    app.session_state['analysis_chart_OKTA_kis_interval'] = '일봉'
    app.run()
    assert not app.exception and calls[-1]==('OKTA','NAS','일봉')
    assert any('기준일 2026-12-02' in c.value for c in app.caption)
    assert any('데이터 부족' in c.value for c in app.caption)
    app.toggle[0].set_value(False).run(); count=len(calls); app.run()
    assert len(calls)==count and app.session_state['decision']=={'gate':'방어우선','amount':0}


@pytest.mark.parametrize('now,day,live',[
    ('2026-12-02 14:00Z','2026-12-02',True),  # pre
    ('2026-12-02 15:00Z','2026-12-02',True),  # regular
    ('2026-12-02 21:28Z','2026-12-02',True),  # observed after-market
    ('2026-11-27 18:01Z','2026-11-27',True),  # shortened session closed 13 ET
    ('2026-12-03 01:01Z','2026-12-02',False), # after-market ended
    ('2026-11-26 21:28Z','2026-11-25',False), # holiday
])
def test_daily_provider_row_is_not_regular_close_in_extended_sessions(monkeypatch,now,day,live):
    from streamlit.testing.v1 import AppTest
    from stock_lab_core import kis_display_chart as m
    calls=[]
    raw={'status':'received','requested_at':pd.Timestamp(now).isoformat(),
         'rows':[{'기준일(ET)':day,'Open':298.415,'High':299.935,'Low':290.81,
                  'Close':291.15,'Volume':27973438.}]}
    before=copy.deepcopy(raw)
    monkeypatch.setattr(m,'load_live',lambda *a:calls.append('live') or raw)
    monkeypatch.setattr(m,'load_closed',lambda *a:calls.append('closed') or raw)
    app=AppTest.from_string(f'''
import pandas as pd
import streamlit as st
from stock_lab_core.kis_display_chart import render
st.session_state['chart_kis_interval']='일봉'
st.session_state.setdefault('decision',{{'close':291.63,'gate':'방어우선','amount':0}})
render(st,'GOOGL','chart',pd.Timestamp('{now}'),[5])
''').run()
    assert not app.exception and len(app.get('plotly_chart'))==1
    assert calls==['live' if live else 'closed']
    captions='\n'.join(c.value for c in app.caption)
    assert '정규장 종가 미확인' in captions and '291.1500' in captions
    assert ('진행 중·미확정' in captions)==live
    assert ('30초 자동 재조회' in captions)==live
    assert raw==before and app.session_state['decision']=={'close':291.63,'gate':'방어우선','amount':0}


@pytest.mark.parametrize('minute,ongoing,delayed',[(32,True,False),(37,False,False),(42,False,True)])
def test_sparse_aftermarket_bar_not_marked_ongoing(monkeypatch,minute,ongoing,delayed):
    from streamlit.testing.v1 import AppTest
    from stock_lab_core import kis_display_chart as m
    raw={'status':'received','requested_at':f'2026-12-02T21:{minute}:00Z','rows':[
        {'봉 시각(ET)':'2026-12-02T16:30:00-05:00','Open':209.3,'High':209.64,
         'Low':209.3,'Close':209.64,'Volume':124.}]}
    before=copy.deepcopy(raw)
    monkeypatch.setattr(m,'load_live',lambda *a:raw)
    app=AppTest.from_string(f'''
import pandas as pd
import streamlit as st
from stock_lab_core.kis_display_chart import render
render(st,'OKTA','chart',pd.Timestamp('2026-12-02T21:{minute}:00Z'),[])
''').run()
    assert not app.exception
    captions='\n'.join(c.value for c in app.caption)
    assert ('진행 중·미확정' in captions)==ongoing
    assert ('공급처 마지막 수신 봉' in captions)==(not ongoing)
    assert any('최근 구간 봉 미수신/지연' in w.value for w in app.warning)==delayed
    assert raw==before
