"""合成日线和独立内存账户。校验时序、调仓约束和扣费后的回测统计。"""
import sys
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from agent.replay import NAMES, rebalance, replay
from core.book import Book

S, T = "600000", "000001"
FRI = datetime(2026, 12, 11, 10)
MON = datetime(2026, 12, 14, 10)


def quotes(at):
    return {c: dict(code=c, name="样本", price=10, open=10, prev=10, high=10, low=10,
                    asof=at.isoformat(" "), volume=10000, source="测试") for c in (S, T)}


def history(n=106):
    rows = []
    d = date(2024, 1, 2)
    while len(rows) < n:
        if d.weekday() < 5:
            rows.append(dict(date=d.isoformat(), open=10, high=10, low=10, close=10,
                             volume=20000, source="测试"))
        d += timedelta(days=1)
    return rows


def hold(hist, quotes, accounts, day):
    return [dict(code=c, targets=dict.fromkeys(NAMES, 100)) for c in hist]


class RebalanceTest(unittest.TestCase):
    def setUp(self):
        self.book = Book(":memory:")
        self.addCleanup(self.book.close)

    def test_rotate_after_t_plus_one_and_retry(self):
        first = rebalance(self.book, {S: 9000}, quotes(FRI), FRI, "first")
        self.assertEqual(first[0]["status"], "filled")
        self.assertEqual(first, rebalance(self.book, {S: 9000}, quotes(FRI), FRI, "first"))
        blocked = rebalance(self.book, {S: 0}, quotes(FRI), FRI, "reduce")
        self.assertIn("可卖数量", blocked[0]["reason"])
        # 先买必然缺现金，先卖则买卖两笔都可以完成。
        targets = {T: 9000, S: 0}
        rotated = rebalance(self.book, targets, quotes(MON), MON, "rotate")
        self.assertEqual([r["delta"] for r in rotated], [-9000, 9000])
        self.assertTrue(all(r["status"] == "filled" for r in rotated))
        self.assertEqual(rotated, rebalance(self.book, targets, quotes(MON), MON, "rotate"))
        conflict = rebalance(self.book, {T: 100}, quotes(MON), MON, "rotate")
        self.assertIn("不一致", conflict[0]["reason"])
        self.assertEqual(len(self.book.snapshot({}, MON)["fills"]), 3)

    def test_rejection_reasons(self):
        cases = [
            (10000, quotes(FRI), "现金不足"),
            (50, quotes(FRI), "100 股"),
            (100, {}, "无可用报价"),
            (100, {S: dict(quotes(FRI)[S], volume=0)}, "无成交量"),
            (100, {S: dict(quotes(FRI)[S], name="ST样本")}, "特殊状态"),
        ]
        for qty, feed, cause in cases:
            with self.subTest(cause=cause):
                row, = rebalance(self.book, {S: qty}, feed, FRI, cause)
                self.assertEqual((row["status"], row["order_id"]), ("rejected", None))
                self.assertIn(cause, row["reason"])

    def test_cancel_yesterday_before_reserving_cash(self):
        close = FRI.replace(hour=15)
        row, = rebalance(self.book, {S: 9000}, quotes(close), close, "fri")
        self.assertEqual(row["status"], "pending")
        retry, = rebalance(self.book, {S: 9000}, quotes(close), close, "fri")
        self.assertEqual(retry, row)
        new, = rebalance(self.book, {T: 9000}, quotes(MON), MON, "mon")
        self.assertEqual(new["status"], "filled")
        orders = self.book.snapshot({}, MON)["orders"]
        self.assertEqual([o["status"] for o in orders], ["filled", "cancelled"])


