"""合成报价只进入测试专用的内存或临时数据库。"""
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from core.book import Book

FRI = datetime(2026, 12, 11, 10, 0)
MON = datetime(2026, 12, 14, 9, 31)
S = "600000"


def quote(t=FRI, price=10.0, prev=10.0, code=S, **overrides):
    row = dict(code=code, name="样本", price=price, prev=prev, open=price,
               high=price, low=price, volume=20000, amount=price * 20000,
               asof=t.isoformat(sep=" "), source="仅供单元测试")
    return {code: {**row, **overrides}}


class BookTest(unittest.TestCase):
    def setUp(self):
        self.b = Book(":memory:")
        self.addCleanup(self.b.close)

    def buy(self, now=FRI, qty=100, quotes=None, request_id="one"):
        return self.b.submit(S, "buy", qty, quote(now) if quotes is None else quotes, now, request_id)

    def test_empty_account(self):
        a = self.b.snapshot({}, FRI)
        self.assertEqual((a["initial"], a["cash"], a["total"]), (100000, 100000, 100000))
        self.assertEqual((a["daily_pnl"], a["pnl"], a["market_value"]), (0, 0, 0))
        self.assertEqual((a["positions"], a["orders"], a["fills"]), ([], [], []))

    def test_purchase_valuation_and_t_plus_one(self):
        first = self.buy()
        self.assertEqual((first["status"], first["price"], first["fee"]), ("filled", 10, .5))
        t = FRI + timedelta(minutes=1)
        a = self.b.snapshot(quote(t, 10.5), t)
        self.assertEqual((a["cash"], a["total"], a["daily_pnl"]), (98999.5, 100049.5, 49.5))
        self.assertEqual(a["positions"][0]["available"], 0)
        self.assertEqual(a["positions"][0]["cost"], 10.005)
        with self.assertRaisesRegex(ValueError, "可卖"):
            self.b.submit(S, "sell", 100, quote(t), t, "same-day")
        self.buy(MON, quotes=quote(MON, 10.7, 10.5), request_id="two")
        a = self.b.snapshot(quote(MON, 10.7, 10.5), MON)
        self.assertEqual(a["positions"][0]["qty"], 200)
        self.assertEqual(a["positions"][0]["available"], 100)
        self.assertEqual(a["positions"][0]["cost"], 10.3552)
        self.assertEqual(a["daily_pnl"], 19.46)
        later = MON + timedelta(minutes=1)
        self.b.submit(S, "sell", 100, quote(later, 10.6, 10.5), later, "sell-old")
        a = self.b.snapshot(quote(later, 10.6, 10.5), later)
        self.assertEqual(a["positions"][0]["available"], 0)
        self.assertEqual(a["daily_pnl"], -1.07)
        self.assertEqual(a["pnl"], 48.43)

    def test_flat_realized_profit_and_overnight_reset(self):
        self.buy()
        self.b.submit(S, "sell", 100, quote(MON, 10.6, 10.3), MON, "close")
        self.assertEqual(self.b.codes(), [])
        a = self.b.snapshot({}, MON)
        self.assertEqual(a["positions"], [])
        self.assertEqual(a["daily_pnl"], 29.47)
        self.assertEqual(a["pnl"], 58.97)
        self.assertEqual(self.b.snapshot({}, MON + timedelta(days=1))["daily_pnl"], 0)

    def test_pending_fill_only_next_fresh_quote_and_once(self):
        weekend = FRI + timedelta(days=1)
        o = self.buy(weekend, quotes=quote())
        self.assertEqual((o["status"], o["price"], o["reserve"]), ("pending", None, 1000.5))
        self.assertEqual(self.b.codes(), [S])
        self.assertEqual(self.b.snapshot({}, weekend)["available_cash"], 98999.5)
        self.assertEqual(self.b.process(quote(weekend), weekend), [])
        self.assertEqual(self.b.process(quote(), MON), [])
        self.assertEqual(self.b.process(quote(MON, 11), MON), [])
        self.assertEqual(self.b.process(quote(MON, volume=0), MON), [])
        self.assertEqual(self.b.process(quote(MON, name="*ST 样本"), MON), [])
        self.assertEqual(self.b.process(quote(MON, 10.6), MON)[0]["price"], 10.6)
        self.assertEqual(self.b.process(quote(MON, 10.6), MON), [])
        self.assertEqual(self.b.snapshot({}, MON)["total"], 99999.47)
        self.assertEqual(len(self.b.snapshot({}, MON)["fills"]), 1)

    def test_trading_windows(self):
        cases = [(9, 25, False), (9, 30, True), (11, 30, False), (12, 59, False),
                 (13, 0, True), (14, 57, False), (15, 5, False)]
        for i, (h, m, expected) in enumerate(cases):
            with self.subTest(h=h, m=m):
                o = self.buy(FRI.replace(hour=h, minute=m), request_id=str(i))
                self.assertEqual(o["status"], "filled" if expected else "pending")

    def test_stale_future_and_bad_market(self):
        self.assertEqual(self.buy(quotes=quote(FRI - timedelta(seconds=61)))["status"], "pending")
        self.assertEqual(self.b.process(quote(FRI - timedelta(seconds=1)), FRI), [])
        for q in (quote(FRI + timedelta(seconds=1)), quote(price=0), quote(price=float("nan")),
                  quote(name="ST样本"), quote(asof="other"), {}):
            with self.assertRaises(ValueError):
                self.buy(quotes=q, request_id="bad")
        self.assertEqual(self.b.process(quote(FRI, 9), FRI), [])
        self.assertEqual(self.b.process(quote(FRI, 10, low=0), FRI), [])
        self.assertEqual(len(self.b.snapshot({}, FRI)["orders"]), 1)

    def test_missing_quote_keeps_valuation(self):
        self.buy()
        t = FRI + timedelta(minutes=1)
        a = self.b.snapshot(quote(t, 10.5), t)
        b = self.b.snapshot({}, t)
        self.assertEqual(a["total"], b["total"])
        self.assertTrue(b["stale"])
        self.assertEqual(self.b.snapshot(quote(FRI), t)["total"], a["total"])
        self.assertEqual(self.b.snapshot({}, MON)["daily_pnl"], 0)

    def test_input_limits_and_cash(self):
        for qty in [None, 1, -100, 0, 101, 100.0, True, "100", 10000, 1000100]:
            with self.assertRaises(ValueError):
                self.buy(qty=qty)
        for code in ("688001", "300001", "SH600000", None):
            with self.assertRaises(ValueError):
                self.b.submit(code, "buy", 100, quote(), FRI, "one")
        with self.assertRaises(ValueError):
            self.b.submit(S, "sell", 100, quote(), FRI, "short")
        self.assertEqual(self.b.snapshot({}, FRI)["orders"], [])

    def test_cancel_duplicate_and_cash_reservation(self):
        sat = FRI + timedelta(days=1)
        o = self.buy(sat, 9900, quote())
        self.assertEqual(self.buy(sat, 9900, {}), o)
        with self.assertRaises(ValueError):
            self.buy(sat, 100, quote(), "two")
        self.assertEqual(self.b.cancel(o["id"], sat)["status"], "cancelled")
        self.assertEqual(self.b.cancel(o["id"], sat)["status"], "cancelled")
        self.assertEqual(self.b.codes(), [])
        self.assertEqual(self.b.snapshot({}, sat)["available_cash"], 100000)
        with self.assertRaises(ValueError):
            self.b.cancel(999, sat)
        with self.assertRaises(ValueError):
            self.buy(sat, 100, quote(), "one")
        self.buy(sat, 9900, quote(), "three")
        r = self.b.process(quote(MON, 10.7), MON)
        self.assertEqual(r[0]["status"], "rejected")
        self.assertEqual(self.b.snapshot({}, MON)["cash"], 100000)

    def test_sell_after_session_and_reservation(self):
        self.buy()
        t = FRI.replace(hour=17)
        a = self.b.submit(S, "sell", 100, quote(), t, "sell-next")
        self.assertEqual(a["status"], "pending")
        with self.assertRaises(ValueError):
            self.b.submit(S, "sell", 100, quote(), t, "sell-twice")
        self.assertEqual(self.b.snapshot({}, MON)["positions"][0]["available"], 0)
        self.assertEqual(self.b.process(quote(MON), MON)[0]["status"], "filled")
        self.assertEqual(self.b.snapshot({}, MON)["pnl"], -1)

    def test_repeat_and_concurrent_requests(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: self.buy(), range(12)))
        self.assertEqual({o["id"] for o in results}, {1})
        self.assertEqual(self.b.snapshot({}, FRI)["positions"][0]["qty"], 100)
        with self.assertRaises(ValueError):
            self.b.cancel(1, FRI)

    def test_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "trial.sqlite3"
            book = Book(path)
            order = book.submit(S, "buy", 100, quote(), FRI, "recover")
            book.close()
            book = Book(path)
            try:
                self.assertEqual(book.submit(S, "buy", 100, {}, MON, "recover"), order)
                snap = book.snapshot({}, MON)
                self.assertEqual(snap["total"], 99999.5)
                self.assertEqual(snap["fills"], [order])
            finally:
                book.close()

    def test_two_symbols_mixed_freshness(self):
        self.buy()
        other = "000001"
        self.b.submit(other, "buy", 200, quote(FRI, 20, 20, other), FRI, "second")
        a = self.b.snapshot(quote(MON, 20.1, 19.5, other), MON)
        self.assertEqual(self.b.codes(), [other, S])
        self.assertTrue(a["stale"])
        self.assertEqual(a["daily_pnl"], 120)
        self.assertEqual(a["market_value"], 5020)
        self.assertEqual(a["total"], 100017.5)
        self.assertEqual([p["stale"] for p in a["positions"]], [False, True])
        now = MON + timedelta(minutes=1)
        fresh = {**quote(now, 20.1, 19.5, other), **quote(now, 9.8, 10)}
        a = self.b.snapshot(fresh, now)
        self.assertFalse(a["stale"])
        self.assertEqual(a["daily_pnl"], 100)
        self.assertEqual(a["total"], 99997.5)


if __name__ == "__main__":
    unittest.main()
