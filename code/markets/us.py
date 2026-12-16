"""美股常规时段行情。看盘缓存与日频研究输入分开。"""

from datetime import datetime, timedelta, timezone
from http.client import HTTPException
import json
import math
import re
from threading import Lock
from time import monotonic
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .cn import MarketDataError, _read
from .us_calendar import EARLY as _EARLY
from .us_symbols import SYMBOLS
from . import us_calendar as cal


_NASDAQ = {"AAPL", "MSFT", "NVDA", "TSLA"}
_PERIODS = {"day": 101, "hour": 60}
_BJT = timezone(timedelta(hours=8))
_EAST = "东方财富"
_SINA = "新浪财经"
_CACHE_SECONDS = 60
_CACHE = {}
_LOCKS = {(c, p): Lock() for c in SYMBOLS for p in _PERIODS}
_ENDPOINT = "https://63.push2his.eastmoney.com/api/qt/stock/kline/get"
_SINA_BASE = "https://stock.finance.sina.com.cn/usstock/api/json_v2.php/US_MinKService."
_ERRORS = (OSError, HTTPException, ValueError, KeyError, AttributeError, TypeError, OverflowError)
_HOURLY = ("10:30", "11:30", "12:30", "13:00", "13:30", "14:30", "15:30", "16:00")

try:
    _NY = ZoneInfo("America/New_York")
except ZoneInfoNotFoundError:
    _NY = None


def _eastern(stamp):
    """输入带时区的时间。无 IANA 时区库的 Windows 按 2007 年以来的美国夏令时计算。"""
    if _NY is not None:
        return stamp.astimezone(_NY)
    utc = stamp.astimezone(timezone.utc)
    if utc.year < 2007:
        raise ValueError("缺少早期美国时区数据")

    def sunday(month, day, hour):
        start = datetime(utc.year, month, day, hour, tzinfo=timezone.utc)
        return start + timedelta(days=(6 - start.weekday()) % 7)

    daylight = sunday(3, 8, 7) <= utc < sunday(11, 1, 6)
    return utc.astimezone(timezone(timedelta(hours=-4 if daylight else -5)))


def _bars(lines, hourly, now, source, limit=240):
    """两源日线已用交易日。东财时线标北京时间，新浪时线标美东时间。"""
    bars = []
    previous_end = None
    for line in lines[-limit:]:
        if source == _EAST:
            stamp, op, close, high, low, volume = line.split(",")
        else:
            stamp, op, close, high, low, volume = (line[k] for k in ("d", "o", "c", "h", "l", "v"))
        if hourly:
            dt = datetime.fromisoformat(stamp)
            pattern = "%Y-%m-%d %H:%M" if source == _EAST else "%Y-%m-%d %H:%M:00"
            if stamp != dt.strftime(pattern):
                raise ValueError("美股时线标签格式错误")
            end = _eastern(dt.replace(tzinfo=_BJT)) if source == _EAST else dt
            day, hm = end.date().isoformat(), end.strftime("%H:%M")
            # 新浪仍按整小时标注已知提前收市日的最后半小时。
            if source == _SINA and day in _EARLY and hm == "13:30":
                hm = "13:00"
            if hm not in _HOURLY or (hm == "13:00" and day not in _EARLY):
                raise ValueError("美股时线标签超出常规时段")
        else:
            day = stamp
            if day != datetime.fromisoformat(day).date().isoformat():
                raise ValueError("美股日线标签格式错误")
            hm = "13:00" if day in _EARLY else "16:00"
        end = datetime.fromisoformat(day + " " + hm)
        duration = 30 if hm in ("13:00", "16:00") else 60
        start = end - timedelta(minutes=duration) if hourly else end.replace(hour=9, minute=30)
        # 图表允许读取日历覆盖范围以前的历史行。已覆盖的休市日按纽约日期判定。
        if end.weekday() >= 5 or day in cal.CLOSED.get(end.year, ()):
            raise ValueError("美股休市日出现常规时段行情")
        if start > now or (day in _EARLY and hm > "13:00"):
            raise ValueError("美股交易时段不符")
        if previous_end and end <= previous_end:
            raise ValueError("美股 K 线重复或乱序")
        previous_end = end
        op, close, high, low = map(float, (op, close, high, low))
        volume = int(volume)
        if not all(map(math.isfinite, (op, close, high, low))) or volume < 0:
            raise ValueError("无效的价格或成交量")
        if not 0 < low <= min(op, close) <= max(op, close) <= high:
            raise ValueError("美股 K 线价格区间异常")
        bar = dict(date=day, open=op, close=close, high=high, low=low,
                   volume=volume, source=source)
        if hourly:
            bar["time"] = hm
        if end > now:
            bar["provisional"] = True
        bars.append(bar)
    return bars


