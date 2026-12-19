"""观察账本使用合成数据，不读取本机行情。"""
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from core.files import dump, load
from lab.universe import ALL, STOCKS

READY = find_spec("numpy") is not None and find_spec("tzdata") is not None
if READY:
    import numpy as np
    from lab import ledger, committee, forward, models


@unittest.skipUnless(READY, "前瞻测试需 V2 环境和时区库")
class Forward(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.at = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
        self.day = "2026-12-18"
        self.sentinel = self.home/"runs/us/us-v1/ledger.json"
        dump(self.sentinel, {"revision": 99})
        self.snapshot = self.home/"runs/us/us-v2/forward.json"

    @staticmethod
    def fixture(days):
        shape = len(days), len(ALL)
        market = SimpleNamespace(days=days, opening=np.full(shape, 100.),
                                 closing=np.full(shape, 100.), splits=np.ones(shape))
        stocks = {k: dict(scores=dict.fromkeys(models.NAMES, 20.), trend=.1, income=None,
                          revision=None, vol=1.) for k in STOCKS}
        ballots, decisions = committee.council(stocks)
        note = dict(day=days[-1], phase="上涨", stocks=stocks, ballots=ballots, decisions=decisions)
        return market, note

    def test_write_once_and_no_retroactive_plans(self):
        market, note = self.fixture([self.day])
        first = forward.observe(self.home, market, note, "a", self.at, [self.at.isoformat()])
        self.assertEqual(first["days"], 0)
        self.assertEqual(first["plan"]["execute_on"], "2026-12-21")
        self.assertEqual(len(first["plan"]["targets"]["equal"]), 30)
        saved = self.snapshot.read_bytes()
        self.assertEqual(first, forward.observe(self.home, market, note, "a", self.at, []))
        self.assertEqual(saved, self.snapshot.read_bytes())
        with self.assertRaises(ValueError):
            forward.observe(self.home, market, note, "b", self.at, [])
        market, note = self.fixture([self.day, "2026-12-21", "2026-12-22"])
        market.closing[1:] = 105.
        now = datetime(2026, 12, 22, 22, 0, tzinfo=timezone.utc)
        result = forward.observe(self.home, market, note, "b", now, [self.at.isoformat()])
        self.assertEqual(result["days"], 2)
        self.assertIsNone(result["last"]["signal"])
        self.assertFalse(result["last"]["fills"]["debate"])
        self.assertEqual(result["books"]["debate"]["trades"], 4)
        self.assertEqual(load(self.sentinel, {}), {"revision": 99})
        state = load(self.snapshot, {})
        state["state"]["books"]["debate"]["cash"] += 1
        dump(self.snapshot, state)
        with self.assertRaises(ValueError):
            forward.observe(self.home, market, note, "b", now, [])

    def test_late_and_future_data_rejected(self):
        market, note = self.fixture([self.day])
        late = datetime(2026, 12, 21, 14, 30, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            forward.observe(self.home, market, note, "id", late, [])
        with self.assertRaises(ValueError):
            forward.observe(self.home, market, note, "id", self.at, [late.isoformat()])
        self.assertFalse(self.snapshot.exists())

    def test_equal_weight_includes_expensive_stocks(self):
        prices = dict.fromkeys(STOCKS, 10000)
        prices.update(GOOGL=297800, AMZN=333300)
        qty = committee.equal_lots(STOCKS, ledger.START, prices)
        self.assertEqual(min(qty.values()), 1)
        self.assertLessEqual(sum(qty[k]*prices[k] for k in STOCKS), ledger.START*.8)
        with self.assertRaises(ValueError):
            committee.equal_lots(STOCKS, 1000, prices)
