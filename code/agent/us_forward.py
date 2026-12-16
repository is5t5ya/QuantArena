"""预先冻结、开盘核算和日终估值。上层在副本上执行，再一次性替换美元账本。"""
from datetime import datetime, timedelta, timezone

from agent import us_research as research
from core import us_book as cash
from markets import us, us_calendar as cal
from markets.us_symbols import SYMBOLS


def empty():
    return dict(version=research.VERSION, books={m:cash.new() for m in research.LIVE},
                prices={}, marked="", stamp="", origin="", started="", plan=None,
                status="waiting", fills={m:[] for m in research.LIVE}, curve=[], skipped=[])


def local(at):
    if at.tzinfo is None:
        raise ValueError("需要带时区的时刻")
    return us._eastern(at).replace(tzinfo=None)


def beijing_open(day):
    ny = cal.opening(day)
    offset = us._eastern(ny.replace(tzinfo=timezone.utc)).utcoffset()
    return (ny - offset + timedelta(hours=8)).isoformat(" ", timespec="minutes")


def freeze(state, panel, evidence, stamp):
    wall = local(stamp)
    clock = cal.clock(wall)
    if (clock["last"] != state["marked"] or state["marked"] != panel["SPY"][-1]["date"]
            or wall >= cal.opening(clock["next"]) or state["status"] == "pending"
            or (state["plan"] and state["plan"]["day"] >= state["marked"])):
        raise ValueError("无法追补、重复或提前冻结美股计划")
    plan = research.plan(panel, state["books"], evidence, stamp.isoformat())
    plan["open_bjt"] = beijing_open(plan["execute_on"])
    state.update(plan=plan, status="pending")
    return plan


def expire(state, wall):
    if state["status"] == "pending":
        day = state["plan"]["execute_on"]
        if wall >= cal.opening(day) + timedelta(minutes=30):
            state["skipped"].append(day)
            state["status"] = "expired"
            return True
    return False


def quotes(state, bars, stamp):
    wall = local(stamp)
    day = wall.date().isoformat()
    if (cal.clock(wall)["phase"] != "交易中" or day <= state["marked"]
            or bars.keys() != SYMBOLS.keys()):
        raise ValueError("当前没有一组完整的美股盘中行情")
    for k, b in bars.items():
        observed = datetime.fromisoformat(b["asof"])
        if (b["date"] != day or not cal.opening(day) <= observed <= wall
                or wall-observed > timedelta(minutes=30) or b["volume"] <= 0
                or not (0 < b["open"] and 0 < b["close"])):
            raise ValueError("等待同日有效快照")
        if state["prices"] and abs(b["open"]/state["prices"][k]-1) > .45:
            raise ValueError(k + " 疑似公司行动，暂停盘中估值")
    expire(state, wall)
    plan, execution = state["plan"], None
    if state["status"] == "pending" and plan["execute_on"] == day:
        if (local(datetime.fromisoformat(plan["frozen_at"])) >= cal.opening(day)
                or cal.shift(plan["day"]) != day):
            raise ValueError("决策时间不符合下一交易日开盘要求")
        execution = dict(day=day, signal_day=plan["day"], at=stamp.isoformat(), fills={},
                         observed={k:{"open":b["open"], "asof":b["asof"], "source":b["source"]}
                                   for k,b in bars.items()})
        for m, book in state["books"].items():
            items = cash.execute(book, day, plan["orders"][m], bars)
            state["fills"][m] = (state["fills"][m]+items)[-100:]
            execution["fills"][m] = items
        state.update(status="executed", started=state["started"] or day)
    for book in state["books"].values():
        cash.settle(book, day)
    state.update(prices={k:b["close"] for k,b in bars.items()}, stamp=min(b["asof"] for b in bars.values()),
                 origin="腾讯自选股 · 盘中快照")
    return execution


def close(state, series):
    day = series["SPY"][-1]["date"]
    if day <= state["marked"]:
        raise ValueError("不能覆盖已记录的美股收盘")
    prices = {k:series[k][-1]["close"] for k in SYMBOLS}
    point = {"day":day}
    for m, book in state["books"].items():
        point[m] = cash.mark(book, day, prices)
    if state["started"]:
        state["curve"].append(point)
    state.update(marked=day, prices=prices, stamp=cal.closing(day).isoformat(" "), origin="新浪财经 · 日线收盘")


def display(state):
    return dict(accounts={k:cash.snapshot(v,state["prices"],state["stamp"][:10]) for k,v in state["books"].items()},
                last_checked=state["books"]["rivals"]["executed"],
                **{k:state[k] for k in ("prices","stamp","marked","origin","started","status","plan","fills","curve","skipped")})
