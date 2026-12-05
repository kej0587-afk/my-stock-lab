"""Manual buy/sell journal: validation, FIFO lot matching, holding days and realized P/L.

Pure functions only. Nothing here reads prices, writes storage or changes any decision, score,
gate or amount. Missing inputs stay 미확인; nothing is estimated.
"""
from collections import defaultdict, deque
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
import re

SIDES = ("매수", "매도")
SIGNAL_STATES = ("타점", "타점 외", "미확인")
FX_SOURCES = ("실제 적용", "기준환율")
# A round trip held fewer calendar days than this is labelled 초단타 (same day = 0 days).
SHORT_HOLD_DAYS = 3
UNKNOWN = "미확인"


def _number(value, label, *, positive=False):
    if value is None or isinstance(value, bool):
        raise ValueError(f"{label}을 확인하세요.")
    try:
        result = Decimal(str(value))
    except (ValueError, InvalidOperation):
        raise ValueError(f"{label}을 확인하세요.") from None
    if not result.is_finite() or result < 0 or (positive and result == 0):
        raise ValueError(f"{label}을 확인하세요.")
    return result


def trade_key(account, day, ticker, side, reference):
    identity = json.dumps([account.strip(), day, ticker.upper(), side, reference.strip().upper()], ensure_ascii=False)
    return "trade:" + sha256(identity.encode()).hexdigest()


def prepare_trade(*, side, account, day, today, ticker, name, quantity, price, currency,
                  fee=None, fx=None, fx_source=None, paid_krw=None, reference, memo="",
                  signal=None, off_signal_reason=""):
    """Validate one manual trade and return the row to store.

    ``signal`` is the app's own state for the ticker on the trade day, recorded as given:
    {"state": "타점"|"타점 외"|"미확인", "source": str, "detail": str}. A buy that is not
    recorded as 타점 needs a one-line reason; it is never blocked.
    """
    if side not in SIDES:
        raise ValueError("매수/매도를 선택하세요.")
    if not str(account or "").strip():
        raise ValueError("체결 계좌를 선택하세요.")
    trade_day = date.fromisoformat(str(day))
    if trade_day > today:
        raise ValueError("미래 날짜의 체결은 기록할 수 없습니다.")
    ticker = str(ticker or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,19}", ticker) or not str(name or "").strip():
        raise ValueError("종목코드와 종목명을 입력하세요.")
    if not str(reference or "").strip():
        raise ValueError("체결 식별번호를 입력하세요.")
    if currency not in ("KRW", "USD"):
        raise ValueError("체결 통화를 확인하세요.")
    qty = _number(quantity, "수량", positive=True)
    unit = _number(price, "단가", positive=True)
    fee_value = _number(fee, "수수료") if fee is not None else None
    if currency == "KRW":
        rate, rate_source = Decimal(1), "원화 거래"
    elif fx is not None:
        if fx_source not in FX_SOURCES:
            raise ValueError("환율 출처(실제 적용/기준환율)를 선택하세요.")
        rate, rate_source = _number(fx, "환율", positive=True), fx_source
    else:
        rate, rate_source = None, UNKNOWN
    won = _number(paid_krw, "원화 체결금액", positive=True) if paid_krw is not None else None
    signal_row = None
    reason = str(off_signal_reason or "").strip()
    if side == "매수":
        signal = signal or {}
        state = signal.get("state") if signal.get("state") in SIGNAL_STATES else UNKNOWN
        if state != "타점" and not reason:
            raise ValueError("타점이 아닌 매수입니다. 매수 이유를 한 줄 적어 주세요.")
        signal_row = {"state": state, "source": str(signal.get("source") or UNKNOWN),
                      "detail": str(signal.get("detail") or "")}
    return {
        "trade_key": trade_key(account, day, ticker, side, reference),
        "event": "trade", "side": side, "account": str(account).strip(), "trade_date": trade_day.isoformat(),
        "month_key": trade_day.isoformat()[:7], "ticker": ticker, "name": str(name).strip(),
        "quantity": str(qty), "price": str(unit), "currency": currency,
        "fee": str(fee_value) if fee_value is not None else None,
        "fx": str(rate) if rate is not None else None, "fx_source": rate_source,
        "paid_krw": str(int(won.quantize(Decimal(1), rounding=ROUND_HALF_UP))) if won is not None else None,
        "reference": str(reference).strip(), "memo": str(memo or "").strip(),
        "signal": signal_row, "off_signal_reason": reason if side == "매수" else "",
    }


