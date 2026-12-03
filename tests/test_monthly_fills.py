from datetime import date
from copy import deepcopy
import pytest
from stock_lab_core.monthly_fills import active_fills, allocation_kind, cancellation, prepare_fill
from stock_lab_core.monthly_execution import confirmed_plan_remaining, executed_by_ticker

SCOPE = "ISA|일반"
PLAN = {"account_scope": SCOPE, "month_key": "2026-12", "ticker": "AAA", "plan_version": 2, "plan_krw": 10000, "confirmed_at": "2026-12-01T00:00:00Z"}
def make(**kw):
    args = dict(account_scope=SCOPE, account="ISA", day="2026-12-02", today=date(2026,12,3), ticker="AAA",
                name="예시", quantity=2, price=3, currency="USD", fx=1000, paid_krw=None, fee=None, reference="1", memo="")
    return prepare_fill(**dict(args, **kw))

def test_same_account_multiple_fills_cancellation_and_legacy_keep_plan_math():
    legacy = dict(make(), plan_version=None, amount_krw=1000, exec_key="old", conditions={})
    planned = make(plan=PLAN)
    outside = make(reference="2")
    void = cancellation(outside, "중복 입력")
    rows = [legacy,planned,outside,void]
    assert allocation_kind(legacy) == "기존 임시계획" and allocation_kind(outside) == "계획 외"
    assert executed_by_ticker(rows, account_scope=SCOPE, month_key="2026-12")=={"AAA":7000}
    assert confirmed_plan_remaining([PLAN],"ok",rows,"ok",account_scope=SCOPE,month_key="2026-12",ticker="AAA")==3000
    assert active_fills(rows,account_scope="ISA",month_key="2026-12")==[]
    assert active_fills(rows,account_scope=SCOPE,month_key="2027-01")==[]
    assert outside["exec_key"] == make(reference=" 2 ")["exec_key"] != planned["exec_key"]
    assert make(account="일반")["exec_key"] != planned["exec_key"]
    assert cancellation(outside,"다른 메모")["exec_key"]==void["exec_key"]
    assert make(fx=None,paid_krw=6300)["amount_krw"]==6300
    assert make(plan=PLAN)["conditions"]["fee"] is None

@pytest.mark.parametrize("kw", [dict(account="other"),dict(fx=None),dict(price=0),dict(day="2026-12-04"),
    dict(reference=" "),dict(paid_krw=float("nan")),dict(plan=dict(PLAN,month_key="2026-11")),
    dict(plan=dict(PLAN,plan_krw=0)),dict(plan=dict(PLAN,confirmed_at="2026-12-04T00:00Z")),dict(quantity=float("inf"))])
def test_unknown_fill_is_never_assumed_or_approved(kw):
    with pytest.raises(ValueError): make(**kw)
