"""无网络、无数值依赖的行情契约。"""
from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from lab import history
from lab.universe import ALL, STOCKS
from markets.us_symbols import POOL


def stamp(day):
    return int(datetime.fromisoformat(day + "T14:30:00+00:00").timestamp())


class Snapshot(unittest.TestCase):
    def setUp(self):
        self.days = ["2022-06-03", "2022-06-06"]
        self.quotes = dict(open=[101., 102.], high=[103., 106.], low=[99., 100.],
                           close=[100., 105.], volume=[10000, 14000])
        self.data = dict(meta=dict(symbol="AMZN", currency="USD", dataGranularity="1d",
                                   exchangeTimezoneName="America/New_York"),
                         indicators={"quote": [self.quotes]}, timestamp=list(map(stamp, self.days)),
                         events={"splits": {"a": dict(date=stamp(self.days[1]), numerator=20, denominator=1)}})
        self.raw = {"chart": {"result": [self.data]}}

    def test_shared_universe_and_dates(self):
        self.assertEqual(STOCKS[:12], POOL)
        self.assertEqual((len(STOCKS), len(set(ALL))), (30, 32))
        dates = history.sessions("2026-12-18")
        self.assertEqual((dates[0], dates[-1], len(dates)), ("2016-01-04", "2026-12-18", 2757))
        self.assertNotIn("2018-12-05", dates)
        self.assertNotIn("2025-01-09", dates)
        with self.assertRaises(ValueError):
            history.sessions("2026-12-19")

    def test_split_recovery(self):
        a, b = history.parse("AMZN", self.raw, self.days)
        self.assertEqual((a["close"], a["volume"], b["open"], b["split"]), (2000., 500, 102., 20.))

    def test_reject_bad_symbol_duplication_and_bad_prices(self):
        with self.assertRaises(ValueError):
            history.parse("AAPL", self.raw, self.days)
        with self.assertRaises(ValueError):
            history.parse("AMZN", self.raw, self.days[::-1])
        for value in (None, -1, float("nan"), 110.):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.quotes["close"][0] = value
                history.parse("AMZN", self.raw, self.days)

    def test_bad_split_and_unfinished_data(self):
        self.data["events"]["splits"]["a"]["numerator"] = 0
        with self.assertRaises(ValueError):
            history.parse("AMZN", self.raw, self.days)
        with patch.object(history, "latest", return_value=self.days[0]), self.assertRaises(ValueError):
            history.collect(Path("."), self.days[1])

    def test_clock_needs_zone(self):
        with self.assertRaises(ValueError):
            history.latest(datetime(2026, 12, 18, 18))
