"""按收盘截断的特征与开盘标签。数组的前两维为交易日、标的。"""
from dataclasses import dataclass

import numpy as np

from .universe import ALL, STOCKS

REGIMES = ("上涨", "下跌", "震荡", "高波动")
BASE = ("day", "week", "month", "ma10", "vol20", "volume")
CONTEXT = ("rel20", "spy20", "spy_vol", "breadth", "ex_date", "split_date")


@dataclass
class Market:
    days: list
    opening: np.ndarray
    closing: np.ndarray
    splits: np.ndarray
    base: np.ndarray
    context: np.ndarray
    regimes: list
    target: np.ndarray


def state(price, short, long, volatility):
    if volatility * np.sqrt(252) >= .25:
        return "高波动"
    if price > long and short > long:
        return "上涨"
    if price < long and short < long:
        return "下跌"
    return "震荡"


def build(days, panel):
    def matrix(name):
        return np.array([[r[name] for r in panel[k]] for k in ALL], dtype=float).T

    opening, closing, splits = matrix("open"), matrix("close"), matrix("split")
    n = len(STOCKS)
    spy = ALL.index("SPY")
    # 逐日累积已发生的拆股，将价格和成交量折回首日的股份单位。
    factor = np.cumprod(splits, axis=0)
    px, op, volume = closing*factor, opening*factor, matrix("volume")/factor
    ret = px[1:]/px[:-1] - 1
    y = np.full((len(days), n), np.nan)
    y[:-2] = (op[2:, :n]/op[1:-1, :n] - 1)*10000
    base = np.full((len(days), n, len(BASE)), np.nan)
    context = np.full((len(days), n, len(CONTEXT)), np.nan)
    phases = [None] * len(days)
    ex = matrix("ex")
    for t in range(20, len(days)):
        month = px[t]/px[t-20] - 1
        vol = ret[t-20:t].std(axis=0)
        relative_volume = np.log((volume[t]*factor[t]+1)/(volume[t-20:t].mean(axis=0)*factor[t]+1))
        base[t] = np.column_stack((ret[t-1], px[t]/px[t-5]-1, month,
                                   px[t]/px[t-9:t+1].mean(axis=0)-1, vol, relative_volume))[:n]
        context[t, :, 0] = month[:n] - month[spy]
        context[t, :, 1:4] = month[spy], vol[spy], (month[:n] > 0).mean()
        context[t, :, 4] = ex[t, :n]
        context[t, :, 5] = splits[t, :n] != 1
        if t >= 199:
            phases[t] = state(px[t, spy], px[t-49:t+1, spy].mean(),
                              px[t-199:t+1, spy].mean(), vol[spy])
    if not np.isfinite(base[20:]).all() or not np.isfinite(y[:-2]).all():
        raise ValueError("特征或价格标签无效")
    return Market(days, opening, closing, splits, base, context, phases, y)
