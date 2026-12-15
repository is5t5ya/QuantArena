"""每日同一调研方法与美股收盘归档配对，禁止套用其他市场的结果。"""
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"code"))
from agent import us_study as study, us_research as research
from core.files import dump


class DailyStudy(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.q={"day":"2026-12-15","method":"buffer","evaluation":{"status":"eligible"}}
        self.wall=datetime(2026,12,15,4,30)
        self.path=self.home/"runs"/"us"/research.VERSION/"history"/"2026-12-14.json"
        self.record=dict(version=research.VERSION,end="2026-12-14",start="2025-12-31",days=240,sha256="example",
                         metrics={k:dict(net_pct=1,drawdown_pct=3,trades=7,costs=22) for k in research.HISTORY})

    def test_missing_archive_then_recorded_only_once(self):
        r=study.record(self.home,self.q,self.wall)
        self.assertEqual(r["status"],"waiting")
        dump(self.path,self.record)
        r=study.record(self.home,self.q,self.wall)
        self.assertEqual(r["status"],"recorded")
        self.assertEqual(set(r["metrics"]),{"SPY","QQQ","equal","ridge","buffer"})
        self.assertNotIn("evaluation",r)
        self.assertIn("持仓缓冲",chr(10).join(study.lines(r)))
        self.assertEqual(r,study.record(self.home,self.q,self.wall))
        self.assertRaises(ValueError,study.record,self.home,dict(self.q,method="trend"),self.wall)
        self.assertFalse((self.home/"runs"/"cn").exists())

    def test_no_wrong_date_or_unregistered_version(self):
        dump(self.path,self.record)
        after=datetime(2026,12,15,16,23)
        r=study.record(self.home,self.q,after)
        self.assertEqual(r["status"],"waiting")
        self.assertNotIn("metrics",r)
        q=dict(self.q,method="unregistered")
        self.assertEqual(study.record(self.home,q,self.wall)["status"],"defer")
        dump(self.path,dict(self.record,version="wrong"))
        self.assertRaises(ValueError,study.record,self.home,self.q,self.wall)
