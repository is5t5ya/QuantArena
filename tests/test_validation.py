"""合成日线校验训练截止点、滚动预测、误差分母及挑战组合。"""
from copy import deepcopy
from datetime import date, timedelta
import json
from math import sqrt
from pathlib import Path
from statistics import fmean
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from agent import planner
from agent.validation import CHALLENGER, challenger_plan, validate

C = planner.POOL[0]


def series(n=190, rate=None):
    rows, price = [], 10
    day = date(2024, 1, 1)
    while len(rows) < n:
        i = len(rows)
        if day.weekday() < 5:
            move = (i % 11 - 5) / 400 if rate is None else rate
            price *= 1 + move
            rows.append(dict(date=day.isoformat(), open=price, close=price,
                             volume=5000 + i % 7 * 100))
        day += timedelta(days=1)
    return rows


def quote(code, rows):
    return dict(code=code, name="样本", asof=rows[-1]["date"]+" 15:00:00", price=rows[-1]["close"])


class ValidationTests(unittest.TestCase):
    def test_paired_errors_match_separate_walk_forward_predictions(self):
        bars = series()
        day = bars[-1]["date"]
        result = validate({C: bars}, day)
        self.assertEqual(result["status"], "ready")
        self.assertEqual((result["days"], result["count"], result["window"]), (7, 7, 160))
        self.assertEqual((result["start"], result["end"]), (bars[181]["date"], bars[-3]["date"]))
        self.assertEqual(sum(s["count"] for s in result["segments"]), 7)
        self.assertEqual(result["stocks"][0]["code"], C)
        self.assertEqual(result["stocks"][0]["ridge"], result["ridge"])
        self.assertEqual(result["stocks"][1]["count"], 0)
        ridge, challenger, mean = [], [], []
        for t in range(181, len(bars)-2):
            prefix = bars[:t+1]
            f = challenger_plan({C: prefix}, {C: quote(C, prefix)},
                                dict(total=100000, positions=[]), prefix[-1]["date"])
            score = planner.score(prefix)["score_bp"]
            shrunk = f["items"][0]["score_bp"]
            base = fmean(prefix[i]["open"]/prefix[i-1]["open"]-1 for i in range(t-159, t+1))
            self.assertAlmostEqual(shrunk, .25*score + .75*base*10000, delta=.0063)
            y = bars[t+2]["open"] / bars[t+1]["open"] - 1
            ridge.append((score / 10000 - y)**2)
            challenger.append((shrunk / 10000 - y)**2)
            mean.append((base - y)**2)
        for key, errors in (("ridge", ridge), ("challenger_metrics", challenger)):
            self.assertAlmostEqual(result[key]["oos_pct"], 100*(1-sum(errors)/sum(mean)), places=3)
            self.assertAlmostEqual(result[key]["rmse_bp"], 10000*sqrt(fmean(errors)), places=3)
        self.assertAlmostEqual(result["mean_rmse_bp"], 10000*sqrt(fmean(mean)), places=3)

    def test_cutoff_ignores_future_and_never_uses_unmatured_targets(self):
        bars = series(184)
        day = bars[-1]["date"]
        past = validate({C: bars}, day)
        self.assertEqual((past["days"], past["count"]), (1, 1))
        altered = deepcopy(bars)
        altered[-1]["open"] = altered[-2]["open"] * .97
        changed = validate({C: altered}, day)
        for key in ("ridge", "challenger_metrics"):
            self.assertEqual(past[key]["train_pct"], changed[key]["train_pct"])
            self.assertNotEqual(past[key]["rmse_bp"], changed[key]["rmse_bp"])
            self.assertEqual(past[key]["warning"], "")
            self.assertIn("训练内改善", changed[key]["warning"])
        altered = bars + [dict(date="2030-01-01", open=0, close=50, volume=1500)]
        self.assertEqual(past, validate({C: altered}, day))
        a = dict(total=100000, positions=[])
        q = {C: quote(C, bars)}
        self.assertEqual(challenger_plan({C: bars}, q, a, day),
                         challenger_plan({C: altered}, q, a, day))

    def test_no_labels_or_zero_denominator_never_implies_superiority(self):
        for n in (0, 183, 184):
            bars = series(n, rate=0)
            report = validate({C: bars}, "2026-01-01")
            json.dumps(report, allow_nan=False)
            self.assertEqual(report["status"], "ready" if n == 184 else "insufficient")
            for key in ("ridge", "challenger_metrics"):
                self.assertIsNone(report[key]["train_pct"])
                self.assertIsNone(report[key]["oos_pct"])
                self.assertTrue(report[key]["warning"])

    def test_bad_chronology_rejected(self):
        rows = series()
        with self.assertRaises(ValueError):
            validate({C: rows+[rows[-1]]}, rows[-1]["date"])

    def test_stock_counts_and_segments_follow_signal_dates(self):
        first, second = series(), series()
        second[-3]["volume"] = 0
        report = validate({C:first, planner.POOL[1]:second}, first[-1]["date"])
        self.assertEqual((report["days"], report["count"]), (7, 13))
        self.assertEqual([s["count"] for s in report["stocks"][:2]], [7, 6])
        segments = report["segments"]
        self.assertEqual(sum(s["count"] for s in segments), 13)
        self.assertTrue(all(a["end"] < b["start"] for a,b in zip(segments, segments[1:])))

    def test_complete_training_window_and_position_constraints(self):
        bars = series(182, rate=.003)
        day = bars[-1]["date"]
        hist = {c: bars for c in planner.POOL}
        quotes = {c: quote(c, bars) for c in planner.POOL}
        account = dict(total=100000, positions=[dict(code=c, qty=100) for c in planner.POOL[:3]])
        hist[C] = bars[1:]
        quotes[planner.POOL[1]]["asof"] = day+" 14:59:59"
        quotes[planner.POOL[2]]["price"] += 1
        saved = deepcopy((hist, quotes, account))
        plan = challenger_plan(hist, quotes, account, day)
        self.assertEqual((hist, quotes, account), saved)
        self.assertEqual(plan["version"], CHALLENGER)
        items = plan["items"]
        for item in items[:3]:
            self.assertIsNone(item["score_bp"])
            self.assertEqual((item["target"], item["delta"]), (100, 0))
        self.assertEqual(sum(i["target"] > 0 for i in items), 4)
        picked = items[3]
        self.assertEqual(picked["days"], 160)
        self.assertGreater(picked["target"], 0)
        self.assertEqual(picked["target"] % 100, 0)
        self.assertLessEqual(picked["target"] * picked["close"], 20000)
