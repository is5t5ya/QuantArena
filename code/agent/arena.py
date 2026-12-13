"""研究副本和四个前瞻账户。永不读取或提交工作台的委托。"""
from contextlib import ExitStack, closing
from datetime import date, timedelta
import logging
from pathlib import Path
import shutil
from threading import Lock, Thread

from agent.committee import decide
from agent.replay import NAMES, rebalance
from agent.research import data_for, research, review_archive, root
from core.book import Book
from core.files import load, dump


def _summary(key, state):
    return dict(id=key,name=NAMES[key],total=state["total"],return_pct=state["return_pct"],
                pending=sum(o["status"]=="pending" for o in state["orders"]),
                fills=len(state["fills"]),stale=state["stale"])


def _next_weekday(day):
    """未接入节假日日历，若下一工作日休市就让信号到期。"""
    d = date.fromisoformat(day)+timedelta(days=1)
    while d.weekday()>=5:
        d += timedelta(days=1)
    return d


def _cli():
    found = shutil.which("codex.exe") or shutil.which("codex")
    if found:
        return found
    installed = (Path.home()/".vscode/extensions").glob("openai.chatgpt-*/bin/windows-x86_64/codex.exe")
    return str(max(installed,key=lambda p:p.stat().st_mtime,default="codex"))


class Arena:
    def __init__(self, home):
        self.home = Path(home)
        self.base = root(home)
        self.lock = Lock()
        self.build_lock = Lock()
        self.building = None
        self.failed = {}
        self.active = None
        self.forward = []
        self.review_day = None

    def _build(self, day):
        try:
            research(self.home,day)
        except Exception:
            logging.exception("竞技场回放失败 %s",day)
            self.failed[day] = "无法完成该日对照，请检查日线完整性和服务日志。"
        finally:
            with self.build_lock:
                self.building = None

    def view(self, day, historical=False):
        if not day:
            return dict(status="empty",message="暂无完整日终档案。收盘归档后即可生成策略对照。")
        if date.fromisoformat(day).isoformat()!=day:
            raise ValueError("归档日期无效")
        folder = self.base/day
        report = load(folder/"history.json",None)
        if report is None:
            with self.build_lock:
                if day in self.failed:
                    return dict(status="error",message=self.failed[day])
                if self.building is None:
                    self.building = day
                    Thread(target=self._build,args=(day,),name="arena-replay",daemon=True).start()
            return dict(status="building",message="正在用相同的历史行情逐日回放四组策略…")
        frozen = load(folder/"decision.json",None)
        report["forward"] = []
        if frozen:
            report["items"] = frozen["items"]
            report["forward"] = frozen["forward"]
            report["forward_at"] = frozen["created_at"]
            if not historical:
                with self.lock:
                    if self.active==day:
                        report["forward"] = list(self.forward)
        report["llm"] = load(folder/"review.json",None)
        return report

    def _prepare(self, day, now, books):
        path = self.base/day/"decision.json"
        if path.exists():
            return True
        # 刚安装时不追记任何已错过的交易。盘中启动只观察，不补发旧意向。
        target_day = _next_weekday(day)
        if now.date().isoformat()<day or now.date()>target_day:
            return False
        if now.date()==target_day and now.hour*100+now.minute>=930:
            return False
        if now.date().isoformat()==day and now.hour<16:
            return False
        series,quotes = data_for(self.home,day)
        accounts = {k:b.snapshot(quotes,now) for k,b in books.items()}
        items = decide(series,quotes,accounts,day)
        frozen = []
        for k,a in accounts.items():
            held = {p["code"]:p["qty"] for p in a["positions"]}
            row = _summary(k,a)
            row["pending"] = sum(x["targets"][k]!=held.get(x["code"],0) for x in items)
            frozen.append(row)
        dump(path,dict(date=day,execute_on=target_day.isoformat(),created_at=now.isoformat(" "),
                       items=items,forward=frozen))
        return True

    def _mark(self, day, decision, books, quotes, now):
        today = now.date().isoformat()
        hm = now.hour*100+now.minute
        scheduled = decision["execute_on"]
        trading = today==scheduled and (930<=hm<1130 or 1300<=hm<1457)
        expired = today>scheduled or (today==scheduled and hm>=1457)
        planned = {s["id"]:s for s in decision["forward"]}
        current = []
        for key,book in books.items():
            batch = f"arena-{key}-{day}"
            state = book.snapshot(quotes,now)
            for order in state["orders"]:
                if order["status"]=="pending" and (expired or not order["request_id"].startswith(batch+"-")):
                    book.cancel(order["id"],now)
            if trading:
                # 先成交可执行的卖单，再以释放的资金买入。缺价和资金不足的委托留给后续快照。
                book.process(quotes,now)
                targets = {x["code"]:x["targets"][key] for x in decision["items"]
                           if x["code"] in quotes and quotes[x["code"]]["asof"][:10]==today}
                rebalance(book,targets,quotes,now,batch)
            state = book.snapshot(quotes,now)
            summary = _summary(key,state)
            if today<scheduled or (today==scheduled and hm<930):
                summary["pending"] = planned[key]["pending"]
            elif not expired:
                held = {p["code"]:p["qty"] for p in state["positions"]}
                summary["pending"] = sum(x["targets"][key]!=held.get(x["code"],0) for x in decision["items"])
            current.append(summary)
        return current

    def advance(self, day, quotes, now):
        """只由行情后台触发。回放和浏览器 GET 均不允许启动模拟委托。"""
        if not day:
            return
        folder = self.base/day
        with self.lock, ExitStack() as stack:
            if self.active==day and (now.weekday()>=5 or now.hour<9 or now.hour>=16):
                return
            books = {k:stack.enter_context(closing(Book(str(self.base/"books"/(k+".sqlite3"))))) for k in NAMES}
            if self.active != day:
                if not self._prepare(day,now,books):
                    return
                self.active = day
            decision = load(folder/"decision.json",None)
            self.forward = self._mark(day,decision,books,quotes,now)
        # 复核和回放均在独立线程中运行，失败时保留基线、前瞻委托和原始日终档案。
        if not (folder/"history.json").exists():
            self.view(day)
        enabled = (self.base.parent/"enable-codex.local").is_file()
        if enabled and self.review_day!=day and not (folder/"review.json").exists():
            self.review_day = day
            Thread(target=self._review,args=(day,),name="arena-review",daemon=True).start()

    def _review(self, day):
        try:
            review_archive(self.home,day,_cli())
        except Exception:
            logging.exception("模型复核未完成 %s，已保留规则评议",day)