class ReplayTest(unittest.TestCase):
    def test_next_open_mark_fees_initial_drawdown_and_final_plan(self):
        rows = history()
        rows[102].update(close=9.5, low=9.5)
        rows[103].update(open=10.1, high=10.1)
        days = [r["date"] for r in rows]
        seen, opening_quotes = [], []
        submit = Book.submit

        def capture(book, code, side, qty, feed, at, request_id):
            opening_quotes.append(feed[code])
            return submit(book, code, side, qty, feed, at, request_id)

        def decide(hist, feed, accounts, day):
            self.assertEqual(set(accounts), set(NAMES))
            self.assertEqual(hist[S], rows[:days.index(day) + 1])
            self.assertEqual(feed[S]["asof"], day + " 15:00:00")
            seen.append(day)
            targets = dict.fromkeys(NAMES, 0)
            targets["ridge"] = 1000 if day in (days[101], days[-1]) else 0
            return [dict(code=S, targets=targets, evidence=day)]

        with patch.object(Book, "submit", capture):
            r = replay({S: rows}, {S: "样本"}, days[-1], decide)
        self.assertEqual(seen, days[101:])
        self.assertEqual((r["initial"], r["start"], r["days"]), (100000, days[101], 4))
        self.assertEqual(r["items"][0]["evidence"], days[-1])
        self.assertEqual(r["items"][0]["targets"]["ridge"], 1000)
        self.assertEqual(r["accounts"]["ridge"]["positions"], [])
        self.assertEqual([q["asof"] for q in opening_quotes],
                         [d + " 09:30:00" for d in days[102:104]])
        self.assertEqual([q["prev"] for q in opening_quotes], [10, 9.5])
        for q in opening_quotes:
            self.assertEqual((q["open"], q["high"], q["low"], q["volume"]),
                             (q["price"], q["price"], q["price"], 1))
        ridge, *others = r["strategies"]
        self.assertEqual((ridge["total"], ridge["trades"], ridge["fees"]), (100089.95, 2, 10.05))
        self.assertEqual([p["value"] for p in ridge["curve"]], [0, -.505, .09, .09, .09])
        self.assertEqual(ridge["max_drawdown_pct"], .505)
        self.assertTrue(all(a["trades"] == 0 and a["total"] == 100000 for a in others))

    def test_missing_or_suspended_no_delayed_fill(self):
        rows = history(104)
        for missing in (True, False):
            with self.subTest(missing=missing):
                other = history(104)
                if missing:
                    other.pop(102)
                else:
                    other[102]["opening"] = dict(asof=other[102]["date"]+" 09:25:00", tradable=False)
                    other[102]["volume"] = 0
                r = replay({S: other, T: rows}, {}, rows[-1]["date"], hold)
                self.assertEqual(r["days"], 2)
                for a in r["strategies"]:
                    self.assertEqual((a["skipped"], a["trades"]), (1, 1))
                    fill, = r["accounts"][a["id"]]["fills"]
                    self.assertEqual((fill["code"], fill["created_at"][:10]), (T, rows[102]["date"]))

    def test_open_is_independent_of_daily_totals_and_last_known_name(self):
        rows = history(103)
        day = rows[-1]["date"]
        reference = replay({S: rows}, {S: "样本"}, day, hold)
        expected = reference["accounts"]["ridge"]["fills"]
        self.assertEqual(len(expected), 1)
        for volume, name in ((0, "样本"), (20000, "ST样本"), (500000, "退市样本")):
            with self.subTest(volume=volume, name=name):
                bars = rows[:-1] + [dict(rows[-1], volume=volume, close=9.5, low=9, high=11)]
                trial = replay({S: bars}, {S: name}, day, hold)
                self.assertEqual(trial["accounts"]["ridge"]["fills"], expected)

    def test_only_same_day_status_known_at_open_can_block_a_fill(self):
        rows = history(103)
        day = rows[-1]["date"]
        cases = [
            (dict(asof=day+" 09:30:00", name="ST样本"), 0),
            (dict(asof=day+" 09:29:00", tradable=False), 0),
            (dict(asof=day+" 09:30:01", tradable=False), 1),
            (dict(asof=day, tradable=False), 1),
            (dict(asof=rows[-2]["date"]+" 09:30:00", name="ST样本"), 1),
        ]
        for status, trades in cases:
            with self.subTest(status=status):
                rows[-1]["opening"] = status
                result = replay({S: rows}, {}, day, hold)
                for s in result["strategies"]:
                    self.assertEqual((s["trades"], s["skipped"]), (trades, 1 - trades))

    def test_limit_open_cancelled_even_when_close_recovers(self):
        for limit in (9, 11):
            rows = history(103)
            rows[102].update(open=limit, low=min(limit, 10), high=max(limit, 10))
            r = replay({S: rows}, {}, rows[-1]["date"], hold)
            for a in r["accounts"].values():
                order, = a["orders"]
                self.assertEqual(order["status"], "cancelled")
                self.assertEqual(order["updated_at"], rows[-1]["date"] + " 15:00:00")
                self.assertEqual(a["fills"], [])

    def test_history_cutoff_and_warmup(self):
        rows = history()
        with self.assertRaisesRegex(ValueError, "102"):
            replay({S: rows}, {}, rows[100]["date"], hold)
        r = replay({S: rows}, {}, rows[101]["date"], hold)
        self.assertEqual((r["days"], r["strategies"][0]["trades"]), (0, 0))
        cutoff = rows[103]["date"]
        expected = replay({S: rows[:104]}, {}, cutoff, hold)
        rows[-1] = dict(date=rows[-1]["date"])
        self.assertEqual(replay({S: rows[::-1]}, {}, cutoff, hold), expected)

    def test_full_window_all_eight(self):
        rows = history(480)
        r = replay({f"60000{i}": rows for i in range(8)}, {}, rows[-1]["date"], hold)
        self.assertEqual((r["start"], r["days"]), (rows[-61]["date"], 60))
        for a in r["strategies"]:
            self.assertEqual((len(a["curve"]), a["trades"], a["fees"]), (61, 8, 4))
