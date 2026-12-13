"""研究副本和四个前瞻账户。永不读取或提交工作台的委托。"""
from contextlib import ExitStack, closing
from datetime import date
import logging
from pathlib import Path
import shutil
from threading import Lock, Thread

from agent.committee import decide
from agent.replay import NAMES
from agent.forward import freeze, may_freeze, mark_books
from agent.research import data_for, research, review_archive, root, report_path
from core.book import Book
from core.files import load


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
        report = load(report_path(self.home,day),None)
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
        if not may_freeze(day,now):
            return False
        series,quotes = data_for(self.home,day)
        accounts = {k:b.snapshot(quotes,now) for k,b in books.items()}
        items = decide(series,quotes,accounts,day)
        freeze(path,day,now,accounts,items,NAMES)
        return True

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
            self.forward = mark_books(day,decision,books,quotes,now)
        # 复核和回放均在独立线程中运行，失败时保留基线、前瞻委托和原始日终档案。
        if not report_path(self.home,day).exists():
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
