from copy import deepcopy
from plotly.subplots import make_subplots
import plotly.graph_objects as go
from stock_lab_core.precision_overview import draw_observation_lines, overview_values, scenario_levels


def model():
    def level(price):
        return {"price":price,"known_at":"2026-12-01"}
    return {"ticker":"SOXL","focus":"B안 · 보유 위험 우선 점검","location":{"available":False},
            "completed_evidence":{"available":True,"fresh":True,"asof":"2026-12-01","close":45.67,
                                  "support":level(40.59),"recovery":level(56.36),
                                  "target":level(69.73),"next_lower":level(24.61)}}


def test_channel_is_independent_and_stale_or_future_levels_do_not_become_triggers():
    scenario = model()
    state, levels = scenario_levels(scenario)
    assert state == "범위 내부" and levels["recovery"] == 56.36
    fig = make_subplots(rows=2,cols=1)
    fig.add_trace(go.Candlestick(x=[1],open=[41],high=[46],low=[40],close=[45.67]),row=1,col=1)
    draw_observation_lines(fig,levels,21.56)
    assert [s.y0 for s in fig.layout.shapes] == [56.36,40.59,69.73,24.61,21.56]
    assert all(s.yref=="y" for s in fig.layout.shapes)
    ev = scenario["completed_evidence"]
    ev["close"]=40.59
    assert scenario_levels(scenario)[0] == "범위 내부"
    ev["close"]=39.
    assert scenario_levels(scenario)[0] == "하단 이탈"
    ev["recovery"]["known_at"]="2026-12-02"
    assert scenario_levels(scenario) == ("판정 미확인",{})
    ev["fresh"]=False
    assert scenario_levels(scenario) == ("판정 미확인",{})


def test_summary_keeps_final_authority_and_never_converts_weight_gap_to_order_amount():
    decision={"buy_amt":1545270,"execution_workflow":{"후보품질":"ETF 보통","📌후보등급":"DCA 보류","현재가":"$41.18"}}
    final={"display":{"최종 실행":"매수 금지","실행 근거":"독립 차단 5건"}}
    plan={"amount_split":[{"구분":"오늘 실행가능액","값":"0 · 보류"}]}
    inputs=(decision,final,plan,model())
    copy=deepcopy(inputs)
    v=overview_values(*inputs,ticker="SOXL",is_etf=True,held=True)
    assert (v["최종"],v["품질"],v["금액"],v["관측가"]) == ("매수 금지","ETF 보통","0원","$41.18")
    assert v["종가"].startswith("$45.67") and inputs==copy
    assert overview_values(decision,{}, {}, {},ticker="GOOGL",is_etf=False,held=False)["금액"]=="미확인"
    assert overview_values(decision,{"summary":{"final_label":"매수 금지","block_count":3}}, {}, {},
                           ticker="SOXS",is_etf=True,held=False)["최종"]=="매수 금지"