def _east(code, period):
    url = (f"{_ENDPOINT}?fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56"
           f"&klt={_PERIODS[period]}&fqt=0&end=20500101&lmt=240&secid=105.{code}")
    data = json.loads(_read(url))["data"]
    if not data or data["code"] != code or data["market"] != 105:
        raise ValueError("美股行情缺失或证券标识不匹配")
    return data["klines"]


def _sina(code, period):
    path = "getDailyK?" if period == "day" else "getMinK?type=60&"
    return json.loads(_read(_SINA_BASE + path + "symbol=" + code.lower()))


def history(code, now):
    """固定来源，避免历史拼接口径变化。盘中当日柱只允许用于读取开盘和标记市值。"""
    if code not in SYMBOLS:
        raise ValueError("标的不在美股研究池")
    return _bars(_sina(code, "day"), False, now, _SINA, limit=481)


def batch():
    """腾讯常规时段美元批量快照。源时间是纽约当地时间，开盘价按日固定。"""
    raw = _read("https://qt.gtimg.cn/q=" + ",".join("us" + k for k in SYMBOLS))
    return parse_quotes(raw, _eastern(datetime.now(timezone.utc)).replace(tzinfo=None))


def parse_quotes(raw, now):
    day = now.date().isoformat()
    quotes = {}
    if not cal.trading(day):
        raise ValueError("美股休市")
    for code, body in re.findall(r'v_us([A-Z]+)="([^"]+)"', raw.decode("gb18030")):
        f = body.split("~")
        if (code not in SYMBOLS or code in quotes or len(f) < 36 or f[2].split(".")[0] != code
                or f[35] != "USD"):
            raise ValueError("美股快照标的或币种错误")
        at = datetime.fromisoformat(f[30])
        if (not cal.opening(day) <= at <= min(now, cal.closing(day))
                or now-at > timedelta(minutes=30)):
            raise ValueError(f"{code} 尚无当日有效的常规时段报价")
        close, op, volume, high, low = map(float, (f[3],f[5],f[6],f[33],f[34]))
        if not 0 < op < math.inf:
            raise ValueError(f"{code} 开盘价尚不可用，等待完整快照")
        if not (0 < volume < math.inf and 0 < low <= min(op, close) <= max(op, close) <= high < math.inf):
            raise ValueError(f"{code} 价格区间或成交量无效，等待完整快照")
        quotes[code] = dict(date=day, asof=f[30], open=op, close=close, high=high, low=low,
                            volume=int(volume), source="腾讯自选股")
    if quotes.keys() != SYMBOLS.keys():
        missing = "、".join(k for k in SYMBOLS if k not in quotes)
        raise ValueError(f"缺少 {missing} 报价，保留最近估值")
    return quotes


def _snapshot(code, period, source, lines):
    fetched = datetime.now(timezone.utc).replace(microsecond=0)
    now = _eastern(fetched).replace(tzinfo=None)
    hourly = period == "hour"
    bars = _bars(lines, hourly, now, source)
    if not bars:
        raise ValueError("缺少行情")
    last = bars[-1]
    label = last["date"] + (" " + last["time"] if hourly else "")
    warnings = ["美东时间，行情可能延迟，末根标签不代表最新成交时间。"]
    if source == _SINA and code in _NASDAQ:
        warnings.append("本次采用新浪备源，收盘价和成交量口径可能有别。")
    if last.get("provisional"):
        warnings.append("末根仍在形成，收线后可能修正。")
    if (now.date() - datetime.fromisoformat(last["date"]).date()).days > 4:
        warnings.append("最近一根已超过四个自然日，请核对行情来源。")
    quote = dict(**last, code=code, name=SYMBOLS[code], price=last["close"],
                 prev=bars[-2]["close"] if len(bars) > 1 else None, asof=label)
    return dict(code=code, name=SYMBOLS[code], currency="USD", timezone="America/New_York",
                asof=label, fetched_at=fetched.isoformat(), source=source, quote=quote,
                daily=[] if hourly else bars, hourly=bars if hourly else [], warnings=warnings)


