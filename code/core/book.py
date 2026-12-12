"""沪深普通主板的单账户模拟账本。输入时间均为北京时间，无真实下单接口。

只在连续竞价以新鲜快照价整笔模拟成交。撤单前持续等待合格报价。
资金、价格、费用以分记账。单边 0.05% 为统一示例费率，不模拟
真实税费、排队、滑点、分红送转、除权和特殊交易日规则。
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from threading import RLock

INITIAL = 100_000 * 100
FRESH_SECONDS = 60
CODES = re.compile(r"(?:60[0135]|00[0123])[0-9]{3}")


def _stamp(now):
    return now.isoformat(sep=" ", timespec="seconds")


def _session(dt):
    t = dt.time()
    return dt.weekday() < 5 and (
        time(9, 30) <= t < time(11, 30) or time(13) <= t < time(14, 57)
    )


def _cents(value):
    n = Decimal(str(value))
    if not n.is_finite() or not 0 < n <= 1_000_000:
        raise ValueError("报价无效")
    return int((n * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _fee(gross):
    return (gross + 1000) // 2000


def _public_order(order):
    return {**order, "price": order["price"] / 100 if order["price"] else None,
            "fee": order["fee"] / 100,
            "reserve": order["reserve"] / 100 if order["status"] == "pending" else 0}


def _mark(q, code, now):
    """只有可信、非未来的快照才能更新估值。休市价可估值但不可成交。"""
    if not q or q.get("code") != code:
        return None
    try:
        dt = datetime.strptime(q["asof"], "%Y-%m-%d %H:%M:%S")
        price, prev = _cents(q["price"]), _cents(q["prev"])
    except (ValueError, TypeError, KeyError, InvalidOperation):
        return None
    if price == 0 or prev == 0 or dt > now:
        return None
    return dict(price=price, prev=prev, asof=_stamp(dt), dt=dt)


def _special(name):
    return name.upper().startswith(("ST", "*ST", "N", "C")) or "退" in name


def _wait_reason(q, mark, now, created):
    if not _session(now):
        return "非连续竞价时段，等待下次有效行情"
    if not mark or not _session(mark["dt"]) or mark["asof"] < created:
        return "等待下单后的有效盘中报价"
    if (now - mark["dt"]).total_seconds() > FRESH_SECONDS:
        return "报价延迟超过 60 秒，等待更新"
    if not q.get("name") or _special(q["name"]):
        return "证券状态有变，暂不撮合"
    if not (q.get("open") or 0) > 0 or not (q.get("volume") or 0) > 0:
        return "停牌或无成交量，暂不撮合"
    if not 0 < (q.get("low") or 0) <= mark["price"] / 100 <= (q.get("high") or 0):
        return "报价不在当日价格范围内"
    prev, price = mark["prev"], mark["price"]
    if price >= (prev * 11 + 5) // 10 or price <= (prev * 9 + 5) // 10:
        return "触及或超出普通主板涨跌停范围，暂不撮合"
    return ""


@dataclass
class _Lot:
    name: str = ""
    qty: int = 0
    cost: int = 0
    bought: int = 0
    sold: int = 0
    flow: int = 0
    reserved: int = 0


class Book:
    def __init__(self, db_path):
        if str(db_path) != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self.db = sqlite3.connect(db_path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY, request_id TEXT UNIQUE NOT NULL,
                code TEXT NOT NULL, name TEXT NOT NULL, side TEXT NOT NULL,
                qty INTEGER NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                price INTEGER, fee INTEGER NOT NULL DEFAULT 0,
                quote_asof TEXT, source TEXT, reserve INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS marks (
                code TEXT PRIMARY KEY, asof TEXT NOT NULL,
                price INTEGER NOT NULL, prev INTEGER NOT NULL
            );
        """)

    def close(self):
        self.db.close()

    @contextmanager
    def _transaction(self):
        # HTTP 线程与轮询线程共用账本。跨进程也要先锁定，再核对资金与请求编号。
        with self._lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield self.db

    def codes(self):
        with self._lock:
            return [row[0] for row in self.db.execute("""
                SELECT code FROM orders WHERE status IN ('pending', 'filled')
                GROUP BY code HAVING SUM(CASE WHEN status='pending' THEN 1
                    WHEN side='buy' THEN qty ELSE -qty END)>0 ORDER BY code
            """)]

    def _order(self, order_id):
        row = self.db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            raise ValueError("订单不存在")
        return _public_order(row)

    def _balances(self, now):
        lots, cash, reserved = defaultdict(_Lot), INITIAL, 0
        day = now.date().isoformat()
        for r in self.db.execute("""
                SELECT * FROM orders WHERE status IN ('filled', 'pending')
                ORDER BY updated_at,id"""):
            lot = lots[r["code"]]
            lot.name = r["name"]
            n = r["qty"]
            if r["status"] == "pending":
                reserved += r["reserve"]
                if r["side"] == "sell":
                    lot.reserved += n
                continue
            buy = r["side"] == "buy"
            flow = (-n if buy else n) * r["price"] - r["fee"]
            cash += flow
            if buy:
                lot.cost -= flow
                lot.qty += n
            else:
                lot.cost -= (lot.cost * n + lot.qty // 2) // lot.qty
                lot.qty -= n
            if r["updated_at"][:10] == day:
                lot.flow += flow
                lot.bought += n if buy else 0
                lot.sold += 0 if buy else n
        return lots, cash, reserved

    def _remember(self, code, mark):
        self.db.execute("""
            INSERT INTO marks(code,asof,price,prev) VALUES(?,?,?,?)
            ON CONFLICT(code) DO UPDATE SET asof=excluded.asof,
                price=excluded.price, prev=excluded.prev
            WHERE excluded.asof > marks.asof
               OR (excluded.asof = marks.asof AND
                   (excluded.price != marks.price OR excluded.prev != marks.prev))
        """, (code, mark["asof"], mark["price"], mark["prev"]))

    def _attempt(self, order, quotes, now, immediate=False):
        code, qty = order["code"], order["qty"]
        q = quotes.get(code)
        mark = _mark(q, code, now)
        # 即时委托可使用当前获取的有效快照，排队委托须使用提交后的新报价。
        reason = _wait_reason(q, mark, now, "" if immediate else order["created_at"])
        if not reason and self.db.execute(
                "SELECT 1 FROM marks WHERE code=? AND asof>?", (code, mark["asof"])).fetchone():
            reason = "行情时间倒退，等待更新"
        if reason:
            if reason != order["reason"]:
                self.db.execute("UPDATE orders SET reason=?,updated_at=? WHERE id=?",
                                (reason, _stamp(now), order["id"]))
            return self._order(order["id"])
        lots, cash, _ = self._balances(now)
        gross = mark["price"] * qty
        fee = _fee(gross)
        lot = lots[code]
        if order["side"] == "buy" and gross + fee > cash:
            reason = "成交时现金不足，订单已拒绝"
        if order["side"] == "sell" and qty > lot.qty - lot.bought:
            reason = "成交时可卖数量不足，订单已拒绝"
        if reason:
            self.db.execute("""
                UPDATE orders SET status='rejected',reason=?,updated_at=? WHERE id=?
            """, (reason, _stamp(now), order["id"]))
        else:
            self._remember(code, mark)
            self.db.execute("""
                UPDATE orders SET status='filled',reason=?,updated_at=?,price=?,fee=?,
                    quote_asof=?,source=? WHERE id=?
            """, ("按有效快照价整笔模拟成交", _stamp(now), mark["price"], fee,
                  mark["asof"], q.get("source", ""), order["id"]))
        return self._order(order["id"])

    def submit(self, code, side, qty, quotes, now, request_id):
        if not isinstance(code, str) or not CODES.fullmatch(code):
            raise ValueError("仅支持沪深主板普通 A 股的六位代码")
        if side not in ("buy", "sell"):
            raise ValueError("请选择买入或卖出")
        if type(qty) is not int or qty <= 0 or qty % 100 or qty > 1_000_000:
            raise ValueError("模拟委托须为 100 股的整数倍，最多 100 万股")
        if not isinstance(request_id, str) or not 1 <= len(request_id.strip()) <= 128:
            raise ValueError("缺少有效的委托请求编号")
        with self._transaction() as db:
            old = db.execute("SELECT * FROM orders WHERE request_id=?", (request_id,)).fetchone()
            if old is not None:
                if (old["code"], old["side"], old["qty"]) != (code, side, qty):
                    raise ValueError("请求编号已被其他委托使用")
                return _public_order(old)
            q = quotes.get(code)
            mark = _mark(q, code, now)
            if not mark or not q.get("name"):
                raise ValueError("缺少有效参考报价，无法估算委托金额")
            name = q["name"]
            if _special(name):
                raise ValueError("暂不支持特殊状态或上市初期的股票")
            lots, cash, reserved = self._balances(now)
            reserve = 0
            if side == "buy":
                gross = qty * mark["price"]
                reserve = gross + _fee(gross)
                if reserve > cash - reserved:
                    raise ValueError("可用现金不足，已计入待成交买单和模拟费用")
            else:
                lot = lots[code]
                locked = lot.bought if now.time() < time(14, 57) else 0
                if qty > lot.qty - locked - lot.reserved:
                    raise ValueError("可卖数量不足，普通 A 股当日买入次日才可卖出，待卖订单占用可卖股数")
            stamp = _stamp(now)
            oid = db.execute("""
                INSERT INTO orders(request_id,code,name,side,qty,status,reason,created_at,
                                   updated_at,reserve) VALUES(?,?,?,?,?,'pending','',?,?,?)
            """, (request_id, code, name, side, qty, stamp, stamp, reserve)).lastrowid
            return self._attempt(self._order(oid), quotes, now, immediate=True)

    def cancel(self, order_id, now):
        if type(order_id) is not int or not 0 < order_id < 2**63:
            raise ValueError("订单不存在")
        with self._transaction() as db:
            order = self._order(order_id)
            if order["status"] == "cancelled":
                return order
            if order["status"] != "pending":
                raise ValueError("只有待成交订单可以撤销")
            db.execute("""
                UPDATE orders SET status='cancelled',reason='已撤销',updated_at=? WHERE id=?
            """, (_stamp(now), order_id))
            return self._order(order_id)

    def process(self, quotes, now):
        with self._transaction() as db:
            pending = db.execute("SELECT * FROM orders WHERE status='pending' ORDER BY id").fetchall()
            result = [self._attempt(order, quotes, now) for order in pending]
            return [o for o in result if o["status"] != "pending"]

    def snapshot(self, quotes, now):
        with self._transaction() as db:
            lots, cash, reserved = self._balances(now)
            positions, asofs = [], []
            value = daily = 0
            stale = False
            for code, lot in sorted(lots.items()):
                if not (lot.qty or lot.sold):
                    continue
                mark = _mark(quotes.get(code), code, now)
                if mark:
                    self._remember(code, mark)
                ref = db.execute("SELECT * FROM marks WHERE code=?", (code,)).fetchone()
                dt = datetime.fromisoformat(ref["asof"])
                old = not mark or dt > now or (now - dt).total_seconds() > FRESH_SECONDS
                amount = lot.qty * ref["price"]
                # 现金流包括当天已平仓部分；只有今天的快照才能提供今天的昨收。
                previous_qty = lot.qty - lot.bought + lot.sold
                previous_price = ref["prev"] if dt.date() == now.date() else ref["price"]
                change = amount + lot.flow - previous_qty * previous_price
                daily += change
                value += amount
                if not lot.qty:
                    continue
                stale |= old
                asofs.append(ref["asof"])
                positions.append(dict(
                    code=code, name=lot.name, qty=lot.qty,
                    available=max(0, lot.qty - lot.bought - lot.reserved),
                    cost=round(lot.cost / lot.qty / 100, 4), price=ref["price"] / 100,
                    market_value=amount / 100, pnl=(amount - lot.cost) / 100,
                    pnl_pct=round((amount / lot.cost - 1) * 100, 4),
                    daily_pnl=change / 100, asof=ref["asof"], stale=old))
            total = cash + value
            orders = [_public_order(r) for r in db.execute("SELECT * FROM orders ORDER BY id DESC")]
            fills = sorted((o for o in orders if o["status"] == "filled"),
                           key=lambda o: o["updated_at"], reverse=True)
            return dict(
                initial=INITIAL / 100, cash=cash / 100, available_cash=max(0, cash - reserved) / 100,
                total=total / 100, market_value=value / 100, daily_pnl=daily / 100,
                pnl=(total - INITIAL) / 100, return_pct=round((total / INITIAL - 1) * 100, 4),
                weight_pct=round(value / total * 100, 4) if total else 0,
                asof=min(asofs, default=_stamp(now)), stale=stale,
                positions=positions, orders=orders, fills=fills)
