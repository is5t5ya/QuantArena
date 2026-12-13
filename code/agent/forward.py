"""前瞻模拟的共同规则。只在开盘前登记目标，禁止回填历史成交。"""
from datetime import date, timedelta

from agent.replay import rebalance
from core.files import dump


def _summary(key, state, name):
    return dict(id=key,name=name,total=state["total"],return_pct=state["return_pct"],
                pending=sum(o["status"]=="pending" for o in state["orders"]),
                fills=len(state["fills"]),stale=state["stale"])


def _next_weekday(day):
    """未接入节假日日历，若下一工作日休市就让信号到期。"""
    d = date.fromisoformat(day)+timedelta(days=1)
    while d.weekday()>=5:
        d += timedelta(days=1)
    return d


def may_freeze(day, now):
    # 刚安装时不追记任何已错过的交易。盘中启动只观察，不补发旧意向。
    target_day = _next_weekday(day)
    if now.date().isoformat()<day or now.date()>target_day:
        return False
    if now.date()==target_day and now.hour*100+now.minute>=930:
        return False
    if now.date().isoformat()==day and now.hour<16:
        return False
    return True


def freeze(path, day, now, accounts, items, labels):
    target_day = _next_weekday(day)
    frozen = []
    for k,a in accounts.items():
        held = {p["code"]:p["qty"] for p in a["positions"]}
        row = _summary(k,a,labels[k])
        row["pending"] = sum(x["targets"][k]!=held.get(x["code"],0) for x in items)
        frozen.append(row)
    dump(path,dict(date=day,execute_on=target_day.isoformat(),created_at=now.isoformat(" "),
                   items=items,forward=frozen))


def mark_books(day, decision, books, quotes, now):
    today = now.date().isoformat()
    hm = now.hour*100+now.minute
    scheduled = decision["execute_on"]
    trading = today==scheduled and (930<=hm<1130 or 1300<=hm<1457)
    expired = today>scheduled or (today==scheduled and hm>=1457)
    planned = {s["id"]:s for s in decision["forward"]}
    current = []
    for key,book in books.items():
        batch = f"arena-{key}-{day}"
        state = book.snapshot(quotes,now)
        for order in state["orders"]:
            if order["status"]=="pending" and (expired or not order["request_id"].startswith(batch+"-")):
                book.cancel(order["id"],now)
        if trading:
            # 先成交可执行的卖单，再以释放的资金买入。缺价和资金不足的委托留给后续快照。
            book.process(quotes,now)
            targets = {x["code"]:x["targets"][key] for x in decision["items"]
                       if x["code"] in quotes and quotes[x["code"]]["asof"][:10]==today}
            rebalance(book,targets,quotes,now,batch)
        state = book.snapshot(quotes,now)
        summary = _summary(key,state,planned[key]["name"])
        if today<scheduled or (today==scheduled and hm<930):
            summary["pending"] = planned[key]["pending"]
        elif not expired:
            held = {p["code"]:p["qty"] for p in state["positions"]}
            summary["pending"] = sum(x["targets"][key]!=held.get(x["code"],0) for x in decision["items"])
        current.append(summary)
    return current
