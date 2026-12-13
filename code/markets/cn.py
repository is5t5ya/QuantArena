"""沪深主板公开行情。价格为元，成交量从手折算为股，时间为北京时间。

用于个人本地研究。行情可能延迟，来源时间不是成交保证。调用方负责缓存和限频。
"""

import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from urllib.request import ProxyHandler, build_opener
from .live import hour_end

_TENCENT = "腾讯自选股"
_EAST = "东方财富"
_SINA = "新浪财经"
_CN = timezone(timedelta(hours=8))
_T_BASE = "https://web.ifzq.gtimg.cn/appstock/app/"
_E_BASE = "https://push2his.eastmoney.com/api/qt/stock/"
_ERRORS = (OSError, HTTPException, ValueError, KeyError, IndexError, TypeError, OverflowError)


class MarketDataError(RuntimeError):
    """两个来源均未返回可用数据。"""


def _symbol(code: str) -> str:
    if not isinstance(code, str) or not re.fullmatch("(600|601|603|605|000|001|002|003)[0-9]{3}", code):
        raise ValueError("需要六位沪深主板股票代码")
    return ("sh" if code[0] == "6" else "sz") + code


def _secid(symbol):
    return ("1." if symbol.startswith("sh") else "0.") + symbol[2:]


def _read(url):
    # 只让本次国内行情请求直连，不修改全局代理。
    with build_opener(ProxyHandler({})).open(url, timeout=5) as response:
        return response.read()


def _request(primary, alternate, *args, backup_name=_EAST):
    failures = []
    for name, loader in ((_TENCENT, primary), (backup_name, alternate)):
        try:
            result = loader(*args)
            if result:
                return result
            failures.append(name + "无数据")
        except _ERRORS as exc:
            failures.append(name + " " + type(exc).__name__)
    raise MarketDataError("行情暂不可用（" + "，".join(failures) + "）")


def _value(raw):
    n = float(raw)
    if not math.isfinite(n) or n < 0:
        raise ValueError("行情数值异常")
    return n


def _shares(raw):
    return round(_value(raw) * 100)


def _quote(name, code, now, prev, op, high, low, lots, amount, timestamp, source):
    price, prev, op, high, low = map(_value, (now, prev, op, high, low))
    if not name or price == 0 or prev == 0 or (high and not low <= price <= high):
        raise ValueError("无有效成交价")
    return dict(code=code, name="".join(name.split()), price=price, prev=prev, open=op, high=high, low=low,
                volume=_shares(lots), amount=_value(amount),
                asof=timestamp.strftime("%Y-%m-%d %H:%M:%S"), source=source)


def _qq_quotes(symbols):
    body = _read("https://qt.gtimg.cn/q=" + ",".join(symbols)).decode("gb18030")
    out = {}
    for symbol, line in re.findall('v_([a-z]{2}[0-9]{6})="([^"]+)"', body):
        f = line.split("~")
        if symbol not in symbols or len(f) < 38 or f[2] != symbol[2:]:
            continue
        # strptime 允许个别字段少一位，截断的报价可能被误读成另一个合法时刻。
        if not re.fullmatch("[0-9]{14}", f[30]):
            continue
        try:
            detail = f[35].split("/")
            amount = detail[2] if len(detail) == 3 and detail[2] else _value(f[37]) * 10000
            stamp = datetime.strptime(f[30], "%Y%m%d%H%M%S")
            out[f[2]] = _quote(f[1], f[2], f[3], f[4], f[5], f[33], f[34], f[6], amount, stamp, _TENCENT)
        except ValueError:
            # 单只停牌或无有效价格不应让同批其他股票失去报价。
            continue
    return out


def _em_quotes(symbols):
    ids = ",".join(map(_secid, symbols))
    url = ("https://push2.eastmoney.com/api/qt/ulist.np/get?secids=" + ids +
           "&fields=f2,f5,f6,f12,f13,f14,f15,f16,f17,f18,f124&fltt=2")
    out = {}
    for r in json.loads(_read(url))["data"]["diff"]:
        code = r["f12"]
        if ("sh" if r["f13"] == 1 else "sz") + code not in symbols:
            continue
        try:
            stamp = datetime.fromtimestamp(int(r["f124"]), _CN)
            out[code] = _quote(r["f14"], code, r["f2"], r["f18"], r["f17"], r["f15"],
                               r["f16"], r["f5"], r["f6"], stamp, _EAST)
        except (ValueError, TypeError):
            continue
    return out


def quotes(codes: list[str]) -> dict[str, dict]:
    """按六位股票代码返回有效报价。没有报价的个股不返回零价。"""
    symbols = list(dict.fromkeys(map(_symbol, codes)))
    return _request(_qq_quotes, _em_quotes, symbols) if symbols else {}


def _bars(rows, limit, source):
    bars = []
    for row in rows[-limit:]:
        day = date.fromisoformat(row[0]).isoformat()
        op, close, high, low = map(_value, row[1:5])
        if not 0 < low <= min(op, close) <= max(op, close) <= high:
            raise ValueError("日线高低价不一致")
        if bars and day <= bars[-1]["date"]:
            raise ValueError("日线日期乱序")
        bars.append(dict(date=day, open=op, high=high, low=low, close=close,
                         volume=_shares(row[5]), source=source))
    return bars


def _qq_daily(symbol, limit):
    url = f"{_T_BASE}fqkline/get?param={symbol},day,,,{limit},"
    return _bars(json.loads(_read(url))["data"][symbol]["day"], limit, _TENCENT)


def _em_history(symbol, path):
    url = _E_BASE + path + "&secid=" + _secid(symbol)
    data = json.loads(_read(url))["data"]
    if f"{data['market']}.{data['code']}" != _secid(symbol):
        raise ValueError("证券标识不符")
    return data