def cancellation(row, note, *, today):
    """Append-only correction: the original row stays; a cancel row points at it."""
    note = str(note or "").strip()
    if not note:
        raise ValueError("취소 사유를 입력하세요.")
    if row.get("event") not in ("trade", "history") or not row.get("trade_key"):
        raise ValueError("취소할 원거래를 확인하세요.")
    return {"trade_key": "cancel:" + row["trade_key"].split(":", 1)[-1], "event": "cancel",
            "original": row["trade_key"], "trade_date": today.isoformat(), "month_key": row["month_key"],
            "account": row["account"], "ticker": row["ticker"], "side": row.get("side", ""), "memo": note}


def active_trades(rows):
    cancelled = {r.get("original") for r in rows if r.get("event") == "cancel"}
    trades = [r for r in rows if r.get("event") == "trade" and r.get("trade_key") not in cancelled]
    # Same-day buys are matched before same-day sells; within a side, entry order (reference) is kept.
    return sorted(trades, key=lambda r: (r["trade_date"], SIDES.index(r["side"]), r.get("reference", "")))


def _krw_per_unit(row):
    """KRW value of one unit's price (fees excluded), or None when it cannot be known."""
    qty, unit = Decimal(row["quantity"]), Decimal(row["price"])
    if row.get("paid_krw") is not None:
        return Decimal(row["paid_krw"]) / qty
    if row.get("fx") is not None:
        return unit * Decimal(row["fx"])
    return None


def _fee_share(row, qty):
    if row.get("fee") is None:
        return None
    return Decimal(row["fee"]) * qty / Decimal(row["quantity"])


def _fx_note(*rows):
    sources = {r.get("fx_source") for r in rows}
    if UNKNOWN in sources:
        return UNKNOWN
    return "기준환율 포함" if "기준환율" in sources else "실제"


def match_round_trips(rows, *, short_days=SHORT_HOLD_DAYS):
    """FIFO-match sells to earlier buys per (account, ticker).

    Returns (closed, open_lots, unmatched_sells). Fees are split pro rata by quantity. A sell
    with no earlier recorded buy (holdings bought before the journal) is reported as unmatched
    and gets no P/L.
    """
    lots = defaultdict(deque)
    closed, unmatched = [], []
    for row in active_trades(rows):
        key = (row["account"], row["ticker"])
        qty = Decimal(row["quantity"])
        if row["side"] == "매수":
            lots[key].append({"row": row, "left": qty})
            continue
        if row["currency"] != (lots[key][0]["row"]["currency"] if lots[key] else row["currency"]):
            unmatched.append({"row": row, "quantity": str(qty), "reason": "통화가 다른 매수분"})
            continue
        while qty > 0 and lots[key]:
            lot = lots[key][0]
            take = min(qty, lot["left"])
            buy = lot["row"]
            held = (date.fromisoformat(row["trade_date"]) - date.fromisoformat(buy["trade_date"])).days
            buy_fee, sell_fee = _fee_share(buy, take), _fee_share(row, take)
            gross = (Decimal(row["price"]) - Decimal(buy["price"])) * take
            pnl = gross - buy_fee - sell_fee if buy_fee is not None and sell_fee is not None else None
            buy_won, sell_won = _krw_per_unit(buy), _krw_per_unit(row)
            pnl_krw = None
            if pnl is not None and buy_won is not None and sell_won is not None:
                buy_rate = buy_won / Decimal(buy["price"])
                sell_rate = sell_won / Decimal(row["price"])
                pnl_krw = (sell_won * take - sell_fee * sell_rate) - (buy_won * take + buy_fee * buy_rate)
            cost = Decimal(buy["price"]) * take
            closed.append({
                "account": row["account"], "ticker": row["ticker"], "name": buy.get("name") or row.get("name"),
                "buy_date": buy["trade_date"], "sell_date": row["trade_date"], "quantity": take,
                "buy_price": Decimal(buy["price"]), "sell_price": Decimal(row["price"]), "currency": row["currency"],
                "holding_days": held, "short_term": held < short_days,
                "pnl": pnl, "pnl_pct": (pnl / cost * 100) if pnl is not None else None,
                "pnl_krw": pnl_krw, "fx_note": _fx_note(buy, row) if row["currency"] == "USD" else "원화 거래",
                "buy_signal": (buy.get("signal") or {}).get("state", UNKNOWN),
                "buy_reference": buy.get("reference"), "sell_reference": row.get("reference"),
            })
            lot["left"] -= take
            qty -= take
            if lot["left"] == 0:
                lots[key].popleft()
        if qty > 0:
            unmatched.append({"row": row, "quantity": str(qty), "reason": "앞선 매수 기록 없음"})
    open_lots = [{"account": k[0], "ticker": k[1], "buy_date": lot["row"]["trade_date"], "quantity": lot["left"],
                  "buy_price": Decimal(lot["row"]["price"]), "currency": lot["row"]["currency"],
                  "buy_signal": (lot["row"].get("signal") or {}).get("state", UNKNOWN)}
                 for k, queue in lots.items() for lot in queue]
    return closed, open_lots, unmatched


