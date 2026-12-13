"""完整测试只用合成行情，跨日模拟、档案与工作台分别核账。"""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_cycle import FRIDAY, DAY, MONDAY, SYMBOL, FakeFeed, TESTS, service
from agent.arena import Arena
from agent.committee import decide, panel
from agent.replay import NAMES
from agent.research import report_path, research, root, review_archive
from core.files import dump, load


class CommitteeTests(unittest.TestCase):
    def test_one_large_day_can_lose_support(self):
        rows = [dict(close=10,volume=500) for _ in range(20)]+[dict(close=11,volume=10000)]
        estimate = dict(score_bp=12,volatility=2,drivers=[dict(name="单日涨跌",bp=5)])
        x = panel(rows,estimate)
        self.assertEqual((x["votes"],x["confirmed"]),(3,0))
        self.assertEqual([s["vote"] for s in x["signals"]],[1,1,1])
        self.assertIn("趋势",x["withdrawn"])

    def test_no_future_rows_and_no_mutation(self):
        f = FakeFeed()
        accounts = {k:dict(total=100000,positions=[]) for k in NAMES}
        original = deepcopy(f.rows)
        result = decide(f.rows,f.data,accounts,DAY)
        self.assertEqual(original,f.rows)
        for rows in f.rows.values():
            rows.append(dict(date="2026-12-14",open=1,close=1,volume=100000))
        self.assertEqual(decide(f.rows,f.data,accounts,DAY),result)
        for s in ("vote","debate"):
            self.assertLessEqual(sum(x["targets"][s]>0 for x in result),4)
            for x in result:
                self.assertEqual(x["targets"][s]%100,0)
                self.assertLessEqual(x["targets"][s]*x["close"],20000)
        f.data[SYMBOL]["asof"]="2026-12-14 15:00:00"
        for a in accounts.values():
            a["positions"]=[dict(code=SYMBOL,qty=100)]
        stale=decide(f.rows,f.data,accounts,DAY)[0]
        self.assertIsNone(stale["score_bp"])
        self.assertTrue(all(n==100 for n in stale["targets"].values()))


class ArenaTests(unittest.TestCase):
    def setUp(self):
        d = self.enterContext(TemporaryDirectory(dir=TESTS))
        self.home = Path(d)
        self.now = self.enterContext(patch.object(service,"now_cn",return_value=FRIDAY))
        self.f = FakeFeed()
        self.s = service.Service(self.home,self.f)
        for b in self.s.books.values():
            self.addCleanup(b.close)
        self.assertEqual(self.s.comparison()["status"],"empty")
        self.s.refresh()
        self.s.after_close()
        self.folder = root(d)/DAY
        self.report = research(d,DAY)

    def test_live_and_replay_are_independent_and_restart_safe(self):
        archived = self.s.archive/(DAY+".json")
        original = archived.read_bytes()
        accounts = self.s.state()["accounts"]
        self.assertEqual(self.report["days"],4)
        self.assertEqual(self.s.comparison(DAY)["forward"],[])
        self.assertFalse((self.folder/"decision.json").exists())
        a = self.s.arena
        a.advance(DAY,self.f.data,FRIDAY)
        self.assertEqual(self.s.state()["accounts"],accounts)
        initial = self.s.comparison(DAY)
        self.assertEqual(len(initial["forward"]),4)
        self.assertTrue(any(row["pending"]>0 for row in initial["forward"]))
        self.assertFalse(any(row["fills"] for row in initial["forward"]))
        self.f.update(MONDAY)
        a.advance(DAY,self.f.data,MONDAY)
        after = self.s.comparison()
        self.assertTrue(any(s["fills"] for s in after["forward"]))
        self.assertEqual(initial,self.s.comparison(DAY))
        restarted = Arena(self.home)
        restarted.advance(DAY,self.f.data,MONDAY+timedelta(seconds=2))
        self.assertEqual(after["forward"],restarted.view(DAY)["forward"])
        self.assertEqual(archived.read_bytes(),original)
        self.assertEqual(accounts,self.s.state()["accounts"])
        self.assertEqual(load(report_path(self.home, DAY), None), self.report)

    def test_legacy_replay_is_preserved_and_never_used_for_v2(self):
        legacy = self.folder/"history.json"
        dump(legacy, {"version": "arena-v1", "status": "outdated"})
        old = legacy.read_bytes()
        self.assertEqual(self.report["replay_version"], "v2")
        self.assertEqual(self.s.comparison(DAY)["replay_version"], "v2")
        self.assertEqual(research(self.home, DAY), self.report)
        self.assertEqual(legacy.read_bytes(), old)

    def test_intraday_first_start_never_backfills_a_trade(self):
        self.f.update(MONDAY)
        self.s.arena.advance(DAY,self.f.data,MONDAY)
        self.assertFalse((self.folder/"decision.json").exists())
        self.assertFalse(self.s.comparison()["forward"])

    def test_expired_plan_cannot_trade_after_restart(self):
        self.s.arena.advance(DAY,self.f.data,FRIDAY)
        decision = load(self.folder/"decision.json",None)
        self.assertEqual(decision["execute_on"],MONDAY.date().isoformat())
        tuesday = MONDAY + timedelta(days=1)
        self.f.update(tuesday)
        reboot = Arena(self.home)
        reboot.advance(DAY,self.f.data,tuesday)
        rows = reboot.view(DAY)["forward"]
        self.assertEqual(len(rows),4)
        self.assertFalse(any(r["pending"] or r["fills"] for r in rows))

    def test_no_fill_without_a_quote_and_no_new_plan_two_mornings_late(self):
        self.s.arena.advance(DAY,{},MONDAY+timedelta(days=1,hours=-1))
        self.assertFalse((self.folder/"decision.json").exists())
        self.s.arena.advance(DAY,self.f.data,FRIDAY)
        self.s.arena.advance(DAY,{},MONDAY)
        self.assertFalse(any(r["fills"] for r in self.s.comparison()["forward"]))
        self.f.update(MONDAY)
        self.s.arena.advance(DAY,self.f.data,MONDAY)
        self.assertTrue(any(r["fills"] for r in self.s.comparison()["forward"]))

    def test_review_opt_in_is_cached_and_does_not_order(self):
        with patch("agent.llm_review.review",return_value={"engine":"test","items":[]}) as call:
            a=review_archive(self.home,DAY)
            self.assertEqual(review_archive(self.home,DAY),a)
            call.assert_called_once()
            self.assertEqual(self.s.comparison()["llm"],a)
        self.assertFalse((self.folder/"decision.json").exists())
        self.assertEqual(load(report_path(self.home, DAY), None), self.report)

    def test_invalid_day_is_rejected(self):
        with self.assertRaises(ValueError):
            self.s.comparison("../../outside")
        with self.assertRaises(ValueError):
            self.s.arena.view("../not-an-archive")
