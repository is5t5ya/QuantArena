"""用隔离日终档案核对两组前瞻账户、登记时钟和滚动结果。"""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_cycle import DAY, FRIDAY, MONDAY, FakeFeed, TESTS
from agent.trial import ModelTrial, paired_items, LABELS
from core.files import dump


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory(dir=TESTS)))
        self.trial = ModelTrial(self.home)
        self.feed = f = FakeFeed()
        for rows in f.rows.values():
            # 将训练窗口延长至足够生成挑战计划和几条成熟预测。
            day = date.fromisoformat(rows[0]["date"])
            while len(rows) < 186:
                day -= timedelta(days=1)
                if day.weekday() < 5:
                    rows.insert(0,dict(rows[0],date=day.isoformat()))
        dump(self.home/"data"/"snapshots"/(DAY+".json"), dict(daily=f.rows,state=dict(quotes=f.data)))
        self.path = self.trial.base/DAY/"decision.json"

    def test_same_training_floor_for_both_accounts(self):
        feed = FakeFeed()
        accounts = {k: dict(total=100000, positions=[]) for k in LABELS}
        rows = paired_items(feed.rows, feed.data, accounts, DAY)
        self.assertTrue(all(x["score_bp"] is None and x["challenger_bp"] is None for x in rows))
        self.assertTrue(all(not any(x["targets"].values()) for x in rows))

    def test_comparison_is_read_only_and_validation_does_not_order(self):
        self.assertIsNone(self.trial.view(DAY)["decision"])
        self.trial._build(DAY)
        result = self.trial.view(DAY)["metrics"]
        self.assertEqual((result["status"],result["days"]), ("ready",3))
        self.assertFalse(self.path.exists())
        self.assertFalse((self.trial.base/"books").exists())
        with patch("agent.trial.validate",side_effect=AssertionError()):
            self.trial.schedule(DAY)
            self.assertIsNone(self.trial.building)

    @patch.object(ModelTrial,"schedule",return_value=None)
    def test_paired_accounts_frozen_restart_and_expiry(self, _):
        self.trial.advance(DAY,self.feed.data,FRIDAY)
        frozen = self.path.read_bytes()
        before = self.trial.view(DAY,True)["decision"]
        self.assertEqual(len(before["forward"]),2)
        self.assertTrue(all(r["pending"] and not r["fills"] for r in before["forward"]))
        self.feed.update(MONDAY)
        self.trial.advance(DAY,{},MONDAY)
        self.assertTrue(all(not r["fills"] for r in self.trial.view(DAY)["decision"]["forward"]))
        self.trial.advance(DAY,self.feed.data,MONDAY)
        after = self.trial.view(DAY)["decision"]
        self.assertTrue(all(r["fills"] > 0 for r in after["forward"]))
        self.assertEqual(before,self.trial.view(DAY,True)["decision"])
        reboot = ModelTrial(self.home)
        reboot.advance(DAY,self.feed.data,MONDAY + timedelta(seconds=1))
        self.assertEqual(after,reboot.view(DAY)["decision"])
        self.assertEqual(frozen,self.path.read_bytes())
        self.assertFalse((self.home/"runs"/"cn"/"agent.sqlite3").exists())
        self.assertFalse((self.home/"runs"/"cn"/"arena").exists())

    @patch.object(ModelTrial,"schedule",return_value=None)
    def test_never_backfill_on_first_intraday_start(self, _):
        self.feed.update(MONDAY)
        self.trial.advance(DAY,self.feed.data,MONDAY)
        self.assertFalse(self.path.exists())
        self.assertIsNone(self.trial.view(DAY)["decision"])
