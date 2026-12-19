"""固定方案的前推预测。标签、预测使用基点，便于同费用比较。"""
from dataclasses import dataclass

import numpy as np

from .universe import POOL, STOCKS

FIRST_SIGNAL = "2021-12-31"
WINDOW = 1260
STEP = 21
SEED = 20261219
ROUNDS = 64
NAMES = {
    "mean": "160 日历史均值", "solo160": "逐股岭回归 · 160 日",
    "fixed160": "逐股 160 日 · 定期重估",
    "solo": "逐股岭回归 · 长窗", "pool12": "12 股联合回归", "pool": "30 股联合回归",
    "context": "联合回归加市场环境", "rich": "联合回归加财务资料",
    "lgb": "LightGBM", "xgb": "XGBoost", "blend": "三模型等权",
}


@dataclass
class Forecast:
    start: int
    scores: dict
    folds: list


def ridge(x, y, test, *, pooled):
    """逐股截距。联合模型共用标准化尺度和斜率，惩罚按股票数同比例放大。"""
    center = y.mean(axis=0)
    mean = x.mean(axis=0)
    scale = np.maximum(x.std(axis=(0, 1) if pooled else 0), 1e-6)

    def normalize(a):
        return ((a-mean)/scale).clip(-4, 4)

    z, query = normalize(x), normalize(test)
    reg = np.eye(z.shape[-1])*40
    if pooled:
        design = z.reshape(-1, z.shape[-1])
        target = (y-center).ravel()
        coef = np.linalg.solve(design.T @ design + reg*y.shape[1], design.T @ target)
        return query @ coef + center
    design = z.transpose(1, 0, 2)
    xt = design.swapaxes(-1, -2)
    coef = np.linalg.solve(xt @ design + reg, xt @ (y-center).T[:, :, None])
    return (query * coef[:, :, 0]).sum(axis=2) + center


def trees(x, y, test):
    from lightgbm import Dataset, train
    import xgboost as xgb

    def flatten(a):
        return np.ascontiguousarray(a.reshape(-1, a.shape[-1]), dtype=np.float32)

    a, b = flatten(x), flatten(test)
    label = y.astype(np.float32).ravel()
    shape = test.shape[:2]
    shared = dict(max_depth=4, learning_rate=.04, seed=SEED, max_bin=127)
    lgb = train(dict(**shared, objective="regression", num_leaves=16, min_data_in_leaf=100,
                     lambda_l2=40., deterministic=True, force_col_wise=True, num_threads=1, verbosity=-1),
                Dataset(a, label=label), num_boost_round=ROUNDS)
    other = xgb.train(dict(**shared, objective="reg:squarederror", tree_method="hist",
                           reg_lambda=40., min_child_weight=100, nthread=1),
                      xgb.DMatrix(a, label=label, nthread=1), num_boost_round=ROUNDS)
    return lgb.predict(b, num_threads=1).reshape(shape), other.inplace_predict(b).reshape(shape)


def window(t, size):
    # Python 左闭右开，最大特征下标 t−2，标签终点刚好是 t 的开盘。
    start = t - size - 1
    if start < 20:
        raise ValueError("没有足够的已成熟标签")
    return slice(start, t-1)


def forecast(market, evidence, *, first=FIRST_SIGNAL, length=WINDOW, step=STEP, fit_trees=trees):
    dates, base, y = market.days, market.base, market.target
    start, n = dates.index(first), len(STOCKS)
    context = np.concatenate([base, market.context], axis=-1)
    features = np.concatenate([context, evidence], axis=-1)
    if step < 1 or length < 1 or not np.isfinite(features[20:]).all():
        raise ValueError("训练配置或特征无效")
    scores = {k: np.empty((len(dates)-start, len(POOL) if k == "pool12" else n)) for k in NAMES}
    folds = []
    for t in range(start, len(dates)):
        sl = window(t, 160)
        i = t-start
        scores["mean"][i] = y[sl].mean(axis=0)
        scores["solo160"][i] = ridge(base[sl], y[sl], base[t:t+1], pooled=False)[0].round(2)
        if i % step:
            continue
        train = window(t, length)
        end = min(t+step, len(dates))
        test, dest = slice(t, end), slice(i, end-start)
        scores["fixed160"][dest] = ridge(base[sl], y[sl], base[test], pooled=False).round(2)
        folds.append(dict(train_start=dates[train.start], train_last=dates[train.stop-1],
                          label_end=dates[train.stop+1], first=dates[t], last=dates[end-1],
                          days=length, examples=length*n))
        for method, xs in (("solo", base), ("pool12", base), ("pool", base),
                           ("context", context), ("rich", features)):
            m = len(POOL) if method == "pool12" else n
            scores[method][dest] = ridge(xs[train, :m], y[train, :m], xs[test, :m],
                                         pooled=method != "solo")
        scores["lgb"][dest], scores["xgb"][dest] = fit_trees(features[train], y[train], features[test])
    scores["blend"] = (scores["rich"] + scores["lgb"] + scores["xgb"])/3
    if not all(np.isfinite(s).all() for s in scores.values()):
        raise ValueError("预测产生非有限值")
    return Forecast(start, scores, folds)
