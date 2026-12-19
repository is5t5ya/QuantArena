"""五个互不读票的规则 Agent 各自提名。第二轮公开质疑，最后统一执行仓位限制。"""
from .models import NAMES
from .universe import COMPANIES, POOL, STOCKS

AGENTS = ("rich", "lgb", "xgb", "trend", "fundamental")
LABELS = {"rich": "联合回归", "lgb": "LightGBM", "xgb": "XGBoost",
          "trend": "相对趋势", "fundamental": "财务变化"}
BUDGET = {"上涨": 1., "下跌": .5, "震荡": 1., "高波动": .25}
METHODS = {
    "v1": "原 12 股 · 逐股 160 日", "pool12": "原 12 股 · 同池联合",
    "expanded12": "原 12 股 · 扩池训练", "equal12": "原 12 股 · 等权",
    **{k: v for k, v in NAMES.items() if k != "pool12"},
    "buffer": "等权信号加持仓缓冲", "scaled": "缓冲加市场状态", "vote": "独立提名",
    "debate": "提名加质疑", "equal": "30 股等权", "SPY": "标普 500 ETF", "QQQ": "纳指 100 ETF",
}
SHADOW = ("v1", "mean", "pool", "rich", "lgb", "xgb", "blend", "buffer", "scaled",
          "vote", "debate", "equal", "SPY", "QQQ")


def equal_lots(names, equity, close):
    """整股近等权。每只至少一股，再用余额优先减小与等额预算的偏差。"""
    budget = equity*8//10
    each = budget/len(names)
    if sum(close[k] for k in names) > budget:
        raise ValueError("当前预算无法覆盖等权样本池的每只一股")
    lots = {k: max(1, int(each//close[k])) for k in names}
    remaining = budget-sum(close[k]*q for k, q in lots.items())
    while remaining < 0:
        k = max((k for k in names if lots[k] > 1), key=lambda k: lots[k]*close[k])
        lots[k] -= 1
        remaining += close[k]
    errors = {k: each-lots[k]*close[k] for k in names}
    for k in sorted(names, key=lambda k: (close[k]-2*errors[k], k)):
        if 2*errors[k] > close[k] and remaining >= close[k]:
            lots[k] += 1
            remaining -= close[k]
    return lots


def _nominate(values, threshold):
    return sorted((k for k in values if values[k] > threshold), key=lambda k: (-values[k], k))[:6]


def council(stocks):
    # 量价 Agent 用基点门槛。趋势和财务 Agent 按各自量纲的正值提名。
    ballots = {a: _nominate({k: s["scores"][a] for k, s in stocks.items()}, 10.)
               for a in AGENTS[:3]}
    ballots["trend"] = _nominate({k: s["trend"] for k, s in stocks.items()}, 0.)
    ballots["fundamental"] = _nominate(
        {k: s["income"]+s["revision"] for k, s in stocks.items() if s["income"] is not None
         and s["revision"] is not None}, 0.)
    decisions = {}
    for k, s in stocks.items():
        supporters = [a for a in AGENTS if k in ballots[a]]
        critics = [a for a in AGENTS[:3] if s["scores"][a] <= -10.]
        if (s["income"] is not None and s["revision"] is not None
                and s["income"] < 0 and s["revision"] < 0):
            critics.append("fundamental")
        # 同一提名不因其他选手发言改变。反对较强时仅降低该标的名额或金额。
        factor = 0. if len(critics) >= 2 else .5 if critics else 1.
        decisions[k] = dict(supporters=supporters, critics=critics, factor=factor,
                            verdict="不足两票" if len(supporters) < 2 else
                            {1.: "通过", .5: "质疑后减半", 0.: "两方以上反对，否决"}[factor])
    return ballots, decisions


def signal(market, evidence, predictions, t):
    stocks = {}
    i = t-predictions.start
    for j, code in enumerate(STOCKS):
        profits, has_income, revision, has_revision = evidence[t, j, :4]
        scores = {k: float(values[i, j]) for k, values in predictions.scores.items() if j < values.shape[1]}
        stocks[code] = dict(scores=scores, vol=round(float(market.base[t, j, 4])*100, 3),
                            trend=float(market.context[t, j, 0]),
                            income=float(profits) if has_income else None,
                            revision=float(revision) if has_revision else None)
    ballots, decisions = council(stocks)
    return dict(day=market.days[t], phase=market.regimes[t], stocks=stocks,
                ballots=ballots, decisions=decisions)


def allocate(method, note, held, equity, close, fee_bp, *, started):
    """收盘价、美分资产、整股目标。次日只能按可用现金缩量。"""
    if method not in METHODS:
        raise ValueError("未登记的实验方法")
    if method in ("SPY", "QQQ", "equal", "equal12"):
        if started:
            return dict(held), {}
        if method in ("SPY", "QQQ"):
            return {method: equity*10000//(close[method]*(10000+fee_bp))}, {}
        names = POOL if method == "equal12" else STOCKS
        return equal_lots(names, equity, close), {}

    buffered = method in ("buffer", "scaled", "vote", "debate")
    scale = BUDGET[note["phase"]] if method in ("scaled", "vote", "debate") else 1.
    debating = method in ("vote", "debate")
    field = "blend" if buffered else {"v1": "solo160", "expanded12": "pool"}.get(method, method)
    names = POOL if method in ("v1", "pool12", "expanded12") else STOCKS
    reviews, stocks = note["decisions"], note["stocks"]

    def key(k):
        votes = len(reviews[k]["supporters"]) if debating else 0
        return -votes, -stocks[k]["scores"][field] - (10 if buffered and k in held else 0), k

    target, sectors, reasons = {}, {}, {}
    for k in sorted(names, key=key):
        score = stocks[k]["scores"][field]
        sector = COMPANIES[k][1]
        keep = buffered and k in held
        factor = reviews[k]["factor"] if method == "debate" else 1.
        if stocks[k]["vol"] > 4.:
            reason = "20 日波动率超过 4%"
        elif score <= (0. if keep else 10.):
            reason = "预测未过门槛"
        elif debating and len(reviews[k]["supporters"]) < 2:
            reason = "不足两票"
        elif not factor:
            reason = "质疑后否决"
        elif len(target) >= 4:
            reason = "名额已满"
        elif sectors.get(sector, 0) >= 2:
            reason = "行业上限"
        else:
            cap = int(equity*scale*factor/5)
            qty = cap // close[k]
            if keep and (score <= 10 or cap-held[k]*close[k] < equity*.02):
                qty = min(held[k], qty)
            if qty > 0:
                target[k] = qty
                sectors[sector] = sectors.get(sector, 0)+1
            reason = f"目标 {qty} 股" if qty else "预算不足一股"
        reasons[k] = reason
    return target, reasons
