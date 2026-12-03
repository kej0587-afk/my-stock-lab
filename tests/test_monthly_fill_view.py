from streamlit.testing.v1 import AppTest

SCRIPT = """
import streamlit as st
import pandas as pd
from types import SimpleNamespace
from stock_lab_core.monthly_execution_view import render_monthly_execution_panel
from stock_lab_core.monthly_execution import kst_month_key
from stock_lab_core.monthly_store import PLANS, EXECUTIONS
class Table:
    def __init__(self, rows):
        self.rows = rows
        self.filters = []
        self.batch = None
    def select(self, *args): return self
    def eq(self,k,v):
        self.filters.append(lambda r: r.get(k)==v)
        return self
    def neq(self,k,v):
        self.filters.append(lambda r: r.get(k)!=v)
        return self
    def in_(self,k,v):
        self.filters.append(lambda r: r.get('conditions',{}).get('fill_account') in v)
        return self
    def range(self,*args): return self
    def order(self,*args): return self
    def insert(self,payload):
        self.batch = payload if isinstance(payload,list) else [payload]
        return self
    def execute(self):
        if self.batch is not None:
            for r in self.batch:
                if r.get('exec_key') and any(r['exec_key']==s.get('exec_key') for s in self.rows):
                    raise ValueError('23505 duplicate key')
            self.rows.extend(self.batch)
        return SimpleNamespace(data=[r for r in self.rows if all(f(r) for f in self.filters)])
st.session_state.setdefault('fake_db',{PLANS:[],EXECUTIONS:[]})
client=SimpleNamespace(table=lambda name:Table(st.session_state.fake_db[name]))
calc={'ticker':'AAA','name':'Example','final_alloc':10000.,'bucket':'core','is_etf':False,'target_w':6}
render_monthly_execution_panel(st,{'rows':[calc]},pd.DataFrame([{'티커':'AAA','현재비중':1,'목표비중':6}]),
 total_asset=1000000.,cash_krw=100000.,gate_reader=lambda t:{'state':'방어우선','reason':'test'},
 decisions={},store={'client':client,'owner_email':'fixture','accounts':['test']})
"""

def field(elements, label):
    return next(e for e in elements if e.label == label)


def test_edit_confirm_and_actual_outside_fill_do_not_change_each_other():
    app = AppTest.from_string(SCRIPT).run()
    assert not app.exception
    db = lambda: app.session_state["fake_db"]
    from stock_lab_core.monthly_store import PLANS, EXECUTIONS
    assert db()[PLANS] == db()[EXECUTIONS] == []
    field(app.button,"이번 달 계획 확정").click().run()
    assert not app.exception and db()[PLANS][0]["plan_krw"] == 10000
    field(app.text_input,"종목코드 (예: AMZN, 418660.KS)").input("BBB").run()
    field(app.text_input,"실제 종목명").input("Outside")
    field(app.number_input,"실제 매수수량").set_value(2.0)
    field(app.number_input,"체결단가").set_value(1200.0)
    field(app.text_input,"체결 식별번호 (같은 계좌·날짜·종목의 각 체결마다 하나)").input("F1")
    field(app.button,"실제 매수 기록 저장").click().run()
    assert not app.exception and len(db()[PLANS])==1
    assert len(db()[EXECUTIONS])==1 and db()[EXECUTIONS][0]["amount_krw"]==2400
    assert db()[EXECUTIONS][0]["plan_version"] is None
    field(app.text_input,"취소 사유").input("입력 정정")
    field(app.button,"선택한 기록의 취소 이력 추가").click().run()
    assert not app.exception and len(db()[EXECUTIONS])==2
    assert any("실제 매수원금 0원" in x.value for x in app.markdown)


def test_row_action_preserves_unconfirmed_draft_and_never_creates_a_fill():
    from stock_lab_core.monthly_store import PLANS, EXECUTIONS
    changing_quotes = SCRIPT.replace("calc={'ticker'", "st.session_state.quotes = st.session_state.get('quotes', 0) + 1\ncalc={'ticker'").replace(
        "'현재비중':1", "'현재비중':st.session_state.quotes").replace("10000.", "(10000. + st.session_state.quotes)")
    app = AppTest.from_string(changing_quotes).run()

    def edit(amount):
        key = next(k for k in app.session_state.filtered_state if k.startswith("monthly_editor_"))
        app.session_state[key] = {
            "edited_rows": {0: {"매수 기록": True, "월계획안(원)": amount}},
            "added_rows": [], "deleted_rows": [],
        }

    edit(12345)
    field(app.button, "선택 종목 매수 기록 열기").click().run()
    assert not app.exception
    assert field(app.selectbox, "종목 검색 또는 직접 입력").value == "AAA"
    assert app.session_state.fake_db[PLANS] == app.session_state.fake_db[EXECUTIONS] == []
    field(app.button, "이번 달 계획 확정").click().run()
    edit(14567)
    field(app.button, "수정 월계획 새 버전으로 확정").click().run()
    assert not app.exception
    versions = [(r["plan_version"], r["plan_krw"]) for r in app.session_state.fake_db[PLANS]]
    assert versions == [(1, 12345), (2, 14567)]
    assert app.session_state.fake_db[EXECUTIONS] == []
    assert any("방어우선" in str(t.value) for t in app.dataframe)
