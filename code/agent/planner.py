"""可复算的日频基线。预测、风险限制和模拟账户执行分离。"""
from statistics import fmean, pstdev
from math import log
from operator import mul
from typing import NamedTuple

VERSION = "ridge-cn-01"
FACTORS = ("单日涨跌", "5 日动量", "20 日动量", "均线偏离", "20 日波动", "相对成交量")
POOL = ("600036", "000001", "600900", "601318", "000333", "000858", "600030", "600519")


def features(rows, i):
    bars = rows[i - 20:i + 1]
    prices = [b["close"] for b in bars]
    daily = [b / a - 1 for a, b in zip(prices, prices[1:])]
    return [
        daily[-1], prices[-1] / prices[-6] - 1, prices[-1] / prices[0] - 1,
        prices[-1] / fmean(prices[-10:]) - 1, pstdev(daily),
        log((bars[-1]["volume"] + 1) / (fmean(b["volume"] for b in bars[:-1]) + 1)),
    ]


def solve(a, b):
    # 标准化特征的正则化法方程是正定的，维度固定为 6。
    system = [row[:] + [rhs] for row, rhs in zip(a, b)]
    for i, row in enumerate(system):
        pivot = row[i]
        row[:] = [x / pivot for x in row]
        for j, other in enumerate(system):
            if j != i:
                ratio = other[i]
                other[:] = [x - ratio * y for x, y in zip(other, row)]
    return [row[-1] for row in system]


class RidgeFit(NamedTuple):
    intercept: float
    contributions: list
    design: list
    centered: list
    weights: list

    def predict_bp(self, weight=1.0):
        return round((self.intercept + sum(c * weight for c in self.contributions)) * 10000, 2)


def fit(xs, ys, now):
    """在同一训练窗内标准化和拟合。now 只用于最后一步预测。"""
    means = [fmean(column) for column in zip(*xs)]
    scales = [max(1e-6, pstdev(col)) for col in zip(*xs)]

    def standardize(x):
        return [max(-4, min(4, (v - m) / d)) for v, m, d in zip(x, means, scales)]
    z = [standardize(row) for row in xs]
    cols = list(zip(*z))
    intercept = fmean(ys)
    a = [[sum(map(mul, left, right)) + (40 if i == j else 0)
          for j, right in enumerate(cols)] for i, left in enumerate(cols)]
    centered = [v - intercept for v in ys]
    b = [sum(map(mul, col, centered)) for col in cols]
    weights = solve(a, b)
    contributions = [w * v for w, v in zip(weights, standardize(now))]
    return RidgeFit(intercept, contributions, z, centered, weights)


def score(rows, *, weight=1.0):
    """末日收盘后打分。标签为下一次开盘到再下一次开盘之间的收益。"""
    if len(rows) < 102:
        raise ValueError("可用日线不足 102 根")
    xs, ys = [], []
    for i in range(max(20, len(rows) - 162), len(rows) - 2):
        xs.append(features(rows, i))
        ys.append(rows[i + 2]["open"] / rows[i + 1]["open"] - 1)
    now = features(rows, len(rows) - 1)
    fitted = fit(xs, ys, now)
    contributions = [c * weight for c in fitted.contributions]
    top = sorted(range(len(FACTORS)), key=lambda i: abs(contributions[i]), reverse=True)[:2]
    drivers = [{"name": FACTORS[i], "bp": round(contributions[i] * 10000, 2)} for i in top]
    return {"score_bp": fitted.predict_bp(weight),
            "days": len(xs), "volatility": round(now[4] * 100, 3), "drivers": drivers,
            "start": rows[-len(xs) - 2]["date"], "end": rows[-1]["date"]}


def plan(series, quotes, account, date):
    return make_plan(series, quotes, account, date, version=VERSION, min_bars=102, weight=1.0)


def make_plan(series, quotes, account, date, *, version, min_bars, weight):
    """主模型和挑战模型共用报价、风险、名额和股数约束。"""
    held = {p["code"]: p["qty"] for p in account["positions"]}
    items = []
    for code in POOL:
        bars = [b for b in series.get(code, []) if b["date"] <= date]
        q = quotes.get(code)
        pos = held.get(code, 0)
        item = {"code": code, "name": q["name"] if q else code, "qty": pos, "target": pos,
                "score_bp": None, "reason": "缺少同日完整行情，保留原状"}
        items.append(item)
        if not q or not bars or bars[-1]["date"] != date or q["asof"][:10] != date:
            continue
        close = bars[-1]["close"]
        if min(close, q["price"], bars[-1]["volume"]) <= 0 or abs(q["price"] - close) > .011:
            item["reason"] = "收盘数据不一致或无成交，保留原状"
            continue
        if len(bars) < min_bars or not all(b["open"] > 0 and b["close"] > 0 for b in bars):
            item["reason"] = "有效历史不足，暂不评分"
            continue
        item.update(score(bars, weight=weight), close=close)
        item["target"] = 0
    slots = max(0, 4 - sum(x["qty"] > 0 and x["score_bp"] is None for x in items))
    for item in sorted((x for x in items if x["score_bp"] is not None),
                       key=lambda x: -x["score_bp"]):
        if item["score_bp"] <= 10:
            item["reason"] = "模型分值未超过实验门槛 10 bp"
        elif item["volatility"] > 4:
            item["reason"] = "近 20 日波动超过实验上限"
        elif slots <= 0:
            item["reason"] = "本轮模拟名额已满"
        else:
            quantity = int(account["total"] * .20 / (100 * item["close"])) * 100
            if quantity:
                item["target"] = quantity
                slots -= 1
                item["reason"] = "分值进入可用名额，按模拟资产的 20% 取整手"
            else:
                item["reason"] = "一手金额超过模拟单只预算"
    for item in items:
        item["delta"] = item["target"] - item["qty"]
    return {"date": date, "version": version, "items": items}
