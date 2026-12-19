"""本地启动：python main.py。仅监听 IPv4 回环，无券商下单通道。"""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
import json
import logging
from pathlib import Path
import sys
import time
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "code"))
from service import Service, now_cn
from core.files import load
from markets.cn import MarketDataError
from markets import us

STATIC = {"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),
          "/v2":("v2.html","text/html"),"/v2.js":("v2.js","text/javascript"),
          "/v2.css":("v2.css","text/css"),
          "/arena.js":("arena.js","text/javascript"),
          "/us.js":("us.js","text/javascript"),
          "/chart.js":("chart.js","text/javascript"),"/style.css":("style.css","text/css")}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_body(self, status, result, mime="application/json"):
        if mime=="application/json":
            result = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",",":")).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Length",str(len(result)))
        self.end_headers()
        self.wfile.write(result)

    def dispatch(self):
        service=self.server.service
        url=urlparse(self.path)
        route=url.path
        host=self.headers.get("Host","")
        if host not in {f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"}:
            return self.send_body(403,{"error":"仅允许本地访问"})
        if self.command=="GET":
            if route in STATIC:
                file,mime=STATIC[route]
                data=(ROOT/"code"/"web"/file).read_bytes()
                return self.send_body(200,data,mime)
            params=parse_qs(url.query)
            day=params.get("date",[""])[0]
            if route=="/api/health":
                return self.send_body(200,{"app":"agent-cn-local","now":now_cn().isoformat(" ")})
            if route=="/api/state":
                return self.send_body(200,service.state(day))
            if route=="/api/arena":
                return self.send_body(200,service.comparison(day))
            if route=="/api/us/v2":
                report = load(service.us.home/"runs/us/us-v2/report.json", None)
                return self.send_body(200, {"report":report})
            if route=="/api/us/research":
                if day:
                    raise ValueError("请查看美股决策记录，不支持按 A 股日期回放")
                return self.send_body(200,service.us.view())
            if route=="/api/us/chart":
                if day:
                    raise ValueError("美股暂不支持日终档案回放")
                return self.send_body(200, us.chart(params.get("code",[""])[0],params.get("period",["day"])[0]))
            if route=="/api/chart":
                return self.send_body(200,service.chart(params.get("code",[""])[0],day,params.get("period",[""])[0]))
        else:
            if self.headers.get("Origin") not in {None,"http://"+host} or self.headers.get_content_type()!="application/json" or self.headers.get("X-Local-App")!="aq":
                return self.send_body(403,{"error":"仅支持本地页面操作"})
            length=int(self.headers.get("Content-Length",0))
            if not 0<length<4096:
                raise ValueError("请求长度无效")
            data=json.loads(self.rfile.read(length))
            if not isinstance(data,dict):
                raise ValueError("请求格式无效")
            if route=="/api/refresh":
                if time.monotonic()-service.last_attempt>4:
                    service.refresh()
                return self.send_body(200,service.state())
            if route in ("/api/watch/add","/api/watch/remove"):
                return self.send_body(200,service.change_watch(data.get("code"),route.endswith("add")))
            if route=="/api/manual/order":
                return self.send_body(200,service.order(data))
            if route=="/api/manual/cancel":
                if type(data.get("id")) is not int:
                    raise ValueError("订单编号无效")
                return self.send_body(200,service.cancel(data["id"]))
        self.send_body(404,{"error":"地址不存在"})

    def do_GET(self):
        try:
            self.dispatch()
        except (ConnectionAbortedError,ConnectionResetError,BrokenPipeError):
            pass
        except (ValueError,MarketDataError) as exc:
            self.send_body(400,{"error":str(exc)})
        except Exception:
            logging.exception("本地请求处理失败")
            self.send_body(500,{"error":"本地服务出错，请查看 logs/market.log"})

    do_POST=do_GET


def run(port,home):
    (home/"logs").mkdir(parents=True,exist_ok=True)
    log=RotatingFileHandler(home/"logs"/"market.log",maxBytes=2_000_000,backupCount=3,encoding="utf-8")
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s",handlers=[log])
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:
        server.service=Service(home)
        server.service.start()
        logging.info("本地模拟服务已启动 127.0.0.1:%d",port)
        print(f"http://127.0.0.1:{port}/",flush=True)
        server.serve_forever()


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="QuantRivals · 美股研究与 A 股模拟")
    parser.add_argument("--port",type=int,default=8787)
    parser.add_argument("--home",type=Path,default=ROOT.parent if ROOT.name=="repo" else ROOT/".local")
    args=parser.parse_args()
    run(args.port,args.home.resolve())