def _sum_known(values):
    known = [v for v in values if v is not None]
    return (sum(known, Decimal(0)) if known else None), len(values) - len(known)


def monthly_discipline(rows, month_key, *, short_days=SHORT_HOLD_DAYS):
    """Counts and realized P/L for one month (sell date decides the month of a round trip)."""
    trades = [r for r in active_trades(rows) if r["month_key"] == month_key]
    buys = [r for r in trades if r["side"] == "매수"]
    by_state = {s: sum(1 for r in buys if (r.get("signal") or {}).get("state", UNKNOWN) == s) for s in SIGNAL_STATES}
    closed, _, unmatched = match_round_trips(rows, short_days=short_days)
    month_closed = [c for c in closed if c["sell_date"][:7] == month_key]
    groups = {}
    for label, pick in (("타점 매수", lambda c: c["buy_signal"] == "타점"),
                        ("타점 외 매수", lambda c: c["buy_signal"] == "타점 외"),
                        ("타점 미확인", lambda c: c["buy_signal"] == UNKNOWN)):
        part = [c for c in month_closed if pick(c)]
        krw, krw_missing = _sum_known([c["pnl_krw"] for c in part])
        groups[label] = {"round_trips": len(part), "short_term": sum(c["short_term"] for c in part),
                         "pnl_krw": krw, "pnl_krw_missing": krw_missing}
    return {
        "month": month_key, "buys": len(buys), "sells": len(trades) - len(buys), "buy_signal_counts": by_state,
        "round_trips": len(month_closed), "short_term_round_trips": sum(c["short_term"] for c in month_closed),
        "short_hold_days": short_days, "by_buy_signal": groups,
        "unmatched_sells": sum(1 for u in unmatched if u["row"]["month_key"] == month_key),
    }


def app_signal(*, ticker, trade_day, today, monthly_rows):
    """The app's existing buy verdict for a buy (user decision 2026-12-05 17:00 KST).

    타점 = the monthly DCA '오늘 추가 가능액' is above 0 today. That amount already includes the
    오늘점검 gate, market guard and plan limits; nothing is recomputed here. A past date or a ticker
    outside today's monthly calculation is 미확인 (the verdict of that day was not stored).
    """
    ticker = str(ticker or "").strip().upper()
    if str(trade_day) != str(today):
        return {"state": UNKNOWN, "source": "지난 날짜", "detail": "그날 앱 판정은 저장돼 있지 않습니다"}
    row = next((r for r in monthly_rows or [] if str(r.get("ticker", "")).upper() == ticker), None)
    if row is None:
        return {"state": UNKNOWN, "source": "월적립 계산 대상 아님", "detail": "오늘 이 종목의 앱 매수 판정이 없습니다"}
    amount, gate = row.get("executable"), str(row.get("gate_text") or "")
    limit = str(row.get("limit") or "")
    if amount is None:
        return {"state": UNKNOWN, "source": "월적립 오늘 추가 가능액", "detail": " · ".join(x for x in (limit, gate) if x) or UNKNOWN}
    if float(amount) > 0:
        return {"state": "타점", "source": "월적립 오늘 추가 가능액", "detail": f"{float(amount):,.0f}원 · {gate}".strip(" ·")}
    return {"state": "타점 외", "source": "월적립 오늘 추가 가능액", "detail": " · ".join(x for x in ("0원", limit, gate) if x)}


