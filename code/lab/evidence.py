"""季报、分析师预期和业绩日历。只有日期的记录一律延到下一交易日收盘。"""
from collections import defaultdict
from datetime import date
from functools import lru_cache
import math

import numpy as np

from core.files import dump, load
from .history import digest, utc
from .universe import STOCKS

COLUMNS = ("income_change", "has_income", "estimate_change", "has_estimate",
           "recent_earnings", "has_calendar", "recent_filing")
MAX_AGE = {"income": 185, "estimate": 21, "calendar": 135}


@lru_cache(maxsize=8192)
def _date(day):
    parsed = date.fromisoformat(day)
    if parsed.isoformat() != day:
        raise ValueError("事件日期格式错误")
    return parsed


def validate(items, end):
    """每行是一个历史版本。不得把修订过的季度值重新标为原申报日期。"""
    _date(end)
    seen = set()
    for row in items:
        kind = row["kind"]
        if kind not in MAX_AGE or row["code"] not in STOCKS or not row["source"]:
            raise ValueError("未知事件、标的或来源")
        day = _date(row["day"])
        if row["day"] > end:
            raise ValueError("发现晚于归档日的事件")
        if kind != "calendar":
            lag = (day-_date(row["period"])).days
            if not math.isfinite(row["value"]) or (kind == "income" and not 0 <= lag <= 120):
                raise ValueError("历史财务值或申报时点无效")
            if kind == "estimate" and not -130 <= lag <= 95:
                raise ValueError("当季预期日期异常")
        key = row["code"], kind, row["day"], row.get("period")
        if key in seen:
            raise ValueError("同标的同日重复事件，需先核对来源")
        seen.add(key)


def freeze(home, end, items, sources):
    validate(items, end)
    items = sorted(items, key=lambda r: (r["day"], r["code"], r["kind"], r.get("period", "")))
    path = home / "data/us-v2/events" / (end + ".json")
    obj = dict(end=end, sources=sources, rows=items)
    prev = load(path, None)
    fingerprint = digest(obj)
    if prev is not None:
        if (prev.get("sha256") != digest(prev["data"]) or prev["data"]["end"] != end
                or prev["data"]["rows"] != items):
            raise ValueError("不能覆盖已冻结的事件归档")
        # 相同事件经重叠查询再次导入时保留第一次采集的时间与来源。
        return prev
    snapshot = dict(observed=utc().isoformat(), sha256=fingerprint, data=obj)
    dump(path, snapshot)
    return snapshot


def read_events(home, end):
    folder = home / "data/us-v2/events"
    names = sorted(f for f in folder.glob("????-??-??.json") if f.stem <= end)
    if not names:
        raise ValueError("没有可用的事件归档，请先导入")
    obj = load(names[-1], None)
    if obj["sha256"] != digest(obj["data"]) or obj["data"]["end"] != names[-1].stem:
        raise ValueError("事件归档摘要或日期不符")
    validate(obj["data"]["rows"], obj["data"]["end"])
    return obj


def _relative(new, old):
    return (new-old)/max(abs(new), abs(old), .01)


def align(days, items, splits):
    """每个交易日只先合并严格更早的事件，最后再计算当日特征。"""
    validate(items, days[-1])
    by_symbol = defaultdict(list)
    for row in sorted(items, key=lambda r: (r["day"], r.get("period", ""))):
        by_symbol[row["code"]].append(row)
    dates = list(map(_date, days))
    days_array = np.asarray(days)
    values = np.zeros((len(days), len(STOCKS), len(COLUMNS)))
    latest = {}
    for j, code in enumerate(STOCKS):
        queue, cursor = by_symbol[code], 0
        reports, estimates, last = {}, defaultdict(list), {}
        for t, day in enumerate(days):
            while cursor < len(queue) and queue[cursor]["day"] < day:
                row = queue[cursor]
                cursor += 1
                kind = row["kind"]
                if kind == "income":
                    reports[row["period"]] = row
                    # 迟到的旧期更正只能更新同期比较，不能覆盖最新季度。
                    last[kind] = reports[max(reports)]
                else:
                    if kind == "estimate":
                        estimates[row["period"]].append(row)
                    last[kind] = row
            valid = {k: r for k, r in last.items()
                     if (dates[t]-_date(r["day"])).days <= MAX_AGE[k]}
            out = values[t, j]
            income = valid.get("income")
            if income:
                period = _date(income["period"])
                prior = [p for p in reports if 350 <= (period-_date(p)).days <= 380
                         and reports[p].get("tag") == income.get("tag")]
                if prior:
                    out[0] = _relative(income["value"], reports[max(prior)]["value"])
                    out[1] = 1.
                out[6] = float((dates[t]-_date(income["day"])).days <= 7)
            estimate = valid.get("estimate")
            if estimate:
                asof = _date(estimate["day"])
                older = [r for r in estimates[estimate["period"]] if 20 <= (asof-_date(r["day"])).days <= 35]
                if older:
                    other = older[-1]
                    a = np.searchsorted(days_array, other["day"], side="right")
                    # 跨拆股的两份分析师数字可能以不同股份单位报告。
                    if not np.any(splits[a:t+1, j] != 1):
                        out[2] = _relative(estimate["value"], other["value"])
                        out[3] = 1.
            event = valid.get("calendar")
            if event:
                out[4] = float((dates[t]-_date(event["day"])).days <= 7)
                out[5] = 1.
        latest[code] = {k: dict(day=r["day"], period=r.get("period"), source=r["source"], tag=r.get("tag"),
                                current=k in valid) for k, r in last.items()}
    return values, latest
