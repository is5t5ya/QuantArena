"""数据归档、分段指标与整组账户回放的离线验收。"""
from importlib.util import find_spec
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from core.files import dump, load
from lab import history, ledger
from lab.universe import ALL, STOCKS

HAS_ARRAY = find_spec("numpy") is not None
HAS_STATS = HAS_ARRAY and find_spec("scipy") is not None
if HAS_ARRAY:
    from lab import evidence, download
if HAS_STATS:
    import numpy as np
    from lab import evaluate, features, models
    from test_v2_models import fixture


class GuardTests(unittest.TestCase):
    def test_market_holidays(self):
        for day in ("2024-07-04", "2026-12-19"):
            with self.assertRaises(ValueError):
                ledger.due(day)

    def test_tampered_snapshot(self):
        with TemporaryDirectory() as td:
            home = Path(td)
            day = history.FIRST
            folder = home/"data/us-v2/prices"/day
            item = {"rows": [{"date": day}]}
            assets = {k: {"sha256": history.digest(item)} for k in ALL}
            dump(folder/"manifest.json", dict(end=day, sessions=1, assets=assets))
            for k in ALL:
                dump(folder/(k+".json"), item)
            self.assertEqual(history.read_panel(home, day)[0], [day])
            dump(folder/"QQQ.json", {"rows": []})
            with self.assertRaises(ValueError):
                history.read_panel(home, day)

    @unittest.skipUnless(HAS_ARRAY, "未安装 V2 数值依赖")
    def test_event_vintage_first_observation_and_file_integrity(self):
        with TemporaryDirectory() as td:
            home = Path(td)
            day = "2026-05-01"
            rows = [dict(kind="calendar", code="AAPL", day=day, source="synthetic")]
            a = evidence.freeze(home, day, rows, {"first": True})
            self.assertEqual(a, evidence.freeze(home, day, rows, {"second": True}))
            self.assertEqual(a, evidence.read_events(home, "2026-05-04"))
            with self.assertRaises(ValueError):
                evidence.freeze(home, day, [], {})
            with self.assertRaises(ValueError):
                evidence.read_events(home, "2026-04-30")
            file = home/"data/us-v2/events"/(day+".json")
            obj = load(file, {})
            obj["data"]["rows"][0]["day"] = "2026-04-30"
            dump(file, obj)
            with self.assertRaises(ValueError):
                evidence.read_events(home, day)
            with self.assertRaises(ValueError):
                download._file(None, "", file, "wrong-digest", 100)


@unittest.skipUnless(HAS_STATS, "未安装可选的科学计算依赖")
class ReplayTests(unittest.TestCase):
    def test_same_dates_and_mature_labels(self):
        _, panel = fixture(280)
        days = history.sessions("2026-12-18")[-280:]
        m = features.build(days, panel)
        signals = np.zeros((len(days), len(STOCKS), len(evidence.COLUMNS)))

        def fixed(xs, y, test):
            shape = test.shape[:2]
            return np.full(shape, 12.), np.full(shape, 15.)

        pred = models.forecast(m, signals, first=days[224], length=160, fit_trees=fixed)
        result, notes = evaluate.compare(m, signals, pred)
        self.assertEqual(len(result["days"]), 55)
        self.assertEqual(result["days"][0], days[225])
        self.assertEqual(notes[-1]["day"], days[-1])
        self.assertEqual(result["forecasts"]["last"], days[-3])
        self.assertEqual(result["forecasts"]["table"]["solo"]["all"]["samples"], 54*30)
        self.assertEqual(result["original"]["table"]["pool12"]["all"]["samples"], 54*12)
        self.assertIsNone(result["forecasts"]["table"]["lgb"]["all"]["ic"])
        self.assertEqual(result["results"]["equal"]["trades"], len(STOCKS))
        for key, row in result["results"].items():
            self.assertEqual(row["days"], 55)
            self.assertEqual(sum(row["groups"][p]["days"] for p in features.REGIMES), 55)
            self.assertAlmostEqual(row["path"][-1], row["net"], delta=.0001)
            self.assertEqual(result["sensitivity"]["0"][key]["fees"], 0)

    def test_block_sampling_shared_and_deterministic(self):
        left = evaluate.bootstrap(103, repeats=10)
        right = evaluate.bootstrap(103, repeats=10)
        self.assertEqual(left.shape, (10, 103))
        np.testing.assert_array_equal(left, right)
        self.assertTrue((np.diff(left[:, :21], axis=1) == 1).all())
        self.assertLess(left.max(), 103)
