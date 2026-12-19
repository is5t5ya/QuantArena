from datetime import date, timedelta
from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from lab import ledger
from lab.universe import STOCKS, ALL

HAS_ARRAY = find_spec("numpy") is not None
if HAS_ARRAY:
    import numpy as np
    from lab import evidence, committee


class CashTests(unittest.TestCase):
    def test_delayed_proceeds_and_reentry(self):
        b = ledger.fresh()
        px = {"AAPL": 10000, "NVDA": 10000}
        def trade(day, target):
            fills = ledger.execute(b, day, target, px, {})
            ledger.mark(b, px)
            return fills
        trade("2024-05-22", {"AAPL": 1000})
        self.assertEqual(b["held"]["AAPL"], 999)
        self.assertEqual(b["fees"], 4995)
        self.assertEqual(trade("2024-05-23", {"NVDA": 800})[-1]["filled"], 0)
        self.assertEqual(b["pending"][0]["due"], "2024-05-28")
        trade("2024-05-24", {"NVDA": 800})
        self.assertFalse(b["held"])
        trade("2024-05-28", {"NVDA": 800})
        self.assertEqual(b["held"]["NVDA"], 800)
        self.assertEqual(ledger.due("2024-05-28"), "2024-05-29")
        self.assertEqual(ledger.due("2024-10-11"), "2024-10-15")
        self.assertEqual(ledger.due("2026-12-18"), "2026-12-21")
        with self.assertRaises(ValueError):
            trade("2024-05-28", {})

    def test_split_on_execution_day_and_cancel(self):
        b = ledger.fresh()
        ledger.execute(b, "2024-06-07", {"NVDA": 10}, {"NVDA": 120000}, {}, 0)
        ledger.mark(b, {"NVDA": 120000})
        original = b["value"]
        self.assertEqual([], ledger.execute(b, "2024-06-10", {"NVDA": 10}, {"NVDA": 12000}, {"NVDA": 10}))
        ledger.mark(b, {"NVDA": 12000})
        self.assertEqual((b["value"], b["held"]["NVDA"]), (original, 100))
        with self.assertRaises(ValueError):
            ledger.mark(b, {"NVDA": 12000})
        ledger.execute(b, "2024-06-11", {}, {}, {}, cancel=True)
        self.assertEqual(b["held"], {"NVDA": 100})

    def test_invalid_order_refused(self):
        for target in ({"OTHER": 1}, {"AAPL": -1}, {"AAPL": .1}, {"AAPL": 2}):
            book = ledger.fresh()
            with self.assertRaises(ValueError):
                ledger.execute(book, "2026-12-18", target, {}, {})
            self.assertEqual(book, ledger.fresh())


@unittest.skipUnless(HAS_ARRAY, "未安装 V2 数值依赖")
class EvidenceTests(unittest.TestCase):
    def test_time_and_revision(self):
        days = [(date(2025, 1, 1)+timedelta(days=i)).isoformat() for i in range(65)]
        rows = [
            dict(kind="income", day="2024-01-25", period="2023-12-31", value=100.),
            dict(kind="income", day="2025-01-25", period="2024-12-31", value=125.),
            dict(kind="income", day="2025-02-03", period="2024-12-31", value=80.),
            dict(kind="estimate", day="2025-01-01", period="2025-03-31", value=10.),
            dict(kind="estimate", day="2025-01-22", period="2025-03-31", value=8.),
            dict(kind="calendar", day="2025-01-25"),
        ]
        rows = [dict(**r, code="AAPL", source="fixture") for r in rows]
        splits = np.ones((len(days), len(ALL)))
        v, _ = evidence.align(days, rows, splits)
        self.assertEqual(v[24, 0, 1], 0.)
        self.assertEqual(v[25, 0, 0], .2)
        self.assertEqual(v[33, 0, 0], .2)
        self.assertEqual(v[34, 0, 0], -.2)
        self.assertEqual(v[21, 0, 3], 0.)
        self.assertEqual(v[22, 0, 2], -.2)
        self.assertEqual(v[24, 0, 4], 0.)
        self.assertEqual(v[25, 0, 4], 1.)
        self.assertEqual(v[-1, 0, 3], 0.)
        splits[15, 0] = 10
        self.assertEqual(evidence.align(days, rows, splits)[0][22, 0, 3], 0.)
        with self.assertRaises(ValueError):
            evidence.align(days, rows+[rows[-1]], splits)
        with self.assertRaises(ValueError):
            evidence.align(days, [dict(rows[-1], day="2025-05-01")], splits)

    def test_independent_votes_and_constraints(self):
        stocks = {k: dict(scores=dict(rich=25., lgb=20., xgb=15., blend=20.),
                          vol=2., trend=.2, income=None, revision=None) for k in STOCKS}
        stocks["AAPL"].update(income=-.2, revision=-.1)
        stocks["AAPL"]["scores"].update(lgb=-15., xgb=50.)
        ballots, reviews = committee.council(stocks)
        self.assertNotIn("AAPL", ballots["lgb"])
        self.assertIn("AAPL", ballots["rich"])
        self.assertEqual(reviews["AAPL"]["factor"], 0.)
        self.assertEqual(ballots["fundamental"], [])
        note = dict(decisions=reviews, stocks=stocks, phase="高波动")
        close = {k: 10000 for k in STOCKS}
        target, reasons = committee.allocate("debate", note, {}, 10000000, close, 5, started=False)
        self.assertEqual(reasons["AAPL"], "质疑后否决")
        self.assertNotIn("AAPL", target)
        self.assertTrue(0 < len(target) <= 4)
        self.assertLessEqual(max(target.values()), 50)
        sectors = [committee.COMPANIES[k][1] for k in target]
        self.assertLessEqual(max(sectors.count(s) for s in set(sectors)), 2)
