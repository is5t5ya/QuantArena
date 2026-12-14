"""研究报告不接受未登记方法，不用过期信号下单。"""
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_cycle import FakeFeed, DAY, FRIDAY, MONDAY, TESTS
from agent import frontier
from agent.shadow import Shadow
from core.files import dump, load


class PublishingTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory(dir=TESTS)))
        feed = FakeFeed()
        dump(self.home/"data"/"snapshots"/(DAY+".json"),dict(daily=feed.rows,state=dict(quotes=feed.data)))
        self.study = dict(day=DAY,method="buffer",hypothesis="研究提案",adaptation="错误参数")
        self.approved = frontier.root(self.home)/"approved"/"buffer.json"

    def test_unregistered_or_unsupported(self):
        with self.assertRaises(ValueError):
            frontier.publish(self.home,dict(self.study,method="../../untrusted"),FRIDAY)
        r = frontier.publish(self.home,dict(self.study,method="defer"),FRIDAY)
        self.assertIsNone(r["evaluation"])
        self.assertEqual(r["status"],"defer")
        self.assertFalse(self.approved.exists())

    @patch("agent.frontier.bench.evaluate",return_value=dict(eligible=True,windows=[{}]))
    def test_repeated_study_reuses_inputs_and_does_not_replace_approval(self, evaluate):
        r = frontier.publish(self.home,self.study,FRIDAY)
        self.assertIn("0 bp",r["adaptation"])
        self.assertNotIn("错误参数",r["adaptation"])
        original = self.approved.read_bytes()
        again = frontier.publish(self.home,self.study,FRIDAY+timedelta(minutes=1))
        self.assertTrue(again["reused"])
        self.assertEqual(evaluate.call_count,1)
        self.assertEqual(self.approved.read_bytes(),original)
        self.assertFalse((self.approved.parent.parent/"shadow").exists())
        self.assertEqual(frontier.view(self.home,Shadow(self.home))["latest"],again)
        self.assertEqual(load(self.approved,None)["signal_day"],DAY)

    @patch("agent.frontier.bench.evaluate",return_value=dict(eligible=True,windows=[{}]))
    def test_research_does_not_register_after_open(self, _):
        r = frontier.publish(self.home,self.study,MONDAY)
        self.assertEqual(r["status"],"postponed")
        self.assertFalse(self.approved.exists())

    def test_short_history_no_approval(self):
        r = frontier.publish(self.home,self.study,FRIDAY)
        self.assertEqual(r["status"],"waiting")
        self.assertFalse(self.approved.exists())