def _em_daily(symbol, limit):
    path = ("kline/get?fields1=f1,f2&fields2=f51,f52,f53,f54,f55,f56"
            f"&klt=101&fqt=0&end=20500101&lmt={limit}")
    rows = _em_history(symbol, path)["klines"]
    return _bars([row.split(",") for row in rows], limit, _EAST)


def daily(code: str, limit: int = 240) -> list[dict]:
    """最近若干条不复权日线，按交易日升序。"""
    if type(limit) is not int or not 1 <= limit <= 640:
        raise ValueError("日线数量应为 1 至 640")
    return _request(_qq_daily, _em_daily, _symbol(code), limit)


def _hour_bars(rows, limit, source):
    bars = []
    for row in rows[-limit:]:
        if source == _TENCENT:
            if not re.fullmatch("[0-9]{12}", row[0]):
                raise ValueError("时线时间格式异常")
            stamp = datetime.strptime(row[0], "%Y%m%d%H%M")
            op, close, high, low = map(_value, row[1:5])
            volume = _shares(row[5])  # 腾讯 m60 返回每根的手数，可有小数。
        else:
            if not re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}(:[0-9]{2})?", row["day"]):
                raise ValueError("时线时间格式异常")
            stamp = datetime.fromisoformat(row["day"])
            op, close, high, low = (_value(row[k]) for k in ("open", "close", "high", "low"))
            volume = int(_value(row["volume"]))  # 新浪已是股。
        day, end = stamp.date().isoformat(), hour_end(stamp.isoformat(" "))
        if not end:
            raise ValueError("时线时间不在常规交易时段")
        if not 0 < low <= min(op, close) <= max(op, close) <= high:
            raise ValueError("时线高低价不一致")
        if bars and (day, end) <= (bars[-1]["date"], bars[-1]["time"]):
            raise ValueError("时线重复或乱序")
        bars.append(dict(date=day, time=end, open=op, high=high, low=low, close=close,
                         volume=volume, source=source))
    return bars


def _qq_hourly(symbol, limit):
    url = f"https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={symbol},m60,,{limit}"
    rows = json.loads(_read(url))["data"][symbol]["m60"]
    return _hour_bars(rows, limit, _TENCENT)


def _sina_hourly(symbol, limit):
    url = ("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
           f"?symbol={symbol}&scale=60&ma=no&datalen={limit}")
    return _hour_bars(json.loads(_read(url)), limit, _SINA)


def hourly(code: str, limit: int = 240) -> list[dict]:
    """不复权 60 分钟 K 线，time 是收线时刻。未到该时刻时，末根仍可能变化。"""
    if type(limit) is not int or not 1 <= limit <= 640:
        raise ValueError("时线数量应为 1 至 640")
    return _request(_qq_hourly, _sina_hourly, _symbol(code), limit, backup_name=_SINA)


def _regular(hm):
    # 跳过坏点会把它的累计量差额计入下一分钟，交由调用方切换整组数据。
    if not re.fullmatch("(?:[01][0-9]|2[0-3]):[0-5][0-9]", hm):
        raise ValueError("分时时刻无效")
    return "09:30" <= hm <= "11:30" or "13:01" <= hm <= "15:00"


def _series(day, prev, points, source):
    if not points or any(p["price"] <= 0 for p in points):
        raise ValueError("无有效分时数据")
    if any(a["time"] >= b["time"] for a, b in zip(points, points[1:])):
        raise ValueError("分时时间乱序")
    return dict(date=day, prev=prev, points=points, source=source)


def _qq_intraday(symbol):
    url = _T_BASE + "minute/query?code=" + symbol
    data = json.loads(_read(url))["data"][symbol]
    compact = data["data"]["date"]
    day = datetime.strptime(compact, "%Y%m%d").date().isoformat()
    fields = data["qt"].get(symbol, [])
    prev = _value(fields[4]) if len(fields) > 30 and fields[30][:8] == compact else None
    points, last = [], 0
    for row in data["data"]["data"]:
        minute, price, lots, *rest = row.split()
        hm = minute[:2] + ":" + minute[2:]
        if not _regular(hm):
            continue
        # 该接口返回累计手数与累计成交额，13:00 通常复记 11:30 的值。
        total = _shares(lots)
        if total < last:
            raise ValueError("分时累计成交量倒退")
        avg = round(_value(rest[0]) / total, 3) if rest and total else None
        points.append(dict(time=hm, price=_value(price), volume=total - last, avg=avg))
        last = total
    return _series(day, prev, points, _TENCENT)


def _em_intraday(symbol):
    path = ("trends2/get?fields1=f1,f2,f3,f4,f5,f6,f7,f8,f9,f10,f11,f12,f13,f14,f15,f16,f17"
            "&fields2=f51,f52,f53,f54,f55,f56,f57,f58&ndays=1")
    data = _em_history(symbol, path)
    points = []
    day = date.fromisoformat(data["trends"][-1][:10]).isoformat()
    for row in data["trends"]:
        stamp, _, price, _, _, lots, _, avg = row.split(",")
        hm = stamp[11:16]
        if stamp[:10] == day and _regular(hm):
            points.append(dict(time=hm, price=_value(price), volume=_shares(lots),
                               avg=_value(avg) if avg not in ("-", "") else None))
    return _series(day, _value(data["preClose"]), points, _EAST)


def intraday(code: str) -> dict:
    """仅保留常规交易时段，不拼接掉线空白和盘后固定价交易。"""
    return _request(_qq_intraday, _em_intraday, _symbol(code))