def _cached(code, period):
    """每个代码和周期一分钟内只请求一次。失败时保留原始采集时间，明确提示旧缓存。"""
    if not isinstance(code, str) or code not in SYMBOLS:
        raise ValueError("请选择列表中的美股代码")
    if not isinstance(period, str) or period not in _PERIODS:
        raise ValueError("美股图表支持日线和 60 分钟线")
    key = code, period
    with _LOCKS[key]:
        at, snapshot, stale = _CACHE.get(key, (float("-inf"), None, False))
        if monotonic() - at >= _CACHE_SECONDS:
            stale = True
            for source, fetch in ((_EAST, _east), (_SINA, _sina)):
                if source == _EAST and code not in _NASDAQ:
                    continue
                try:
                    fresh = _snapshot(code, period, source, fetch(code, period))
                except _ERRORS:
                    continue
                if snapshot is None or fresh["asof"] >= snapshot["asof"]:
                    snapshot, stale = fresh, False
                    break
            _CACHE[key] = monotonic(), snapshot, stale
        if snapshot is None:
            raise MarketDataError("美股行情暂不可用，请稍后重试。")
        warnings = list(snapshot["warnings"])
        if stale:
            warnings.insert(0, "获取失败，显示上次成功获取的美股行情。")
        return dict(snapshot, warnings=warnings, stale=stale)


def _partial_day(code, day, wall):
    """所有时段都来自同一份小时线。最后一段必须是当前未收线的时段。"""
    try:
        data = _cached(code, "hour")
    except MarketDataError:
        return None
    if data["stale"]:
        return None
    rows = [b for b in data["hourly"] if b["date"] == day]
    start, end = cal.opening(day), cal.closing(day)
    count = (wall-start) // timedelta(hours=1) + 1
    slots = [min(start+timedelta(hours=i), end).strftime("%H:%M") for i in range(1, count+1)]
    if ([b["time"] for b in rows] != slots or not rows[-1].get("provisional")
            or any(b["volume"] <= 0 for b in rows)):
        return None
    source = data["source"] + " · 小时线汇总"
    return dict(date=day, open=rows[0]["open"], high=max(b["high"] for b in rows),
                low=min(b["low"] for b in rows), close=rows[-1]["close"],
                volume=sum(b["volume"] for b in rows), provisional=True, source=source), data["fetched_at"]


def chart(code, period="day"):
    """仅给图表补上尚未发布的当日日线，不写入源缓存、研究输入或账户。"""
    data = _cached(code, period)
    if period != "day":
        return data
    wall = _eastern(datetime.now(timezone.utc)).replace(tzinfo=None)
    day = wall.date().isoformat()
    if (wall.year not in cal.CLOSED or not cal.trading(day)
            or not cal.opening(day) <= wall < cal.closing(day)
            or (data["asof"] == day and not data["stale"])):
        return data
    previous = [b for b in data["daily"] if b["date"] < day]
    if (not previous or int(previous[-1]["date"][:4]) not in cal.CLOSED
            or previous[-1]["date"] != cal.shift(day, -1)):
        return dict(data, warnings=[*data["warnings"], "日线与前一交易日未对齐，暂停盘中汇总。"])
    partial = _partial_day(code, day, wall)
    if partial is None:
        note = "当日日线未到，小时线尚未齐全，保留前一交易日收盘价。"
        return data if data["asof"] == day else dict(data, warnings=[*data["warnings"], note])
    bar, fetched = partial
    quote = dict(**bar, code=code, name=SYMBOLS[code], price=bar["close"],
                 prev=previous[-1]["close"], asof=day)
    return dict(data, daily=previous[-239:]+[bar], quote=quote, asof=day, fetched_at=fetched,
                source=bar["source"], stale=False,
                warnings=["日 K 由当日各小时汇总，行情可能延迟。暂估仅供看盘，不参与决策或成交。"])
