"""前推时点、市场状态、原量价基线和真实树模型。"""
from datetime import date, timedelta
from importlib.util import find_spec
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from agent import planner
from lab.universe import ALL, STOCKS

HAS_ARRAY = find_spec("numpy") is not None
HAS_TREES = find_spec("lightgbm") is not None and find_spec("xgboost") is not None
if HAS_ARRAY:
    import numpy as np
    from lab import features, models


def fixture(size=245):
    days = [(date(2020, 1, 1)+timedelta(days=i)).isoformat() for i in range(size)]
    panel = {}
    for j, k in enumerate(ALL):
        panel[k] = [dict(date=d, close=90+j+i*.02+math.sin((i+j)/4),
                         open=90+j+i*.02+math.cos((i-j)/5), volume=10000+i*(j+1),
                         ex=False, split=1.) for i, d in enumerate(days)]
    return days, panel


@unittest.skipUnless(HAS_ARRAY, "V2 的数值依赖未安装")
class ForecastTests(unittest.TestCase):
    def test_states(self):
        for price, short, vol, expected in [(105., 102., .01, "上涨"), (95., 98., .011, "下跌"),
                                             (95., 102., .011, "震荡"), (105., 102., .02, "高波动")]:
            self.assertEqual(features.state(price, short, 100., vol), expected)

    def test_baseline_and_labels(self):
        days, panel = fixture()
        m = features.build(days, panel)
        t = 224
        train = models.window(t, 160)
        self.assertEqual((train.start, train.stop-1), (t-161, t-2))
        result = models.ridge(m.base[train], m.target[train], m.base[t:t+1], pooled=False)
        for j, k in enumerate(STOCKS[:3]):
            ref = planner.score(panel[k][:t+1])
            self.assertAlmostEqual(round(float(result[0, j]), 2), ref["score_bp"])
        self.assertTrue(np.isnan(m.target[-2:]).all())

    def test_split_neutral(self):
        days, panel = fixture()
        before = features.build(days, panel)
        for r in panel["AAPL"][218:]:
            r["open"] /= 4
            r["close"] /= 4
            r["volume"] *= 4
        panel["AAPL"][218]["split"] = 4.
        after = features.build(days, panel)
        np.testing.assert_allclose(before.target, after.target)
        np.testing.assert_allclose(before.base[:, :, :5], after.base[:, :, :5])
        self.assertEqual(after.context[218, 0, -1], 1.)

    @unittest.skipUnless(HAS_TREES, "未安装可选树模型")
    def test_future_changes_cannot_rewrite_a_signal(self):
        days, panel = fixture(231)
        t = 224
        evidence = np.zeros((len(days), len(STOCKS), 2))

        def run():
            market = features.build(days, panel)
            return models.forecast(market, evidence, first=days[203], length=160)

        a = run()
        for k in ALL:
            for row in panel[k][t+1:]:
                row["open"] *= .6
                row["close"] *= 1.3
                row["volume"] *= 2
        evidence[t+1:] = 99.
        b = run()
        self.assertEqual(a.folds[1]["label_end"], days[t])
        for method in models.NAMES:
            with self.subTest(method=method):
                np.testing.assert_array_equal(a.scores[method][:22], b.scores[method][:22])
        self.assertFalse(np.array_equal(a.scores["pool"], b.scores["pool"]))
