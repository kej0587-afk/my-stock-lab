"""Append-only manual fill records. Legacy amounts keep their original monthly accounting."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
import re


def _number(value, label, *, positive=False):
    try:
        result = Decimal(str(value))
    except (ValueError, InvalidOperation):
        raise ValueError(f"{label}을 확인하세요.") from None
    if not result.is_finite() or result < 0 or (positive and result == 0):
        raise ValueError(f"{label}을 확인하세요.")
    return result


def fill_key(account, day, ticker, reference):
    identity = json.dumps([account.strip(), day, ticker.upper(), reference.strip().upper()], ensure_ascii=False)
    return "fill:" + sha256(identity.encode()).hexdigest()


def plans_at_close_of_day(rows, *, account_scope, ticker, day):
    """Only versions confirmed by this KST date may be explicitly linked to a fill."""
    local = timezone(timedelta(hours=9))
    eligible = []
    for row in rows:
        if row.get("account_scope") != account_scope or row.get("ticker") != ticker or row.get("month_key") != day[:7]:
            continue
        try:
            stamp = datetime.fromisoformat(str(row["confirmed_at"]).replace("Z", "+00:00"))
            if stamp.tzinfo and stamp.astimezone(local).date().isoformat() <= day and float(row["plan_krw"]) > 0:
                eligible.append(row)
        except (KeyError, ValueError, TypeError):
            continue
    return sorted(eligible, key=lambda r: int(r["plan_version"]), reverse=True)


def prepare_fill(*, account_scope, account, day, today, ticker, name, quantity, price, currency,
                 fee, fx, paid_krw, reference, memo, plan=None):
    if account not in account_scope.split("|") or not account or account_scope == "미확인":
        raise ValueError("실제 체결 계좌를 선택하세요.")
    trade_day = date.fromisoformat(str(day))
    if trade_day > today:
        raise ValueError("미래 날짜의 체결은 기록할 수 없습니다.")
    ticker = ticker.strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,19}", ticker) or not name.strip() or not reference.strip():
        raise ValueError("종목코드·종목명·체결 식별번호를 입력하세요.")
    if currency not in ("KRW", "USD"):
        raise ValueError("체결 통화를 확인하세요.")
    qty, unit = _number(quantity, "수량", positive=True), _number(price, "단가", positive=True)
    rate = Decimal(1) if currency == "KRW" else (_number(fx, "환율", positive=True) if fx is not None else None)
    principal = qty * unit
    if paid_krw is not None:
        won = _number(paid_krw, "체결 원금(원)", positive=True)
    elif rate is not None:
        won = principal * rate
    else:
        raise ValueError("실제 적용 환율 또는 거래내역의 원화 체결원금이 필요합니다.")
    won = int(won.quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if won <= 0:
        raise ValueError("원화 체결원금을 확인하세요.")
    version = None
    if plan is not None:
        if (not plans_at_close_of_day([plan], account_scope=account_scope, ticker=ticker, day=day)
                or plan.get("account_scope") != account_scope or plan.get("month_key") != day[:7]
                or plan.get("ticker") != ticker or not plan.get("plan_version") or float(plan["plan_krw"]) <= 0):
            raise ValueError("해당 계좌·월·종목의 승인 계획을 확인하세요.")
        version = plan["plan_version"]
    return dict(account_scope=account_scope, month_key=day[:7], ticker=ticker, exec_date=day,
                amount_krw=won, plan_version=version, exec_key=fill_key(account, day, ticker, reference),
                conditions={"event": "fill", "allocation": "approved" if version else "outside",
                            "fill_account": account, "name": name.strip(), "quantity": str(qty), "price": str(unit),
                            "currency": currency, "principal": str(principal), "fx": str(rate) if rate else None,
                            "fee": str(_number(fee, "수수료")) if fee is not None else None,
                            "reference": reference.strip(), "memo": memo.strip()})


def cancellation(row, note):
    if not row.get("exec_key") or not note.strip() or (row.get("conditions") or {}).get("event") == "cancel":
        raise ValueError("원거래와 취소 사유가 필요합니다.")
    return {**{k: row[k] for k in ("account_scope", "month_key", "ticker", "exec_date", "amount_krw", "plan_version")},
            "exec_key": "cancel:" + sha256(row["exec_key"].encode()).hexdigest(),
            "conditions": {"event": "cancel", "original": row["exec_key"], "memo": note.strip(),
                           "fill_account": (row.get("conditions") or {}).get("fill_account")}}


def active_fills(rows, *, account_scope, month_key):
    scoped = [r for r in rows or [] if r.get("account_scope") == account_scope and r.get("month_key") == month_key]
    cancellations = {(r.get("conditions") or {}).get("original") for r in scoped
                     if (r.get("conditions") or {}).get("event") == "cancel"}
    return [r for r in scoped if (r.get("conditions") or {}).get("event") != "cancel"
            and (not r.get("exec_key") or r["exec_key"] not in cancellations)]


def allocation_kind(row):
    if (row.get("conditions") or {}).get("allocation") == "outside":
        return "계획 외"
    return "승인 계획" if row.get("plan_version") is not None else "기존 임시계획"


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
