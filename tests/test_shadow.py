"""候选账户只在临时文件夹中登记，行情均为合成样本。"""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_cycle import DAY, FRIDAY, MONDAY, FakeFeed, TESTS
from agent import bench
from agent.shadow import Shadow, version
from core.files import dump, load


class ShadowTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory(dir=TESTS)))
        self.shadow = Shadow(self.home)
        self.feed = f = FakeFeed()
        for rows in f.rows.values():
            d = date.fromisoformat(rows[0]["date"])
            while len(rows) < 186:
                d -= timedelta(days=1)
                if d.weekday() < 5:
                    rows.insert(0,dict(rows[0],date=d.isoformat()))
        self.archive(DAY)
        self.root = self.home/"runs"/"cn"/"frontier"
        self.evening = FRIDAY + timedelta(hours=1)

    def archive(self, day):
        dump(self.home/"data"/"snapshots"/(day+".json"),
             dict(daily=self.feed.rows,state=dict(quotes=self.feed.data)))

    def approve(self, key="buffer", **changes):
        item = dict(method=key,version=version(key),eligible=True,signal_day=DAY,
                    approved_at=self.evening.isoformat(" "))
        dump(self.root/"approved"/(key+".json"),dict(item,**changes))

    def test_after_close_reload_live_quotes_and_idempotent_restart(self):
        self.shadow.advance(DAY,self.feed.data,FRIDAY)
        self.assertEqual(self.shadow.view(),[])
        self.approve()
        self.assertEqual(self.shadow.view(),[])
        self.shadow.advance(DAY,self.feed.data,FRIDAY)
        self.assertEqual(self.shadow.view(),[])
        self.shadow.advance(DAY,self.feed.data,self.evening)
        first, = self.shadow.view()
        self.assertEqual(first["name"], bench.METHODS["buffer"])
        self.assertEqual(first["execute_on"], MONDAY.date().isoformat())
        self.assertEqual([r["id"] for r in first["forward"]], ["ridge","candidate"])
        self.assertTrue(all(r["total"]==100000 and r["pending"] and not r["fills"]
                            for r in first["forward"]))
        path = self.root/"shadow"/"buffer"/version("buffer")/DAY/"decision.json"
        frozen = load(path,None)
        self.feed.update(MONDAY)
        self.shadow.advance(DAY,{},MONDAY)
        self.assertEqual(self.shadow.view(),[first])
        self.shadow.advance(DAY,self.feed.data,MONDAY)
        live, = self.shadow.view()
        self.assertTrue(all(r["fills"]>0 and not r["pending"] for r in live["forward"]))
        restarted = Shadow(self.home)
        with patch.object(bench,"propose",side_effect=AssertionError("已冻结的目标不得重算")):
            restarted.advance(DAY,self.feed.data,MONDAY+timedelta(seconds=1))
        self.assertEqual(restarted.view(),[live])
        self.assertEqual(load(path,None),frozen)
        self.assertEqual(set(p.name for p in self.root.parent.iterdir()),{"frontier"})

    def test_stale_signal_day_cannot_activate_new_method_after_deadline(self):
        self.approve()
        self.shadow.advance(DAY,self.feed.data,self.evening)
        self.feed.update(MONDAY)
        self.approve("trend", approved_at=MONDAY.isoformat(" "))
        self.shadow.advance(DAY,self.feed.data,MONDAY)
        only, = self.shadow.view()
        self.assertEqual(only["method"], "buffer")
        self.assertFalse((self.root/"shadow"/"trend").exists())
        self.assertTrue(all(r["fills"] for r in only["forward"]))

    def test_approved_methods_only_and_fresh_books_per_version(self):
        with self.assertRaises(ValueError):
            version("../other")
        for changed in ({"eligible":1},{"method":"trend"},{"version":"wrong"},
                        {"signal_day":MONDAY.date().isoformat()},
                        {"approved_at":DAY+" 14:00:00"}):
            self.approve(**changed)
            self.shadow.advance(DAY,self.feed.data,self.evening)
            self.assertEqual(self.shadow.view(),[])
        self.assertFalse((self.root/"shadow").exists())
        self.approve()
        self.approve("trend")
        self.shadow.advance(DAY,self.feed.data,self.evening)
        self.assertEqual({r["method"] for r in self.shadow.view()},{"buffer","trend"})
        initial = version("buffer")
        with patch.dict(bench.METHODS, {"future":"将来方法"}):
            self.assertEqual(version("buffer"),initial)
        with patch.object(bench, "BENCH_VERSION", "test-new"):
            self.shadow.advance(DAY,self.feed.data,self.evening)
            self.assertEqual(self.shadow.view(),[])
            self.approve()
            self.shadow.advance(DAY,self.feed.data,self.evening)
            current, = self.shadow.view()
            self.assertNotEqual(current["version"],initial)
            self.assertEqual(len(list((self.root/"shadow").glob("*/*/books/*.sqlite3"))),6)

    def test_first_start_at_open_skips_old_plan_but_registers_next_day(self):
        self.approve()
        self.feed.update(MONDAY)
        self.shadow.advance(DAY,self.feed.data,MONDAY)
        self.assertEqual(self.shadow.view(),[])
        self.assertFalse((self.root/"shadow").exists())
        closing = MONDAY.replace(hour=16, minute=15)
        day = closing.date().isoformat()
        for rows in self.feed.rows.values():
            rows.append(dict(rows[-1],date=day))
        self.feed.update(closing)
        self.archive(day)
        self.shadow.advance(day,self.feed.data,closing)
        pair, = self.shadow.view()
        self.assertEqual((pair["signal_day"],pair["date"],pair["execute_on"]),
                         (DAY,day,"2026-12-15"))
        self.assertTrue(all(r["pending"] and not r["fills"] for r in pair["forward"]))

    def test_missing_execution_day_cannot_create_late_fills(self):
        self.approve()
        self.shadow.advance(DAY,self.feed.data,self.evening)
        tuesday = MONDAY+timedelta(days=1)
        self.feed.update(tuesday)
        self.shadow.advance(DAY,self.feed.data,tuesday)
        pair, = self.shadow.view()
        self.assertFalse(any(r["fills"] or r["pending"] for r in pair["forward"]))

    def test_bad_metadata_cannot_block_another_approved_pair(self):
        self.approve("trend")
        path = self.root/"approved"/"buffer.json"
        path.write_text("{",encoding="utf-8")
        with self.assertLogs(level="ERROR"):
            self.shadow.advance(DAY,self.feed.data,self.evening)
        pair, = self.shadow.view()
        self.assertEqual(pair["method"],"trend")
        self.approve("trend",eligible=False)
        path.write_text("{}",encoding="utf-8")
        self.shadow.advance(DAY,self.feed.data,self.evening)
        self.assertEqual(self.shadow.view(),[])
