"""同一份信号、相同交易规则的样本外误差与组合回放。"""
import numpy as np
from scipy.stats import rankdata

from . import committee, ledger
from .features import REGIMES
from .models import SEED, STEP
from .universe import POOL, STOCKS


def split_groups(days, phases):
    return {"all": np.ones(len(days), dtype=bool),
            **{y: np.array([d[:4] == y for d in days]) for y in sorted({d[:4] for d in days})},
            **{r: np.array([p == r for p in phases]) for r in REGIMES}}


def _rank_corr(pred, actual):
    # 并列者取平均名次。横截面完全相同时该日没有可计算的排序相关性。
    a, b = rankdata(pred, axis=1), rankdata(actual, axis=1)
    a -= a.mean(axis=1, keepdims=True)
    b -= b.mean(axis=1, keepdims=True)
    denom = np.linalg.norm(a, axis=1)*np.linalg.norm(b, axis=1)
    return np.divide((a*b).sum(axis=1), denom, out=np.full(len(a), np.nan), where=denom > 0)


def _gap(loss, reference):
    den = float(reference.mean())
    return round(100*(float(loss.mean())/den-1), 5) if den > 0 else None


def _interval(loss, ref, blocks):
    if blocks is None:
        return None
    sampled = ref[blocks].mean(axis=1)
    if (sampled <= 0).any():
        return None
    ratio = 100*(loss[blocks].mean(axis=1)/sampled - 1)
    return np.quantile(ratio, [.025, .975]).round(5).tolist()


def bootstrap(n, width=STEP, repeats=1000):
    """对交易日而非股票抽样。所有方法共用同一批连续区间。"""
    if n < 2*width:
        return None
    starts = np.random.default_rng(SEED).integers(0, n-width+1, (repeats, (n+width-1)//width))
    return (starts[..., None]+np.arange(width)).reshape(repeats, -1)[:, :n]


def predictive(market, pred, count):
    a = pred.start
    y = market.target[a:-2, :count]
    if not len(y) or not np.isfinite(y).all():
        raise ValueError("评估期没有足够的已成熟标签")
    groups = split_groups(market.days[a:-2], market.regimes[a:-2])
    blocks = bootstrap(len(y))
    all_scores = {k: s[:-2, :count] for k, s in pred.scores.items() if s.shape[1] >= count}
    losses = {k: ((s-y)**2).mean(axis=1) for k, s in all_scores.items()}
    table = {}
    for method, scores in all_scores.items():
        corr, loss = _rank_corr(scores, y), losses[method]
        rows = {}
        for group, mask in groups.items():
            if not mask.any():
                rows[group] = dict(days=0)
                continue
            valid = mask & np.isfinite(corr)
            rows[group] = dict(days=int(mask.sum()), samples=int(mask.sum())*count,
                               rmse_bp=round(float(np.sqrt(loss[mask].mean())), 4),
                               gap=_gap(loss[mask], losses["mean"][mask]),
                               ic=round(float(corr[valid].mean()), 5) if valid.any() else None,
                               ic_days=int(valid.sum()))
        rows["all"]["interval"] = _interval(loss, losses["mean"], blocks)
        table[method] = rows
    contrasts = [("fixed160", "solo160"), ("solo", "fixed160"), ("pool", "solo"), ("context", "pool"),
                 ("rich", "context"), ("lgb", "rich"), ("xgb", "rich"), ("blend", "rich")]
    if count == len(POOL):
        contrasts += [("pool12", "solo"), ("pool", "pool12")]
    pairs = [dict(method=k, ref=r, gap=_gap(losses[k], losses[r]),
                  interval=_interval(losses[k], losses[r], blocks)) for k, r in contrasts]
    return dict(stocks=count, first=market.days[a], last=market.days[-3], table=table, pairs=pairs)


def _by_group(ret, groups):
    rows = {}
    for name, mask in groups.items():
        if name == "all":
            continue
        rows[name] = dict(days=int(mask.sum()),
                          net=round(float(100*((1+ret[mask]).prod()-1)), 4) if mask.any() else None)
    return rows


def replay(market, start, notes, rate, *, skip=None, keep_path=False):
    books = {method: ledger.fresh() for method in committee.METHODS}
    n = len(notes)-1
    if n != len(market.days)-start-1 or n < 1:
        raise ValueError("信号与执行区间不匹配")
    returns = {k: np.empty(n) for k in books}
    closing = ledger.quote(market.closing[start])
    for i, note in enumerate(notes[:-1]):
        t = start+i+1
        if note["day"] != market.days[t-1]:
            raise ValueError("信号日不连续")
        day = market.days[t]
        opening, new_close = ledger.quote(market.opening[t]), ledger.quote(market.closing[t])
        splits = ledger.actions(market.splits[t])
        for method, book in books.items():
            target, _ = committee.allocate(method, note, book["held"], book["value"], closing,
                                           rate, started=bool(book["days"]))
            ledger.execute(book, day, target, opening, splits, rate, cancel=day == skip)
            returns[method][i] = ledger.mark(book, new_close)
        closing = new_close
    report = {k: ledger.summary(book) for k, book in books.items()}
    if keep_path:
        days = market.days[start+1:]
        groups = split_groups(days, market.regimes[start:-1])
        for k, r in returns.items():
            report[k]["groups"] = _by_group(r, groups)
            report[k]["path"] = ((np.cumprod(1+r)-1)*100).round(5).tolist()
    return report


def compare(market, evidence, pred):
    notes = [committee.signal(market, evidence, pred, t) for t in range(pred.start, len(market.days))]
    base = replay(market, pred.start, notes, ledger.COST_BP, keep_path=True)
    sensitivity = {str(rate): replay(market, pred.start, notes, rate) for rate in (0, 10)}
    sensitivity["skip_open"] = replay(market, pred.start, notes, ledger.COST_BP, skip="2023-01-24")
    return dict(days=market.days[pred.start+1:], fees_bp=ledger.COST_BP, results=base,
                sensitivity=sensitivity, forecasts=predictive(market, pred, len(STOCKS)),
                original=predictive(market, pred, len(POOL))), notes
