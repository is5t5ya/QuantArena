"""隔离的浏览器回归，所有写操作使用临时账本，不调用真实行情。"""
from pathlib import Path
import subprocess
import sys
import threading
from datetime import timedelta
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from main import Handler, Service, ThreadingHTTPServer
from test_cycle import FakeFeed, FRIDAY, MONDAY, SYMBOL


class TestHandler(Handler):
    def dispatch(self):
        if self.path=="/api/fixture":
            return self.send_body(200,{"fixture":True})
        super().dispatch()


def run():
    feed=FakeFeed()
    feed.data["600001"]={**feed.data[SYMBOL],"code":"600001","name":"样本校验"}
    feed.rows["600001"]=feed.rows[SYMBOL]
    with TemporaryDirectory(dir=HERE) as d, patch("service.now_cn",return_value=FRIDAY) as clock:
        app=Service(d,feed)
        app.refresh()
        app.after_close()
        for i in range(7):
            clock.return_value=MONDAY+timedelta(minutes=i)
            feed.update(clock.return_value, .01*i)
            app.refresh()
        clock.return_value=MONDAY+timedelta(hours=3)
        with ThreadingHTTPServer(("127.0.0.1",18787),TestHandler) as server:
            server.service=app
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                subprocess.run(["node",str(HERE/"browser.cjs"),"fixture"],check=True)
            finally:
                server.shutdown()
                thread.join()
                for book in app.books.values():
                    book.close()


if __name__=="__main__":
    run()
