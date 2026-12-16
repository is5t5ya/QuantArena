"""隔离的浏览器回归，所有写操作使用临时账本，不调用真实行情。"""
from pathlib import Path
import subprocess
import sys
import threading
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlparse, parse_qs

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from main import Handler, Service, ThreadingHTTPServer
from test_cycle import FakeFeed, FRIDAY, MONDAY, SYMBOL
import us_fixture
from core.files import dump


class BrowserFeed(FakeFeed):
    def __init__(self):
        super().__init__()
        self.hour_reads = 0

    def intraday(self, code):
        line = super().intraday(code)
        line["points"][-1]["time"] = self.data[code]["asof"][11:16]
        return line

    def hourly(self, code, limit=240):
        self.hour_reads += 1
        # 按每段收线时刻标记。当天未结束的第一根 K 线也标记为 10:30。
        bars = [
            {**row, "time": end, "volume": row["volume"] // 4}
            for row in self.rows[code][-limit // 4 - 1:]
            for end in ("10:30", "11:30", "14:00", "15:00")
        ]
        q = self.data[code]
        if q["asof"][:10] > bars[-1]["date"]:
            bars.append(dict(date=q["asof"][:10], time="10:30", open=q["open"],
                             close=q["price"], high=q["high"], low=q["low"],
                             volume=q["volume"], source="测试"))
        return bars[-limit:]


class BrowserService(Service):
    def get_archive(self, day):
        saved = super().get_archive(day)
        # 读取旧版日终档案，验证小时 K 缺失时不会尝试请求当天行情。
        saved.pop("hourly", None)
        return saved


class TestHandler(Handler):
    def dispatch(self):
        if self.path.startswith("/api/us/chart?"):
            args=parse_qs(urlparse(self.path).query)
            k=args["code"][0]
            hourly=args["period"][0]=="hour"
            rows=self.server.us_rows[k][-240:]
            bar=rows[-1]
            label=bar["date"]+(" 16:00" if hourly else "")
            return self.send_body(200,dict(code=k,name="合成样本",source="合成行情",asof=label,
                warnings=["测试账户，结果仅用于界面演示"],daily=[] if hourly else rows,
                hourly=[dict(bar,time="16:00")] if hourly else [],
                quote=dict(code=k,asof=label,price=bar["close"],prev=rows[-2]["close"])))
        if self.path=="/api/fixture":
            return self.send_body(200,{"fixture":True,"hour_reads":self.server.service.feed.hour_reads})
        if self.command=="POST" and self.path=="/api/fixture/lunch":
            self.server.clock.return_value = MONDAY + timedelta(hours=3)
            return self.send_body(200,{"session":"午间休市"})
        super().dispatch()


def run():
    feed=BrowserFeed()
    feed.data["600001"]={**feed.data[SYMBOL],"code":"600001","name":"样本校验"}
    feed.rows["600001"]=feed.rows[SYMBOL]
    with TemporaryDirectory(dir=HERE) as d, patch("service.now_cn",return_value=FRIDAY) as clock:
        app=BrowserService(d,feed)
        us_rows=us_fixture.stage(app.us)
        app.us.state["skipped"]=["2026-12-14"]
        dump(app.us.root/"decisions"/"2026-12-11.json",
             dict(day="2026-12-11",execute_on="2026-12-14",frozen_at="2026-12-11T22:00:00+00:00",
                  orders={"rivals":[dict(code="AAPL",side="buy",qty=7)],"SPY":[]}))
        app.refresh()
        app.after_close()
        app.arena.advance(FRIDAY.date().isoformat(),feed.data,FRIDAY)
        app.trial._build(FRIDAY.date().isoformat())
        app.trial.advance(FRIDAY.date().isoformat(),feed.data,FRIDAY)
        for i in range(7):
            clock.return_value=MONDAY+timedelta(minutes=i)
            feed.update(clock.return_value, .01*i)
            app.refresh()
            app.arena.advance(FRIDAY.date().isoformat(),feed.data,clock.return_value)
            app.trial.advance(FRIDAY.date().isoformat(),feed.data,clock.return_value)
        with ThreadingHTTPServer(("127.0.0.1",18787),TestHandler) as server:
            server.service=app
            server.us_rows=us_rows
            server.clock=clock
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with patch("us_service.sources.utc",return_value=us_fixture.BEFORE):
                    subprocess.run(["node",str(HERE/"browser.cjs"),"fixture"],check=True)
            finally:
                server.shutdown()
                thread.join()
                for book in app.books.values():
                    book.close()


if __name__=="__main__":
    run()
