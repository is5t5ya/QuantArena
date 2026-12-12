"""只供图表展示的盘中快照。按行情源的北京时间切分，保留原始行情。"""
from datetime import datetime

ENDS = ("10:30", "11:30", "14:00", "15:00")


def hour_end(stamp):
    t = stamp[11:19]
    if "09:30:00" <= t <= "11:30:00":
        return ENDS[0] if t <= "10:30:00" else ENDS[1]
    if "13:00:00" <= t <= "15:00:00":
        return ENDS[2] if t <= "14:00:00" else ENDS[3]
    return None


def fresh(quote, now):
    if not quote or not hour_end(quote["asof"]):
        return False
    stamp = datetime.fromisoformat(quote["asof"])
    return (now.weekday() < 5 and hour_end(now.isoformat(" ")) is not None
            and 0 <= (now - stamp).total_seconds() <= 60 and quote["price"] > 0
            and quote["volume"] > 0)


def hourly_tail(bars, quote, previous=None):
    """同一时段整根替换。用分钟之间观测到的价格扩展高低点，累计量始终重新计算。"""
    day, end = quote["asof"][:10], hour_end(quote["asof"])
    key = (day, end)
    if not end or (bars and (bars[-1]["date"], bars[-1]["time"]) > key):
        return bars
    source = bars[-1] if bars and (bars[-1]["date"], bars[-1]["time"]) == key else None
    history = bars[:-1] if source else bars
    if previous and (previous["date"], previous["time"]) != key:
        previous = None
    prior = [b for b in history if b["date"] == day]
    volume = None
    if tuple(b["time"] for b in prior) == ENDS[:ENDS.index(end)]:
        delta = quote["volume"] - sum(b["volume"] for b in prior)
        if delta >= 0:
            volume = delta
    if source and volume is not None and source["volume"] > volume:
        # 小时源可能比快照更新，不用较早的报价倒写它。
        return history + [dict(source, provisional=True)]
    price = quote["price"]
    first = end == ENDS[0] and 0 < quote["low"] <= min(quote["open"], price) <= max(quote["open"], price) <= quote["high"]
    if first:
        op, high, low = quote["open"], quote["high"], quote["low"]
    else:
        op = (source or previous or {}).get("open", price)
        high = low = price
    for item in (source, previous):
        if item:
            high, low = max(high, item["high"]), min(low, item["low"])
    bar = dict(date=day, time=end, open=op, high=high, low=low, close=price, volume=volume,
               source=(source or quote)["source"], provisional=True,
               sampled=not source and not first, asof=quote["asof"])
    return history + [bar]


def minute_tail(line, quote):
    """当前分钟有新报价时更新价格，来源尚未发布的分钟量保留为空。"""
    day, hm = quote["asof"][:10], quote["asof"][11:16]
    if line and line["date"] > day:
        return line
    if not line or line["date"] != day:
        line = dict(date=day, source=quote["source"], prev=quote["prev"], points=[])
    points = line["points"]
    if points and points[-1]["time"] > hm:
        return line
    same = points and points[-1]["time"] == hm
    last = points[-1] if same else {}
    point = dict(time=hm, price=quote["price"], volume=last.get("volume"),
                 avg=last.get("avg"), provisional=True)
    return dict(line, points=(points[:-1] if same else points) + [point])
