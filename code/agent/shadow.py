"""只跟踪已入围的本地量化方法，每个方法版本配一个同期原模型账户。"""
from contextlib import ExitStack, closing
from copy import deepcopy
from datetime import date, datetime, time
import hashlib
import json
import logging
from pathlib import Path
from sqlite3 import Error as DatabaseError
from threading import Lock

from agent import bench, planner
from agent.forward import freeze, mark_books, may_freeze
from agent.research import data_for
from core.book import Book
from core.files import load


LABELS = {"ridge": "原模型", "candidate": "候选模型"}


def version(method):
    """策略实现或参数改变时须提升对应版本。增加其他方法不影响已有账户。"""
    if not isinstance(method, str) or method not in bench.METHODS:
        raise ValueError("未知候选方法")
    key = (planner.VERSION, planner.POOL, bench.BENCH_VERSION, method, bench.MIN_BARS, bench.WINDOW)
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:16]


def _approved(path, method, day, now):
    entry = load(path, None)
    if (not isinstance(entry, dict) or entry.get("eligible") is not True
            or entry.get("method") != method or entry.get("version") != version(method)):
        return None
    signal = date.fromisoformat(entry["signal_day"])
    at = datetime.fromisoformat(entry["approved_at"])
    if (signal.isoformat() != entry["signal_day"] or signal.isoformat() > day
            or at.tzinfo is not None or at.isoformat(" ", timespec="seconds") != entry["approved_at"]
            or at > now or at < datetime.combine(signal, time(15))):
        return None
    return entry


class Shadow:
    def __init__(self, home):
        self.home = Path(home)
        self.root = self.home/"runs"/"cn"/"frontier"
        self.lock = Lock()
        self.rows = []

    def _advance_pair(self, entry, day, quotes, now):
        method, key = entry["method"], entry["version"]
        directory = self.root/"shadow"/method/key
        path = directory/day/"decision.json"
        decision = load(path, None)
        if not decision and not may_freeze(day, now):
            return None
        with ExitStack() as stack:
            books = {k: stack.enter_context(closing(Book(str(directory/"books"/(k+".sqlite3")))))
                     for k in LABELS}
            if not decision:
                series, close = data_for(self.home, day)
                accounts = {k: b.snapshot(close, now) for k, b in books.items()}
                base = planner.make_plan(series, close, accounts["ridge"], day, version=planner.VERSION,
                                         min_bars=bench.MIN_BARS, weight=1.0)
                other = bench.propose(series, close, accounts["candidate"], day, method)
                targets = {x["code"]: x["target"] for x in other["items"]}
                items = [dict(code=x["code"], targets={"ridge": x["target"], "candidate": targets[x["code"]]})
                         for x in base["items"]]
                freeze(path, day, now, accounts, items, LABELS)
                decision = load(path, None)
            forward = mark_books(day, decision, books, quotes, now)
        return dict(method=method, name=bench.METHODS[method], version=key, signal_day=entry["signal_day"],
                    approved_at=entry["approved_at"], date=day, created_at=decision["created_at"],
                    execute_on=decision["execute_on"], forward=forward)

    def advance(self, day, quotes, now):
        """每次轮询都核对名单，收盘后迟于日终归档入围的方法也可及时登记。"""
        if date.fromisoformat(day).isoformat() != day or day > now.date().isoformat():
            raise ValueError("无效的模拟日期")
        with self.lock:
            rows = []
            for method in bench.METHODS:
                try:
                    path = self.root/"approved"/(method+".json")
                    entry = _approved(path, method, day, now)
                    if entry:
                        row = self._advance_pair(entry, day, quotes, now)
                        if row:
                            rows.append(row)
                except (OSError, DatabaseError, ValueError, KeyError, TypeError):
                    logging.exception("本轮跳过候选模拟 %s", method)
            self.rows = rows

    def view(self):
        with self.lock:
            return deepcopy(self.rows)
