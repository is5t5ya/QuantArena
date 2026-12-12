"""本机行情缓存、独立账本和日终档案。时间均为北京时间。"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import re
from threading import Event, RLock, Lock, Thread
import time

from agent.planner import POOL, plan
from core.book import Book
from markets import cn

BJT = timezone(timedelta(hours=8))
DEFAULTS = list(POOL)
SYMBOL = re.compile(r"(?:600|601|603|605|000|001|002|003)[0-9]{3}")


def now_cn():
    return datetime.now(BJT).replace(tzinfo=None, microsecond=0)


def session(at):
    if at.weekday() >= 5:
        return "周末休市", 600
    hm = at.hour * 100 + at.minute
    if hm < 915:
        return "盘前", 120
    if hm < 930:
        return "开盘前", 15
    if hm < 1130 or 1300 <= hm < 1457:
        return "竞价时段", 10
    if 1130 <= hm < 1300:
        return "午间休市", 45
    if hm < 1500:
        return "收盘集合竞价", 10
    if hm < 1531:
        return "盘后", 45
    return "已收盘", 300


def load(file, default):
    if file.exists():
        return json.loads(file.read_text(encoding="utf-8"))
    return default


def dump(file, obj):
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".part")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, file)


def valid(code):
    if not isinstance(code, str) or not SYMBOL.fullmatch(code):
        raise ValueError("请输入沪深主板普通股票的六位代码")
    return code


def effective_daily(bars, quote):
    """盘中用同日快照补足日K，不覆盖日期更新的源行情。"""
    if not bars or not quote or not all(quote.get(k, 0) > 0 for k in ("open", "high", "low", "price")):
        return bars
    day = quote["asof"][:10]
    if day < bars[-1]["date"] or quote["asof"][11:16] < "09:30":
        return bars
    if day == bars[-1]["date"] and quote["asof"][11:16] >= "15:00":
        return bars
    tail = {"date": day, "close": quote["price"], **{k:quote[k] for k in ("open","high","low","volume","source")}}
    return (bars[:-1] if day == bars[-1]["date"] else bars) + [tail]


class Service:
    def __init__(self, home, feed=cn):
        self.home, self.feed = Path(home), feed
        self.raw = self.home / "data" / "raw"
        self.archive = self.home / "data" / "snapshots"
        self.runs = self.home / "runs" / "cn"
        for d in (self.raw, self.archive, self.runs):
            d.mkdir(exist_ok=True, parents=True)
        self.guard = RLock()
        self.chart_lock = {i:Lock() for i in range(16)}
        self.kick = Event()
        self.books = {k:Book(str(self.runs / (k + ".sqlite3"))) for k in ("manual", "agent")}
        self.watch = load(self.raw / "watch.json", DEFAULTS.copy())
        cutoff = now_cn().isoformat(" ")
        self.q = {c:q for c,q in load(self.raw / "quotes.json", {}).items() if q["asof"] <= cutoff}
        self.latest = load(self.runs / "last-plan.json", None)
        self.marks = {}
        self.timestamp = None
        self.problem = "正在更新行情"
        self.busy = False
        self.last_attempt = 0
        self.batch_lock = Lock()
        self.equity_day = ""
        self.equity = {}

    def universe(self):
        with self.guard:
            return list(dict.fromkeys(self.watch + DEFAULTS + [c for b in self.books.values() for c in b.codes()]))

    def refresh(self):
        if not self.batch_lock.acquire(False):
            return
        try:
            self.last_attempt = time.monotonic()
            codes = self.universe()
            incoming = self.feed.quotes(codes)
            at = now_cn()
            with self.guard:
                usable = {c:q for c,q in incoming.items() if c in codes and q.get("code")==c
                          and self.q.get(c,{}).get("asof","") <= q["asof"] <= at.isoformat(" ") and q["price"] > 0}
                self.problem = "" if len(usable)==len(codes) else "部分报价缺失或较旧，保留最近快照"
                if usable:
                    self.q.update(usable)
                    dump(self.raw / "quotes.json", self.q)
                    self.timestamp = at.isoformat(" ")
                    for book in self.books.values():
                        book.process(usable, at)
                    self.record_equity(usable,at)
        except Exception:
            logging.exception("刷新报价失败")
            self.problem = "行情源连接失败，保留最后快照，本轮不撮合"
            self.timestamp = None
        finally:
            self.batch_lock.release()

    def record_equity(self, usable, at):
        """每分钟只保留最后观测值。无有效新报价的时段不补点。"""
        if session(at)[0] != "竞价时段":
            return
        fresh = {c:q for c,q in usable.items()
                 if 0 <= (at-datetime.fromisoformat(q["asof"])).total_seconds() <= 60
                 and session(datetime.fromisoformat(q["asof"]))[0]=="竞价时段"}
        if not fresh:
            return
        day = at.date().isoformat()
        path = self.runs/day/"equity.json"
        if self.equity_day != day:
            self.equity_day = day
            self.equity = load(path,{})
        hm=at.strftime("%H:%M")
        for name, book in self.books.items():
            status=book.snapshot(fresh,at)
            if not status["stale"]:
                points=self.equity.setdefault(name,{})
                points[hm]={"time":hm,"pnl":status["daily_pnl"],"total":status["total"]}
        dump(path,self.equity)

    def curve(self, day):
        if not day:
            return {}
        data = self.equity if self.equity_day==day else load(self.runs/day/"equity.json",{})
        return {name:[values[k] for k in sorted(values)] for name,values in data.items()}

    def cached(self, code, kind, ttl, fresh=False):
        path = self.raw / (code + "-" + kind + ".json")
        key = (code, kind)
        with self.chart_lock[int(code)%16]:
            old = load(path, None)
            if old and not fresh and time.monotonic() - self.marks.get(key, -1e9) < ttl:
                return old, ""
            try:
                result = self.feed.daily(code, 480) if kind=="daily" else self.feed.intraday(code)
                if not result or (kind=="minute" and not result.get("points")):
                    raise ValueError("空行情")
                def day(data):
                    return data[-1]["date"] if kind=="daily" else data["date"]
                if old and day(old)>day(result):
                    raise ValueError("返回日期早于本地快照")
                dump(path,result)
                self.marks[key]=time.monotonic()
                return result,""
            except Exception:
                logging.warning("更新 %s %s 失败",code,kind,exc_info=True)
                return old, ("日线" if kind=="daily" else "分时")+("使用本地缓存" if old else "暂不可用")

    def chart(self, code, history=None):
        valid(code)
        if history:
            snap = self.get_archive(history)
            if code not in snap["daily"]:
                raise ValueError("该日未记录此标的")
            return {"daily":snap["daily"][code],"intraday":snap["minute"].get(code),"warnings":[]}
        with self.guard:
            if code not in self.universe():
                raise ValueError("请先添加到自选列表")
        live = session(now_cn())[1]<=45
        with ThreadPoolExecutor(2) as pool:
            days = pool.submit(self.cached,code,"daily",180 if live else 1800)
            mins = pool.submit(self.cached,code,"minute",25 if live else 300)
            bars,w1 = days.result()
            intraday,w2 = mins.result()
        with self.guard:
            quote = self.q.get(code)
        return {"daily":effective_daily(bars or [],quote),"intraday":intraday,"warnings":[x for x in (w1,w2) if x]}

    def dates(self):
        return sorted([p.stem for p in self.archive.glob("????-??-??.json")],reverse=True)

    def get_archive(self, day):
        if day not in self.dates():
            raise ValueError("没有该日归档")
        return load(self.archive/(day+".json"),None)

    def state(self, history=None):
        if history:
            result=self.get_archive(history)["state"]
            result["dates"]=self.dates()
            return result
        with self.guard:
            at = now_cn()
            label, secs = session(at)
            universe = self.universe()
            day=max((q["asof"][:10] for c,q in self.q.items() if c in universe),default="")
            return {"now":at.isoformat(" "),"session":label,"interval":secs,
                    "curve_day":day,"curve":self.curve(day),
                    "updated":self.timestamp,"warning":self.problem,"planning":self.busy,
                    "watch":self.watch[:], "pool":DEFAULTS, "dates":self.dates(),
                    "quotes":{k:self.q[k] for k in universe if k in self.q},
                    "accounts":{k:b.snapshot(self.q,at) for k,b in self.books.items()},"plan":self.latest}

    def change_watch(self,code,add):
        valid(code)
        if add:
            quote = self.feed.quotes([code]).get(code)
            if not quote or quote["code"]!=code or quote["price"]<=0 or quote["asof"]>now_cn().isoformat(" "):
                raise ValueError("没有可用报价，请核对股票代码或稍后重试")
        with self.guard:
            if add and code not in self.watch:
                if len(self.watch)>=24:
                    raise ValueError("自选列表上限为 24 只")
                self.watch.append(code)
                self.q[code]=quote
            if not add and code in self.watch:
                if len(self.watch)<=1:
                    raise ValueError("请至少保留一只股票")
                self.watch.remove(code)
            dump(self.raw/"watch.json",self.watch)
        self.kick.set()
        return {"watch":self.watch[:]}

    def order(self,data):
        code=valid(data.get("code"))
        key=data.get("request_id","")
        if not isinstance(key,str) or not re.fullmatch("[a-zA-Z0-9-]{10,64}",key):
            raise ValueError("缺少模拟订单编号")
        with self.guard:
            if code not in self.universe() or code not in self.q or not self.timestamp:
                raise ValueError("暂时没有可用报价")
            return self.books["manual"].submit(code,data.get("side"),data.get("qty"),self.q,now_cn(),key)

    def cancel(self,order_id):
        with self.guard:
            return self.books["manual"].cancel(order_id,now_cn())

    def after_close(self):
        at=now_cn()
        if at.weekday()<5 and at.hour<16:
            return
        with self.guard:
            if not self.timestamp or self.busy:
                return
            quotes={c:self.q[c] for c in self.universe() if c in self.q}
            dates={quotes[c]["asof"][:10] for c in POOL if c in quotes}
            if len(dates)!=1 or any(c not in quotes or quotes[c]["asof"][11:16] < "15:00"
                                    or quotes[c]["asof"] > at.isoformat(" ") for c in POOL):
                return
            day=dates.pop()
            if (at.date()-datetime.fromisoformat(day).date()).days not in range(4):
                return
            if (self.archive/(day+".json")).exists():
                return
            self.busy=True
        try:
            def capture(c):
                bars,warning=self.cached(c,"daily",0,True)
                if warning or not bars or bars[-1]["date"]!=day:
                    return c,None,None
                intr,_=self.cached(c,"minute",90)
                return c,bars,intr if intr and intr["date"]==day else None
            series,minute={},{}
            with ThreadPoolExecutor(4) as pool:
                for c,bars,intr in pool.map(capture,quotes):
                    if bars:
                        series[c]=bars
                    if intr:
                        minute[c]=intr
            if not all(c in series for c in POOL):
                logging.warning("日终数据缺失，稍后重试")
                return
            with self.guard:
                at=now_cn()
                if session(at)[0]=="竞价时段":
                    return
                agent=self.books["agent"]
                result=plan(series,quotes,agent.snapshot(quotes,at),day)
                result["created_at"]=at.isoformat(" ")
                # 取消上轮未成交意向。新订单使用每股票、每交易日固定的幂等编号。
                for order in agent.snapshot(quotes,at)["orders"]:
                    if order["status"]=="pending" and order["created_at"][:10]<day:
                        agent.cancel(order["id"],at)
                for item in sorted(result["items"],key=lambda x:x["delta"]):
                    delta=item["delta"]
                    if not delta:
                        continue
                    try:
                        order=agent.submit(item["code"],"buy" if delta>0 else "sell",abs(delta),
                                           quotes,at,"agent-"+day+"-"+item["code"])
                        item["order_id"]=order["id"]
                    except ValueError as exc:
                        item["blocked"]=str(exc)
                self.latest=result
                self.busy=False
                dump(self.runs/"last-plan.json",result)
                dump(self.runs/day/"decision.json",result)
                state=self.state()
                state["quotes"]=quotes
                dump(self.archive/(day+".json"),{"state":state,"daily":series,"minute":minute})
                logging.info("已保存 %s 收盘快照",day)
        finally:
            self.busy=False

    def background(self):
        last_close=0
        while True:
            self.kick.clear()
            self.refresh()
            if time.monotonic()-last_close>=180 or not last_close:
                last_close=time.monotonic()
                try:
                    self.after_close()
                except Exception:
                    logging.exception("归档失败，稍后重试")
            wait=session(now_cn())[1]
            if self.problem:
                wait=min(wait,30)
            # 盘前、午休的长间隔不能错过开盘。
            at_wait=now_cn()
            if at_wait.weekday()<5:
                for hour,minute in [(9,15),(9,30),(13,0),(16,0)]:
                    remaining=(at_wait.replace(hour=hour,minute=minute,second=0)-at_wait).total_seconds()
                    if remaining>0:
                        wait=min(wait,remaining)
            self.kick.wait(wait)

    def start(self):
        Thread(target=self.background,name="cn-market",daemon=True).start()
