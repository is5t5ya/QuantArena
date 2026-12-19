"""V2 整股模拟。历史回放与前瞻观察共用同一套现金、拆股和成交规则。"""
from datetime import date, timedelta
from functools import lru_cache

from core.us_book import cents, START, COST_BP
from markets import us_calendar as cal
from .history import HOLIDAYS
from .universe import ALL

_BANK = {"2022-10-10", "2022-11-11", "2023-10-09", "2024-10-14", "2024-11-11"}


@lru_cache(maxsize=4096)
def due(day):
    if day >= "2025-01-01":
        if not cal.trading(day):
            raise ValueError("非美股交易日")
        return cal.shift(day, settlement=True)
    if day < "2022-01-03":
        raise ValueError("回放的交收日历始于 2022 年")
    dt = date.fromisoformat(day)
    if dt.isoformat() != day or dt.weekday() >= 5 or dt.strftime("%m%d") in HOLIDAYS[dt.year].split():
        raise ValueError("历史执行日无效")
    left = 2 if day < "2024-05-28" else 1
    while left:
        dt += timedelta(days=1)
        if dt.year >= 2025:
            return cal.shift((dt-timedelta(days=1)).isoformat(), settlement=True)
        if dt.weekday() < 5 and dt.strftime("%m%d") not in HOLIDAYS[dt.year].split() and dt.isoformat() not in _BANK:
            left -= 1
    return dt.isoformat()


def quote(values):
    prices = {code: cents(float(v)) for code, v in zip(ALL, values, strict=True)}
    if any(v < 1 for v in prices.values()):
        raise ValueError("报价低于一美分")
    return prices


def actions(ratios):
    return {code: float(r) for code, r in zip(ALL, ratios, strict=True) if r != 1}


def fresh():
    return dict(cash=START, pending=[], held={}, value=START, peak=START, draw=0.,
                fees=0, trades=0, turnover=0., exposure=0., days=0, day="", marked="")


def _cost(amount, rate):
    return (amount*rate+5000)//10000


def _convert(quantities, splits):
    converted = {}
    for k, n in quantities.items():
        if k not in ALL or type(n) is not int or n < 0:
            raise ValueError("V2 只允许样本内整股多头")
        qty = n*splits.get(k, 1)
        if not float(qty).is_integer() or qty < 0:
            raise ValueError("公司行动导致零股，需人工核对")
        if qty:
            converted[k] = int(qty)
    return converted


def execute(book, day, target, opening, splits, rate=COST_BP, *, cancel=False):
    """使用已冻结目标。未结算的卖款计入净值但不可买入。"""
    if book["day"] != book["marked"] or day <= book["day"] or type(rate) is not int or not 0 <= rate <= 10000:
        raise ValueError("重复、倒序执行或费用无效")
    if any(k not in ALL or not 0 < v < float("inf") for k, v in splits.items()):
        raise ValueError("拆股信息无效")
    held = _convert(book["held"], splits)
    planned = held.copy() if cancel else _convert(target, splits)
    changes = [(k, planned.get(k, 0)-held.get(k, 0)) for k in dict.fromkeys([*planned, *held])]
    if any(type(opening.get(k)) is not int or opening[k] <= 0 for k, n in changes if n):
        raise ValueError("无有效开盘依据")
    settle_day = due(day)
    cash = book["cash"] + sum(item["amount"] for item in book["pending"] if item["due"] <= day)
    pending = [item for item in book["pending"] if item["due"] > day]
    fills, amount_today, fees_today = [], 0, 0
    for code, delta in sorted(changes, key=lambda p: p[1] > 0):
        if not delta:
            continue
        px = opening[code]
        qty = abs(delta)
        if delta > 0:
            qty = min(qty, cash//px)
            while qty*px+_cost(qty*px, rate) > cash:
                qty -= 1
        amt = px*qty
        charge = _cost(amt, rate)
        if delta > 0:
            cash -= amt+charge
        else:
            pending.append(dict(due=settle_day, amount=amt-charge))
        left = held.get(code, 0) + (qty if delta > 0 else -qty)
        if left:
            held[code] = left
        else:
            held.pop(code, None)
        fills.append(dict(code=code, side="buy" if delta > 0 else "sell",
                          requested=abs(delta), filled=qty, cents=px, fee=charge))
        amount_today += amt
        fees_today += charge
    book.update(day=day, cash=cash, held=held, pending=pending)
    book["trades"] += sum(int(x["filled"] > 0) for x in fills)
    book["fees"] += fees_today
    book["turnover"] += amount_today/book["value"]
    return fills


def mark(book, closing):
    if book["day"] <= book["marked"]:
        raise ValueError("未执行或重复估值")
    invested = sum(closing[k]*n for k, n in book["held"].items())
    equity = book["cash"] + sum(x["amount"] for x in book["pending"]) + invested
    if book["cash"] < 0 or not 0 <= invested <= equity or equity <= 0:
        raise ValueError("现金、权益或持仓约束失效")
    ret = equity/book["value"]-1
    book["value"] = equity
    book["peak"] = max(book["peak"], equity)
    book["draw"] = max(book["draw"], 1-equity/book["peak"])
    book["days"] += 1
    book["marked"] = book["day"]
    book["exposure"] += invested/equity
    return ret


def summary(book):
    return dict(net=round(100*(book["value"]/START-1), 4), draw=round(book["draw"]*100, 4),
                fees=book["fees"]/100, trades=book["trades"], value=book["value"]/100,
                invested=round(100*book["exposure"]/max(1, book["days"]), 3),
                turnover=round(book["turnover"], 4), days=book["days"])