HISTORY_COLUMNS = ("date", "broker", "name", "buy_qty", "sell_qty", "price_krw", "realized_krw", "note")


def _optional(value, label, *, signed=False):
    if value is None or (isinstance(value, float) and value != value) or str(value).strip() in ("", "nan", "None"):
        return None
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except InvalidOperation:
        raise ValueError(f"{label}을 확인하세요.") from None
    if not result.is_finite() or (not signed and result < 0):
        raise ValueError(f"{label}을 확인하세요.")
    return result


def prepare_history(record, *, account, today, sequence):
    """One imported past line (broker screen or file): kept as given, never FIFO-matched.

    Past lines have no stored app verdict, so their buys are 타점 미확인. ``realized_krw`` is the
    broker's figure (or a figure computed from the listed prices, said so in ``note``).
    """
    day = date.fromisoformat(str(record.get("date", "")).strip())
    if day > today:
        raise ValueError("미래 날짜는 가져올 수 없습니다.")
    name = str(record.get("name") or "").strip()
    if not name or not str(account or "").strip():
        raise ValueError("종목명과 계좌가 필요합니다.")
    buy = _optional(record.get("buy_qty"), "매수 수량") or Decimal(0)
    sell = _optional(record.get("sell_qty"), "매도 수량") or Decimal(0)
    if buy == 0 and sell == 0:
        raise ValueError("매수 또는 매도 수량이 필요합니다.")
    price = _optional(record.get("price_krw"), "단가")
    realized = _optional(record.get("realized_krw"), "실현손익", signed=True)
    broker = str(record.get("broker") or "").strip()
    identity = json.dumps([account, day.isoformat(), broker, name, str(buy), str(sell), str(price), str(realized), int(sequence)],
                          ensure_ascii=False)
    return {"trade_key": "history:" + sha256(identity.encode()).hexdigest(), "event": "history",
            "side": "매도" if sell > 0 else "매수", "account": str(account).strip(), "trade_date": day.isoformat(),
            "month_key": day.isoformat()[:7], "ticker": name[:20].upper(), "name": name, "broker": broker,
            "buy_qty": str(buy), "sell_qty": str(sell), "price_krw": str(price) if price is not None else None,
            "realized_krw": str(realized) if realized is not None else None,
            "note": str(record.get("note") or "").strip(), "signal": {"state": UNKNOWN, "source": "가져온 지난 거래"}}


def active_history(rows):
    cancelled = {r.get("original") for r in rows if r.get("event") == "cancel"}
    return sorted((r for r in rows if r.get("event") == "history" and r.get("trade_key") not in cancelled),
                  key=lambda r: r["trade_date"])


def history_by_month(rows):
    """Imported lines per month: trading days, buy/sell lines and the realized sum where given."""
    out = {}
    for r in active_history(rows):
        m = out.setdefault(r["month_key"], {"days": set(), "buy_lines": 0, "sell_lines": 0,
                                             "realized_krw": Decimal(0), "realized_missing": 0})
        m["days"].add(r["trade_date"])
        m["buy_lines"] += Decimal(r["buy_qty"]) > 0
        if Decimal(r["sell_qty"]) > 0:
            m["sell_lines"] += 1
            if r.get("realized_krw") is None:
                m["realized_missing"] += 1
            else:
                m["realized_krw"] += Decimal(r["realized_krw"])
    return {k: {**v, "days": len(v["days"])} for k, v in sorted(out.items())}


from stock_lab_core.report_build import register_loaded_source  # noqa: E402

register_loaded_source(__name__, __file__)
