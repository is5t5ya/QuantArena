"""只为尚未冻结的前瞻计划取证。时间为带时区的 UTC，首次观察晚于决策的资料不可回填。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
import math
import os
import re
from threading import Lock
from time import monotonic, sleep
from urllib.parse import urlparse
from urllib.request import Request, ProxyHandler, build_opener
from xml.etree import ElementTree as XML

from .us_symbols import ISSUERS, POOL

_AGENT = "QuantRivals/1.0 (+https://github.com/is5t5ya/QuantRivals/issues)"
_TREASURY = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value="
_NEWS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={}&region=US&lang=en-US"
_INCOME = "https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/"
_SEC_LOCK = Lock()
_last_sec = 0.
_opener = build_opener()
_ERRORS = (ValueError, OSError, HTTPException, TypeError, IndexError, AttributeError, KeyError, XML.ParseError, OverflowError)


def use_local_proxy(port):
    """只影响此模块的公开财报、新闻及国债请求。"""
    global _opener
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("无效的本机代理端口")
    _opener = build_opener(ProxyHandler({"https": f"http://127.0.0.1:{port}"}))


def utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def read(url, agent=_AGENT):
    with _opener.open(Request(url, headers={"User-Agent": agent}), timeout=8) as res:
        data = res.read(4_000_001)
    if len(data) > 4_000_000:
        raise ValueError("资料过长")
    return data


def _sec(url, agent):
    global _last_sec
    with _SEC_LOCK:
        delay = _last_sec + .35 - monotonic()
        if delay > 0:
            sleep(delay)
        _last_sec = monotonic()
        return json.loads(read(url, agent))


def _income(rows, at, source, url):
    # 键为季度结束日，值为 (净利润美元，实际发布时刻或空值，资料链接)。
    valid = {d: row for d, row in rows.items() if d <= at.date() and math.isfinite(row[0])}
    end = max(valid)
    if (at.date()-end).days > 185:
        raise ValueError("季报过旧")
    prior = [d for d in valid if 350 <= (end-d).days <= 380]
    if not prior:
        raise ValueError("缺少去年同期可比季度")
    last = max(prior)
    value, published, link = valid[end]
    old, _, old_url = valid[last]
    change = round(100 * (value/old-1), 2) if old > 0 and value >= 0 else None
    vote = 1 if value > 0 and value > old else -1 if value < old or value < 0 else 0
    return dict(source=source, url=link or url, prior_url=old_url or url, published=published,
                period=end.isoformat(), prior_period=last.isoformat(), value=value, prior=old,
                change_pct=change, vote=vote, observed=at.isoformat())


def sec_income(code, agent):
    cik = ISSUERS[code][2]
    filings = _sec(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", agent)
    if int(filings["cik"]) != cik or code not in filings["tickers"]:
        raise ValueError("申报主体不一致")
    recent = filings["filings"]["recent"]
    accepted = dict(zip(recent["accessionNumber"], recent["acceptanceDateTime"], strict=True))
    url = f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/NetIncomeLoss.json"
    data = _sec(url, agent)
    if int(data["cik"]) != cik or data["tag"] != "NetIncomeLoss":
        raise ValueError("SEC 指标或主体不一致")
    at = utc()
    rows = {}
    for fact in data["units"]["USD"]:
        key = fact["accn"]
        if key not in accepted or fact["form"] not in ("10-Q", "10-K", "10-Q/A", "10-K/A"):
            continue
        end = date.fromisoformat(fact["end"])
        published = datetime.fromisoformat(accepted[key]).astimezone(timezone.utc)
        if published > at or not 77 <= (end - date.fromisoformat(fact["start"])).days <= 104:
            continue
        if end not in rows or published.isoformat() > rows[end][1]:
            link = f"https://www.sec.gov/Archives/edgar/data/{cik}/{key.replace('-', '')}/{key}-index.html"
            rows[end] = (float(fact["val"]), published.isoformat(), link)
    return _income(rows, at, "SEC EDGAR", url)


def finance(code):
    # SEC 要求声明组织和联系信息。本地显式配置后使用，绝不把联系方式写入日志或结果。
    agent = os.getenv("QUANTRIVALS_SEC_USER_AGENT", "").strip()
    if agent:
        try:
            return sec_income(code, agent)
        except _ERRORS:
            pass
    now = utc()
    start = int((now-timedelta(days=740)).timestamp())
    url = (f"{_INCOME}{code}?symbol={code}&type=quarterlyNetIncome"
           f"&period1={start}&period2={int(now.timestamp())}")
    result = json.loads(read(url))["timeseries"]["result"][0]
    if result["meta"]["symbol"] != [code] or result["meta"]["type"] != ["quarterlyNetIncome"]:
        raise ValueError("财务指标或标的错误")
    rows = {date.fromisoformat(r["asOfDate"]): (float(r["reportedValue"]["raw"]), None, None)
            for r in result["quarterlyNetIncome"] if r["periodType"] == "3M" and r["currencyCode"] == "USD"}
    return _income(rows, utc(), "Yahoo Finance", f"https://finance.yahoo.com/quote/{code}/financials/")


_POSITIVE = re.compile(r"\b(beats?|raises?|upgrades?|surges?|rallies|gains?|outperforms?|jumps?|soars?|record high)\b", re.I)
_NEGATIVE = re.compile(r"\b(misses|missed|cuts?|downgrades?|slumps?|declines?|falls?|drops?|plunges?|lawsuit|recall|probe)\b", re.I)


def news(code):
    url = _NEWS.format(code)
    feed = XML.fromstring(read(url))
    at, items, seen = utc(), [], set()
    aliases = "|".join(map(re.escape, ISSUERS[code][3]))
    match = re.compile(rf"\b(?:{code}|(?i:{aliases}))\b")
    for node in feed.iter("item"):
        title = " ".join((node.findtext("title") or "").split())
        link = node.findtext("link") or ""
        if (not match.search(title) or title.casefold() in seen or len(title) > 300
                or urlparse(link).scheme != "https" or not urlparse(link).hostname):
            continue
        try:
            dt = parsedate_to_datetime(node.findtext("pubDate") or "")
        except (ValueError, TypeError, OverflowError):
            continue
        if not dt.tzinfo or not timedelta(0) <= at-dt <= timedelta(hours=72):
            continue
        seen.add(title.casefold())
        vote = int(bool(_POSITIVE.search(title))) - int(bool(_NEGATIVE.search(title)))
        items.append(dict(title=title, url=link, published=dt.astimezone(timezone.utc).isoformat(), vote=vote))
    items = sorted(items, key=lambda i: i["published"], reverse=True)[:5]
    net = sum(i["vote"] for i in items)
    return dict(source="Yahoo Finance RSS", url=url, observed=at.isoformat(), items=items,
                vote=(net > 0)-(net < 0), missing=not items)


def macro(day):
    yields = {}
    for year in (int(day[:4]), int(day[:4])-1):
        doc = XML.fromstring(read(_TREASURY + str(year)))
        for row in doc.findall(".//{*}properties"):
            label = row.findtext("{*}NEW_DATE", "")[:10]
            short, long = row.findtext("{*}BC_2YEAR"), row.findtext("{*}BC_10YEAR")
            if not label or label > day or not short or not long:
                continue
            yields[label] = float(short), float(long)
        if len(yields) >= 21:
            break
    dates = sorted(yields)
    if len(dates) < 21 or (date.fromisoformat(day)-date.fromisoformat(dates[-1])).days > 6:
        raise ValueError("美债期限数据不足或过旧")
    short, long = yields[dates[-1]]
    delta = round((long - yields[dates[-21]][1]) * 100, 2)
    if not all(map(math.isfinite, (short, long, delta))):
        raise ValueError("利率无效")
    return dict(source="美国财政部", url=_TREASURY + dates[-1][:4], day=dates[-1],
                observed=utc().isoformat(), short=short, long=long, spread_bp=round((long-short)*100, 2),
                since=dates[-21], delta_bp=delta, vote=-1 if delta >= 25 else 0)


def _optional(fn, arg):
    try:
        return fn(arg)
    except _ERRORS:
        return dict(missing=True, vote=0, observed=utc().isoformat())


def collect(day):
    with ThreadPoolExecutor(4) as pool:
        rates = pool.submit(_optional, macro, day)
        pending = {k: (pool.submit(_optional, finance, k), pool.submit(_optional, news, k)) for k in POOL}
        assets = {k: dict(finance=a.result(), news=b.result()) for k, (a, b) in pending.items()}
    return dict(day=day, assets=assets, macro=rates.result(), at=utc().isoformat())
