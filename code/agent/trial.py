"""冻结两组同起点的模拟组合。历史预测误差和上线后的成交分开记录。"""
from contextlib import ExitStack, closing
import logging
from pathlib import Path
from threading import Lock, Thread

from agent.forward import freeze, mark_books, may_freeze
from agent.planner import make_plan, VERSION as BASELINE
from agent.research import data_for, stamp, fingerprint
from agent.validation import validate, challenger_plan, VERSION, CHALLENGER, MIN_BARS
from core.book import Book
from core.files import dump, load

LABELS = {"ridge": "原模型", "challenger": "收缩模型"}


def paired_items(series, quotes, accounts, day):
    # 两个试验账户均要求 160 个成熟标签，不改变工作台对短历史的处理。
    a = make_plan(series, quotes, accounts["ridge"], day, version=BASELINE, min_bars=MIN_BARS, weight=1.0)
    b = challenger_plan(series, quotes, accounts["challenger"], day)
    other = {x["code"]: x for x in b["items"]}
    return [dict(code=x["code"], name=x["name"], score_bp=x["score_bp"],
                 challenger_bp=other[x["code"]]["score_bp"],
                 targets=dict(ridge=x["target"], challenger=other[x["code"]]["target"]))
            for x in a["items"]]


class ModelTrial:
    def __init__(self, home):
        self.home = Path(home)
        self.base = self.home/"runs"/"cn"/"trials"/(BASELINE+"_"+CHALLENGER)
        self.lock = Lock()
        self.building = None
        self.failed = set()
        self.latest = None
        self.forward = []

    def _metrics(self, day):
        return self.base/day/(VERSION+".json")

    def _build(self, day):
        try:
            series, _ = data_for(self.home, day)
            result = validate(series, day)
            dump(self._metrics(day), dict(result, created_at=stamp(), input_sha256=fingerprint(series)))
        except Exception:
            logging.exception("滚动验证失败 %s", day)
            with self.lock:
                self.failed.add(day)
        finally:
            with self.lock:
                self.building = None

    def schedule(self, day):
        with self.lock:
            if self.building or day in self.failed or self._metrics(day).exists():
                return
            self.building = day
            Thread(target=self._build, args=(day,), name="rolling-validation", daemon=True).start()

    def advance(self, day, quotes, now):
        # 所有账户操作仅由行情后台发起。验证计算不阻塞撮合。
        self.schedule(day)
        path = self.base/day/"decision.json"
        with self.lock, ExitStack() as stack:
            if self.latest == day and (now.weekday() >= 5 or now.hour < 9 or now.hour >= 16):
                return
            decision = load(path, None)
            if not decision and not may_freeze(day, now):
                return
            books = {k: stack.enter_context(closing(Book(str(self.base/"books"/(k+".sqlite3")))))
                     for k in LABELS}
            if not decision:
                series, closing_quotes = data_for(self.home, day)
                accounts = {k:b.snapshot(closing_quotes, now) for k,b in books.items()}
                items = paired_items(series, closing_quotes, accounts, day)
                freeze(path, day, now, accounts, items, LABELS)
                decision = load(path, None)
            self.forward = mark_books(day, decision, books, quotes, now)
            self.latest = day

    def view(self, day, historical=False):
        # 页面只读，未登记过的对照账户保持空白。
        with self.lock:
            pending = "building" if self.building == day else "unavailable"
            metrics = load(self._metrics(day), {"status":"error" if day in self.failed else pending})
            decision = load(self.base/day/"decision.json", None)
            if decision and self.latest == day and not historical:
                decision["forward"] = list(self.forward)
            return dict(metrics=metrics, decision=decision, baseline=BASELINE, challenger=CHALLENGER)
