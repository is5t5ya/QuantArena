"""只用信号日当时已知的 160 个标签，逐日比较两版模型和同股训练均值。"""
from math import fsum, sqrt
from operator import mul
from typing import NamedTuple

from . import planner

VERSION = "walk-v1"
CHALLENGER = "shrink-cn-01"
WEIGHT = .25  # 固定保留四分之一因子贡献，回到同股训练均值的权重为 75%。
WINDOW = 160
MIN_BARS = 20 + WINDOW + 2  # 20 天特征预热，最后两日的预测标签尚未到齐。


def _visible(rows, day):
    bars = [r for r in rows if r["date"] <= day]
    if any(a["date"] >= b["date"] for a, b in zip(bars, bars[1:])):
        raise ValueError("日线须按交易日严格递增")
    return bars


def challenger_plan(series, quotes, account, day):
    """独立账户的收盘计划，历史不足时保留原仓位。"""
    hist = {c: _visible(series.get(c, []), day) for c in planner.POOL}
    closed = {c: q for c, q in quotes.items()
              if q.get("code") == c and q.get("asof", "")[11:16] >= "15:00"}
    return planner.make_plan(hist, closed, account, day, version=CHALLENGER,
                             min_bars=MIN_BARS, weight=WEIGHT)


class _Loss(NamedTuple):
    day: str
    train_mean: float
    train_ridge: float
    train_shrink: float
    mean: float
    ridge: float
    shrink: float


def _walk(bars):
    if len(bars) < MIN_BARS + 2:
        return
    if any(row["open"] <= 0 or row["close"] <= 0 for row in bars):
        raise ValueError("滚动验证需要有效的开盘价和收盘价")
    # 每日特征只算一次。信号 t 使用 t−161 至 t−2 的特征和标签。
    xs, ys = [], []
    for t in range(20, len(bars) - 2):
        xs.append(planner.features(bars[:t+1], t))
        if t >= 22:
            ys.append(bars[t]["open"] / bars[t-1]["open"] - 1)
        if t < MIN_BARS - 1 or bars[t]["volume"] <= 0:
            continue
        fit = planner.fit(xs[-WINDOW-2:-2], ys[-WINDOW:], xs[-1])
        ridge_bp = fit.predict_bp()
        shrink_bp = fit.predict_bp(WEIGHT)
        # 拟合内按每个训练窗重复计数。验证时同股同一信号只计一次。
        mean_ss = ridge_ss = shrink_ss = 0.0
        for x, y in zip(fit.design, fit.centered):
            effect = sum(map(mul, x, fit.weights))
            mean_ss += y*y
            ridge_ss += (y-effect)**2
            shrink_ss += (y-WEIGHT*effect)**2
        realized = bars[t+2]["open"] / bars[t+1]["open"] - 1
        yield _Loss(bars[t]["date"], mean_ss, ridge_ss, shrink_ss,
                    (realized-fit.intercept)**2, (realized-ridge_bp/10000)**2,
                    (realized-shrink_bp/10000)**2)


def _summary(rows):
    dates = sorted({r.day for r in rows})
    n = len(rows)
    train_base = fsum(r.train_mean for r in rows)
    base = fsum(r.mean for r in rows)

    def rmse(sse):
        return round(10000 * sqrt(sse / n), 4) if n else None

    def metrics(train, oos):
        train_pct = round(100 * (1 - train/train_base), 4) if train_base else None
        oos_pct = round(100 * (1 - oos/base), 4) if base else None
        warning = ""
        if not n:
            warning = "尚无完整验证样本"
        elif oos_pct is None or train_pct is None:
            warning = "均值基准误差为零，无法比较相对改善"
        elif oos_pct < 0:
            warning = ("训练内改善、样本外退化，存在过拟合迹象"
                       if train_pct > 0 else "样本外预测误差高于同股训练均值")
        return dict(train_pct=train_pct, oos_pct=oos_pct, rmse_bp=rmse(oos), warning=warning)

    return dict(start=dates[0] if dates else None, end=dates[-1] if dates else None,
                days=len(dates), count=n, mean_rmse_bp=rmse(base),
                ridge=metrics(fsum(r.train_ridge for r in rows), fsum(r.ridge for r in rows)),
                challenger_metrics=metrics(fsum(r.train_shrink for r in rows), fsum(r.shrink for r in rows)))


def validate(series, day):
    """百分比为相对每股 160 条训练标签均值的均方误差改善，正值较好，和组合收益分开。"""
    rows, stocks = [], []
    for code in planner.POOL:
        losses = list(_walk(_visible(series.get(code, []), day)))
        stocks.append(dict(code=code, **_summary(losses)))
        rows.extend(losses)
    dates = sorted({r.day for r in rows})
    segments = []
    for i in range(3):
        group = set(dates[i*len(dates)//3:(i+1)*len(dates)//3])
        if group:
            segments.append(_summary([r for r in rows if r.day in group]))
    return dict(status="ready" if rows else "insufficient", version=VERSION, date=day,
                baseline=planner.VERSION, challenger=CHALLENGER, weight=WEIGHT, window=WINDOW,
                segments=segments, stocks=stocks, **_summary(rows))
