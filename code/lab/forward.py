"""独立前瞻观察。只结算事先冻结的目标，错过的决策日保持原仓位。"""
from datetime import datetime
from zoneinfo import ZoneInfo

from core.files import dump, load
from markets import us_calendar as cal
from . import committee, history, ledger

VERSION = "us-v2.1"


def _state(home):
    folder = home / "runs/us/us-v2"
    path = folder / "forward.json"
    saved = load(path, None)
    if not saved:
        if saved is not None or (folder/"decisions").exists():
            raise ValueError("观察账本缺失或损坏，停止重建")
        return dict(version=VERSION, books={k: ledger.fresh() for k in committee.SHADOW},
                    plan=None, track=[])
    state = saved["state"]
    if (saved["sha256"] != history.digest(state) or state["version"] != VERSION
            or set(state["books"]) != set(committee.SHADOW)):
        raise ValueError("观察账本版本或摘要不匹配")
    return state


def view(state):
    return dict(days=len(state["track"]), plan=state["plan"],
                books={k: dict(**ledger.summary(b), cash=b["cash"]/100, held=b["held"],
                               pending=sum(r["amount"] for r in b["pending"])/100)
                       for k, b in state["books"].items()},
                last=state["track"][-1] if state["track"] else None)


def observe(home, market, note, fingerprint, at, seen):
    """美东收盘核对后至下个开盘前可冻结。下次取得收盘快照后按开盘复算。"""
    day = market.days[-1]
    next_day = cal.shift(day)
    if note["day"] != day or day != history.latest(at):
        raise ValueError("只能冻结最新已核对的交易日")
    if any(datetime.fromisoformat(ts) > at for ts in seen):
        raise ValueError("无法使用冻结之后才看到的资料")
    state = _state(home)
    old = state["plan"]
    folder = home / "runs/us/us-v2"
    if old:
        if old["day"] == day:
            if old["inputs"] != fingerprint or old["signal"] != history.digest(note):
                raise ValueError("当日已冻结，不能改写前瞻信号")
            return view(state)
        if old["day"] > day or old["execute_on"] != cal.shift(old["day"]):
            raise ValueError("观察时钟倒退或委托执行日失配")
    wall = at.astimezone(ZoneInfo("America/New_York")).replace(tzinfo=None)
    if wall >= cal.opening(next_day):
        raise ValueError("下一开盘已到，不能补做前瞻决策")
    books = state["books"]
    if old:
        start = market.days.index(old["execute_on"])
        for t in range(start, len(market.days)):
            d = market.days[t]
            opening = ledger.quote(market.opening[t])
            closing = ledger.quote(market.closing[t])
            splits = ledger.actions(market.splits[t])
            entry = dict(day=d, signal=old["day"] if t == start else None, fills={}, equity={})
            for method, b in books.items():
                target = old["targets"][method] if t == start else {}
                entry["fills"][method] = ledger.execute(b, d, target, opening, splits, cancel=t != start)
                ledger.mark(b, closing)
                entry["equity"][method] = b["value"]
            state["track"].append(entry)
    closing = ledger.quote(market.closing[-1])
    targets, reasons = {}, {}
    for k, b in books.items():
        target, why = committee.allocate(k, note, b["held"], b["value"], closing,
                                         ledger.COST_BP, started=bool(b["days"]))
        targets[k] = target
        if k == "debate":
            reasons = why
    plan = dict(day=day, execute_on=next_day, frozen_at=at.isoformat(), inputs=fingerprint,
                signal=history.digest(note), targets=targets, reasons=reasons)
    state["plan"] = plan
    archive = folder/"decisions"/(day+".json")
    if archive.exists():
        raise ValueError("发现未核对的同日记录，禁止重复提交")
    # 先保存完整状态，计划摘要和持仓同一次原子替换。决策副本供逐日追溯。
    dump(folder/"forward.json", dict(sha256=history.digest(state), state=state))
    dump(archive, dict(plan=plan, note=note))
    return view(state)
