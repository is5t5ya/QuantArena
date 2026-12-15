"""美元现金账本，金额以美分记账。历史实验与实际启动后的前瞻模拟共用执行函数。"""
from decimal import Decimal, ROUND_HALF_UP

from markets import us_calendar as cal
from markets.us_symbols import SYMBOLS

START = 10_000_000  # 美分
COST_BP = 5  # 包含冲击的示例单边摩擦费率，不代表真实券商费用


def cents(value):
    return int((Decimal(str(value)) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def cost(amount):
    return (amount * COST_BP + 5000) // 10000


def new():
    return dict(cash=START, unsettled=[], positions={}, fees=0, count=0, peak=START, draw=0.,
                settled_through="", executed="", last_mark="", close=START, prior=START)


def settle(book, day):
    if day < book["settled_through"]:
        raise ValueError("美股资金结算日期倒退")
    book["cash"] += sum(x["amount"] for x in book["unsettled"] if x["due"] <= day)
    book["unsettled"] = [x for x in book["unsettled"] if x["due"] > day]
    book["settled_through"] = day


def balance(book, prices):
    return (book["cash"] + sum(x["amount"] for x in book["unsettled"])
            + sum(p["qty"] * cents(prices[k]) for k, p in book["positions"].items()))


def orders(book, targets):
    """目标股数由决策日冻结，下一次开盘只允许按现金不足缩量。"""
    held = book["positions"]
    delta = {k: targets.get(k, 0) - held.get(k, {}).get("qty", 0)
             for k in dict.fromkeys([*targets, *held])}
    if any(k not in SYMBOLS or type(q) is not int or q < 0 for k, q in targets.items()):
        raise ValueError("美股仅支持样本内整股多头")
    return [dict(code=k, side="buy" if n > 0 else "sell", qty=abs(n))
            for k, n in sorted(delta.items(), key=lambda x: x[1] > 0) if n]


def execute(book, day, plan, bars):
    """仅使用当日开盘和是否已出现成交。不得用当日收盘收益决定成交股数。"""
    if not cal.trading(day) or day <= book["executed"]:
        raise ValueError("重复或无效的美股执行日")
    if len({x["code"] for x in plan}) != len(plan):
        raise ValueError("同一天同一标的只能有一笔净委托")
    for x in plan:
        b = bars.get(x["code"])
        if (not b or b["date"] != day or b["volume"] <= 0 or not cents(b["open"]) > 0
                or x["side"] not in ("buy", "sell") or type(x["qty"]) is not int or x["qty"] <= 0):
            raise ValueError("委托或开盘依据不完整")
        if x["side"] == "sell" and book["positions"].get(x["code"], {}).get("qty", 0) < x["qty"]:
            raise ValueError("美股可卖股数不足")
    due = cal.shift(day, settlement=True)
    settle(book, day)
    fills = []
    for x in plan:
        code, side, qty = x["code"], x["side"], x["qty"]
        price = cents(bars[code]["open"])
        pos = book["positions"].get(code, {"qty": 0, "basis": 0})
        if side == "buy":
            qty = min(qty, book["cash"] // price)
            while qty * price + cost(qty * price) > book["cash"]:
                qty -= 1
        amount = qty * price
        fee = cost(amount)
        if side == "buy" and qty:
            book["cash"] -= amount + fee
            book["positions"][code] = dict(qty=pos["qty"] + qty, basis=pos["basis"] + amount + fee)
        elif side == "sell":
            left = pos["qty"] - qty
            if left:
                pos["basis"] = (pos["basis"] * left + pos["qty"] // 2) // pos["qty"]
                pos["qty"] = left
            else:
                del book["positions"][code]
            book["unsettled"].append(dict(amount=amount - fee, due=due))
        book["fees"] += fee
        book["count"] += int(qty > 0)
        fills.append(dict(**x, day=day, filled=qty, price=price / 100, fee=fee / 100,
                          due=due if side == "sell" else None, source=bars[code]["source"],
                          reason="" if qty == x["qty"] else "已结算现金不足，余量取消"))
    book["executed"] = day
    return fills


def mark(book, day, prices):
    if day <= book["last_mark"]:
        raise ValueError("重复或倒序的美股估值日")
    settle(book, day)
    total = balance(book, prices)
    book["prior"], book["close"], book["last_mark"] = book["close"], total, day
    book["peak"] = max(book["peak"], total)
    book["draw"] = max(book["draw"], 100 * (1 - total / book["peak"]))
    return round((total / START - 1) * 100, 5)


def snapshot(book, prices, day):
    total = balance(book, prices)
    positions = []
    for k, p in book["positions"].items():
        value = cents(prices[k]) * p["qty"]
        positions.append(dict(code=k, name=SYMBOLS[k], qty=p["qty"], value=value/100,
                              price=cents(prices[k])/100, avg=round(p["basis"]/p["qty"]/100, 2),
                              pnl=(value-p["basis"])/100))
    prev = book["prior"] if book["last_mark"] == day else book["close"]
    return dict(total=total/100, cash=book["cash"]/100, positions=positions, daily=(total-prev)/100,
                unsettled=sum(x["amount"] for x in book["unsettled"])/100,
                due=min((x["due"] for x in book["unsettled"]), default=None),
                value=round(sum(p["value"] for p in positions), 2),
                net_pct=round(100*(total/START-1), 4), drawdown_pct=round(book["draw"], 4),
                trades=book["count"], costs=book["fees"]/100)
