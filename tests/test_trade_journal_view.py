from streamlit.testing.v1 import AppTest

SCRIPT = """
import streamlit as st
from types import SimpleNamespace
from stock_lab_core.trade_journal_view import render_trade_journal
class Table:
    def __init__(self, rows):
        self.rows, self.filters, self.batch = rows, [], None
    def select(self, *a): return self
    def eq(self, k, v):
        self.filters.append(lambda r: r.get(k) == v); return self
    def order(self, *a): return self
    def range(self, *a): return self
    def insert(self, payload):
        self.batch = [payload]; return self
    def execute(self):
        if st.session_state.get('missing'):
            raise ValueError('relation "trade_journal" does not exist')
        if self.batch is not None:
            for r in self.batch:
                if any(r['trade_key'] == s['trade_key'] for s in self.rows):
                    raise ValueError('23505 duplicate key')
            self.rows.extend(self.batch)
        return SimpleNamespace(data=[r for r in self.rows if all(f(r) for f in self.filters)])
st.session_state.setdefault('db', [])
client = SimpleNamespace(table=lambda name: Table(st.session_state.db))
render_trade_journal(st, client=client, owner='fixture', accounts=['일반'],
                     monthly_rows=[{'ticker': 'AMZN', 'executable': 50000.0, 'gate_text': '허용'},
                                   {'ticker': 'SOXL', 'executable': 0.0, 'gate_text': '대기'}],
                     known={'AMZN': 'Amazon', 'SOXL': 'SOXL'})
"""


def field(elements, label):
    return next(e for e in elements if e.label == label)


def _fill(app, qty, price, fee):
    field(app.number_input, "수량").set_value(qty)
    field(app.number_input, "체결단가").set_value(price)
    field(app.number_input, "수수료 (체결 통화 · 모르면 비움)").set_value(fee)


def test_table_missing_shows_sql_and_writes_nothing():
    app = AppTest.from_string(SCRIPT)
    app.session_state["missing"] = True
    app.run()
    assert not app.exception and any("create table if not exists trade_journal" in c.value for c in app.code)


def test_off_signal_buy_needs_reason_then_round_trip_is_short_term():
    app = AppTest.from_string(SCRIPT).run()
    assert not app.exception
    field(app.selectbox, "종목").set_value("SOXL").run()
    assert any("타점 외" in e.value for e in app.error)
    _fill(app, 10.0, 20.0, 1.0)
    field(app.button, "매수 기록 저장").click().run()
    assert app.session_state["db"] == [] and any("이유" in w.value for w in app.warning)
    field(app.selectbox, "종목").set_value("SOXL").run()
    _fill(app, 10.0, 20.0, 1.0)
    field(app.text_input, "타점이 아닌데 사는 이유 (필수 · 한 줄)").input("급락 반등 기대")
    field(app.button, "매수 기록 저장").click().run()
    assert not app.exception and len(app.session_state["db"]) == 1
    row = app.session_state["db"][0]
    assert row["side"] == "매수" and row["payload"]["signal"]["state"] == "타점 외"
    assert row["payload"]["fx_source"] == "미확인"
    field(app.radio, "구분").set_value("매도").run()
    field(app.selectbox, "종목").set_value("SOXL").run()
    _fill(app, 10.0, 22.0, 1.0)
    field(app.button, "매도 기록 저장").click().run()
    assert not app.exception and len(app.session_state["db"]) == 2
    table = app.dataframe[-1].value
    assert list(table["초단타"]) == ["예"] and list(table["매수 판정"]) == ["타점 외"]
    assert list(table["손익"]) == ["$18.00"] and list(table["원화 손익"]) == ["미확인"]


def test_signal_buy_saves_without_reason():
    app = AppTest.from_string(SCRIPT).run()
    field(app.selectbox, "종목").set_value("AMZN").run()
    assert any("타점" in s.value for s in app.success)
    _fill(app, 1.0, 200.0, 0.0)
    field(app.button, "매수 기록 저장").click().run()
    assert not app.exception and app.session_state["db"][0]["payload"]["signal"]["state"] == "타점"


def test_imported_history_shows_by_month_and_can_be_cancelled():
    from datetime import date
    from stock_lab_core import trade_journal as tj
    from stock_lab_core.trade_journal_store import _COLUMNS
    row = tj.prepare_history({"date": "2026-11-06", "broker": "카카오페이", "name": "RAM", "sell_qty": "200",
                              "realized_krw": "-2059557"}, account="일반", today=date(2026, 12, 5), sequence=1)
    record = {"owner_email": "fixture", **{k: row[k] for k in _COLUMNS}, "payload": {k: v for k, v in row.items() if k not in _COLUMNS}}
    app = AppTest.from_string(SCRIPT)
    app.session_state["db"] = [record]
    app.run()
    assert not app.exception
    hist = next(d.value for d in app.dataframe if "거래한 날" in d.value.columns)
    assert list(hist["실현손익(원)"]) == ["-2,059,557원"]
    field(app.selectbox, "점검할 달").set_value("2026-11").run()
    assert any("가져온 지난 거래" in c.value for c in app.caption)
    field(app.text_input, "취소 사유").input("중복")
    field(app.button, "선택한 기록 취소").click().run()
    assert not app.exception and app.session_state["db"][-1]["event"] == "cancel"
    fresh = AppTest.from_string(SCRIPT)
    fresh.session_state["db"] = app.session_state["db"]
    fresh.run()
    assert not fresh.exception and not any("거래한 날" in d.value.columns for d in fresh.dataframe)
