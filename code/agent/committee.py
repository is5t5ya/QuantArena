"""三份独立意见与一轮反证。全程只接触信号日收盘前已知的量价。"""
from statistics import fmean

from .planner import POOL, plan


def _side(x, threshold=0):
    return int(x > threshold) - int(x < -threshold)


def _flow(changes, volumes):
    """上涨日与下跌日的成交量之差占比。没有逐笔买卖方向信息。"""
    return sum(_side(r)*v for r,v in zip(changes,volumes)) / max(1,sum(volumes))


def panel(rows, estimate):
    close = [b["close"] for b in rows[-21:]]
    volume = [b["volume"] for b in rows[-21:]]
    returns = [b/a-1 for a,b in zip(close,close[1:])]
    short = returns[-5:]
    r5, r20 = close[-1]/close[-6]-1, close[-1]/close[0]-1
    flow = _flow(short,volume[-5:])
    score = estimate["score_bp"]
    metrics = dict(mom5=round(100*r5,3), mom20=round(100*r20,3),
                   vol=estimate["volatility"], drawdown=round(100*(1-close[-1]/max(close[-20:])),3),
                   volume_ratio=round(volume[-1]/max(1,fmean(volume[:-1])),3),
                   gap=round(100*(close[-1]/fmean(close[-10:])-1),3))
    signals = [
        dict(role="量化",vote=_side(score,10),reason=f"岭回归 {score:+.2f} bp，方向阈值为 ±10 bp"),
        dict(role="趋势",vote=_side(r5) if _side(r5)==_side(r20) else 0,
             reason=f"5 日 {r5:+.2%}，20 日 {r20:+.2%}，同向才表态"),
        dict(role="量价",vote=_side(flow,.15),
             reason=f"近 5 日涨跌日量差占比 {flow:+.1%}，方向阈值为 ±15%"),
    ]
    yes = [s["role"] for s in signals if s["vote"]==1]
    no = [s["role"] for s in signals if s["vote"]==-1]
    bull = "、".join(yes)+"支持纳入。" if yes else "未找到达到阈值的支持证据。"
    bear = "、".join(no)+"持反对意见。" if no else "没有明确反对票，仍需排查单日冲击。"
    bear += f"收盘距近 20 日高点 {metrics['drawdown']:.2f}%，往返示例费率合计 10 bp。"
    # 反方提出两种可复算的质疑。只撤回不稳的支持票，不把弃权改成支持。
    challenged = []
    answers = []
    if "趋势" in yes:
        best = max(short)
        rest = (1+r5)/(1+best)-1
        rest20 = (1+r20)/(1+best)-1
        answers.append(f"去掉近 5 日最强一日，5 日剩余涨幅 {rest:+.2%}，20 日剩余涨幅 {rest20:+.2%}")
        if min(rest,rest20) <= 0:
            challenged.append("趋势")
    if "量价" in yes:
        volumes = volume[-5:]
        i = max((i for i,r in enumerate(short) if r>0),key=volumes.__getitem__)
        weak = _flow(short[:i]+short[i+1:],volumes[:i]+volumes[i+1:])
        answers.append(f"剔除放量最大的上涨日，量差占比 {weak:+.1%}")
        if weak <= .15:
            challenged.append("量价")
    if "量化" in yes:
        driver = max(estimate["drivers"],key=lambda d:d["bp"])
        if driver["bp"] > 0:
            rest = score-driver["bp"]
            answers.append(f"扣除已披露的“{driver['name']}”贡献，分值 {rest:+.2f} bp")
            if rest <= 10:
                challenged.append("量化")
    count = len(yes)
    remaining = count-len(challenged)
    rebuttal = "。".join(answers)+"。" if answers else "没有依赖单项强证据的支持票，保留原判断。"
    change = "、".join(challenged)+"撤回支持" if challenged else "无撤票"
    verdict = f"支持 {count}/3，{change}，复核后 {remaining}/3。" + (
        "进入模拟候选。" if remaining>=2 else "未达两票，不进入候选。")
    return dict(metrics=metrics,signals=signals,bull=bull,bear=bear,rebuttal=rebuttal,
                verdict=verdict,votes=count,confirmed=remaining,withdrawn=challenged)


def _allocate(items, account, strategy, signal):
    held = {p["code"]:p["qty"] for p in account["positions"]}
    slots = 4
    for item in items:
        qty = held.get(item["code"],0) if item["score_bp"] is None else 0
        item["targets"][strategy] = qty
        slots -= int(qty>0)
    # 两组用相同排序规则；反证只改变准入票数。
    priority = sorted((x for x in items if x["score_bp"] is not None),
                      key=lambda x:(-x["votes"],-x["score_bp"],x["code"]))
    for item in priority:
        qty = int(account["total"]*.20/(100*item["close"]))*100
        if item[signal]<2:
            reason="未达两票，目标为零"
        elif item["metrics"]["vol"]>4:
            reason="20 日波动超过 4%，目标为零"
        elif slots<=0:
            reason="四个模拟名额已用完"
        elif qty==0:
            reason="20% 预算不足一手"
        else:
            slots -= 1
            item["targets"][strategy] = qty
            reason=f"按 20% 预算取整手，目标 {qty} 股"
        item["reasons"][strategy] = reason
        if strategy=="debate":
            item["risk"] = reason


def decide(hist, quotes, accounts, day):
    """共用原始基线。组合和仓位始终由代码决定，文字复核没有交易权限。"""
    rows = {code:[b for b in hist.get(code,[]) if b["date"]<=day] for code in POOL}
    observed = {c:q for c,q in quotes.items() if q.get("asof","")[:10]==day}
    baseline = plan(rows,observed,accounts["ridge"],day)
    items = []
    eq = accounts["equal"]
    held = {p["code"]:p["qty"] for p in eq["positions"]}
    for est in baseline["items"]:
        c = est["code"]
        item = dict(code=c,name=est["name"],score_bp=est["score_bp"],
                    targets={"ridge":est["target"]},reasons={"ridge":est["reason"]})
        if est["score_bp"] is None:
            reason = est["reason"]
            item.update(signals=[],metrics={},bull="数据不足",bear="数据不足",rebuttal="本次跳过质询",
                        verdict="保持原持仓",risk=reason,votes=0,confirmed=0,withdrawn=[])
            item["reasons"].update(vote=reason,debate=reason,equal=reason)
            item["targets"]["equal"] = held.get(c,0)
        else:
            item["close"] = est["close"]
            item.update(panel(rows[c],est))
            item["targets"]["equal"] = int(eq["total"]*.80/len(POOL)/(100*est["close"]))*100
            item["reasons"]["equal"] = "八只均分 80% 预算，不足一手留现金"
        items.append(item)
    _allocate(items,accounts["vote"],"vote","votes")
    _allocate(items,accounts["debate"],"debate","confirmed")
    return items
