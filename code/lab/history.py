"""美股 V2 日线快照。每个分片独立校验，全部齐备后才发布。"""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from time import sleep
from urllib.request import ProxyHandler, Request, build_opener
from zoneinfo import ZoneInfo

from core.files import dump, load
from markets import us_calendar as cal
from .universe import ALL

FIRST = "2016-01-04"
FEED = "Yahoo Finance chart · 1d"
AGENT = "QuantRivals/2.0 (+https://github.com/is5t5ya/QuantRivals/issues)"
# 仅供历史日线完整性核对。实时委托仍由原交易日历把关。
HOLIDAYS = {
    2016: "0101 0118 0215 0325 0530 0704 0905 1124 1226",
    2017: "0102 0116 0220 0414 0529 0704 0904 1123 1225",
    2018: "0101 0115 0219 0330 0528 0704 0903 1122 1205 1225",
    2019: "0101 0121 0218 0419 0527 0704 0902 1128 1225",
    2020: "0101 0120 0217 0410 0525 0703 0907 1126 1225",
    2021: "0101 0118 0215 0402 0531 0705 0906 1125 1224",
    2022: "0117 0221 0415 0530 0620 0704 0905 1124 1226",
    2023: "0102 0116 0220 0407 0529 0619 0704 0904 1123 1225",
    2024: "0101 0115 0219 0329 0527 0619 0704 0902 1128 1225",
}


def utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def latest(at):
    if not at.tzinfo:
        raise ValueError("抓取时间需要时区")
    return cal.clock(at.astimezone(ZoneInfo("America/New_York")).replace(tzinfo=None))["last"]


def sessions(end):
    last = date.fromisoformat(end)
    day, days = date.fromisoformat(FIRST), []
    while day <= last:
        if day.year in HOLIDAYS:
            opened = day.weekday() < 5 and day.strftime("%m%d") not in HOLIDAYS[day.year].split()
        else:
            opened = cal.trading(day.isoformat())
        if opened:
            days.append(day.isoformat())
        day += timedelta(days=1)
    if not days or days[-1] != end:
        raise ValueError("美股快照截止日必须是交易日")
    return days


def digest(obj):
    return sha256(json.dumps(obj, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def url(code, end):
    until = datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1)
    return (f"https://query1.finance.yahoo.com/v8/finance/chart/{code}?period1=1451606400"
            f"&period2={int(until.timestamp())}&interval=1d&events=div,splits,capitalGains"
            "&includeAdjustedClose=true")


def _day(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).date().isoformat()


def parse(code, raw, days):
    """OHLC 已按拆股调整。逆向恢复当时的报价单位，方便回放整股交易。"""
    chart = raw["chart"]
    data, = chart["result"]
    meta = data["meta"]
    if (chart.get("error") or meta["symbol"] != code or meta["currency"] != "USD"
            or meta["dataGranularity"] != "1d" or meta["exchangeTimezoneName"] != "America/New_York"):
        raise ValueError(f"{code} 行情主体、币种、时区或周期不符")
    dates = [_day(ts) for ts in data["timestamp"]]
    if dates != days:
        raise ValueError(f"{code} 交易日缺漏、重复、乱序或未对齐")
    quotes, = data["indicators"]["quote"]
    fields = ("open", "high", "low", "close", "volume")
    if any(len(quotes[f]) != len(days) for f in fields):
        raise ValueError(f"{code} 行情列长度不一致")
    events = data.get("events", {})
    actions = {}
    for s in events.get("splits", {}).values():
        day = _day(s["date"])
        if not (s["numerator"] > 0 and s["denominator"] > 0):
            raise ValueError(f"{code} 拆股比例无效")
        factor = s["numerator"] / s["denominator"]
        if day not in days or day in actions or not 0 < factor < math.inf:
            raise ValueError(f"{code} 拆股记录无效")
        actions[day] = factor
    ex_dates = {_day(d["date"]) for key in ("dividends", "capitalGains")
                for d in events.get(key, {}).values()}
    rows, later = [], 1.
    for i in reversed(range(len(days))):
        day = days[i]
        o, h, l, c, v = (quotes[f][i] for f in fields)
        if (not all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in (o, h, l, c, v))
                or not l <= min(o, c) <= max(o, c) <= h):
            raise ValueError(f"{code} {day} 价格或成交量无效")
        if rows and abs(rows[-1]["open"] * rows[-1]["split"] / (c * later) - 1) > .45:
            raise ValueError(f"{code} {day} 异常跳空，需核实公司行动")
        rows.append(dict(date=day, open=round(o*later, 4), close=round(c*later, 4),
                         high=round(h*later, 4), low=round(l*later, 4),
                         volume=round(v/later), split=actions.get(day, 1.), ex=day in ex_dates))
        later *= rows[-1]["split"]
    return rows[::-1]


def client(home):
    port = load(home / "data/us/settings.local", {}).get("proxy_port")
    if port is None:
        return build_opener()
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("本机代理端口无效")
    return build_opener(ProxyHandler({"https": f"http://127.0.0.1:{port}"}))


def fetch(opener, link):
    request = Request(link, headers={"User-Agent": AGENT, "Accept": "application/json"})
    with opener.open(request, timeout=30) as resp:
        raw = resp.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("日线数据超过上限")
    return json.loads(raw)


def collect(home, end, *, reader=None):
    if end > latest(utc()):
        raise ValueError("只允许使用已经收盘并经过核对期的行情")
    days, opener = sessions(end), client(home)
    folder = home / "data/us-v2/prices" / end
    catalog = {}
    for code in ALL:
        path = folder / (code + ".json")
        obj = load(path, None)
        if obj is None:
            if reader is None:
                sleep(.6)
                raw, seen = fetch(opener, url(code, end)), utc()
            else:
                raw, seen = reader(code)
            if end > latest(seen):
                raise ValueError(f"{code} 抓取时间早于本次收盘")
            rows = parse(code, raw, days)
            obj = dict(source=FEED, url=url(code, end), observed=seen.isoformat(),
                       raw_sha256=digest(raw), rows=rows)
            dump(path, obj)
        if [r["date"] for r in obj["rows"]] != days or obj["url"] != url(code, end):
            raise ValueError(f"{code} 日线缓存不匹配")
        catalog[code] = dict(sha256=digest(obj), observed=obj["observed"],
                             splits=sum(r["split"] != 1 for r in obj["rows"]),
                             distributions=sum(r["ex"] for r in obj["rows"]))
    summary = dict(start=days[0], end=end, sessions=len(days), assets=catalog, source=FEED)
    index = folder / "manifest.json"
    if index.exists() and load(index, None) != summary:
        raise ValueError("已冻结快照发生变化，禁止覆盖")
    dump(index, summary)
    return summary


def read_panel(home, end):
    folder = home / "data/us-v2/prices" / end
    manifest = load(folder / "manifest.json", None)
    dates = sessions(end)
    if (not manifest or manifest["end"] != end or manifest["sessions"] != len(dates)
            or set(manifest["assets"]) != set(ALL)):
        raise ValueError("请先采集完整的美股 V2 快照")
    panel = {}
    for code in ALL:
        obj = load(folder / (code + ".json"), None)
        if (not obj or digest(obj) != manifest["assets"][code]["sha256"]
                or [r["date"] for r in obj["rows"]] != dates):
            raise ValueError(f"{code} 快照摘要或日期不符")
        panel[code] = obj["rows"]
    return dates, panel, manifest
