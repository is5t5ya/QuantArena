"""用合成行情和独立临时目录离线跑通计划、归档、撮合与回放。"""

import json
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "code"))
import service
from agent.planner import POOL, plan


FRIDAY = datetime(2026, 12, 11, 16, 30)
DAY = FRIDAY.date().isoformat()
MONDAY = datetime(2026, 12, 14, 9, 30)
SYMBOL = POOL[0]


def history(rate):
    # 只需略高于 102 根日线的训练下限。价格单调递增或递减以稳定触发买入和空仓。
    dates = []
    d = FRIDAY.date()
    while len(dates) < 106:
        if d.weekday() < 5:
            dates.append(d.isoformat())
        d -= timedelta(days=1)
    bars = []
    for i, day in enumerate(reversed(dates)):
        price = round(20 * (1 + rate) ** i, 2)
        bars.append(dict(date=day, open=price, close=price, high=price, low=price,
                         volume=10_000 + 100 * i, source="测试"))
    return bars


class FakeFeed:
    def __init__(self):
        self.rows = {c: history(.004 if i < 4 else -.002) for i, c in enumerate(POOL)}
        self.data = {}
        self.update(FRIDAY - timedelta(minutes=30))

    def update(self, time, offset=0):
        self.data = {}
        for c, rows in self.rows.items():
            last = rows[-1]
            price = round(last["close"] + offset, 2)
            prev = rows[-2]["close"] if time.date() == FRIDAY.date() else last["close"]
            self.data[c] = dict(code=c, name="样本" + c, price=price, prev=prev, open=price,
                                high=price, low=price, volume=last["volume"], amount=price * last["volume"],
                                asof=time.isoformat(" "), source="测试")

    def quotes(self, codes):
        return {c: self.data[c].copy() for c in codes if c in self.data}

    def daily(self, code, limit):
        return self.rows[code][-limit:]

    def intraday(self, code):
        q = self.data[code]
        return dict(date=q["asof"][:10], prev=q["prev"], source="测试",
                    points=[dict(time="15:00", price=q["price"], volume=q["volume"], avg=q["price"])])


class PlannerTest(unittest.TestCase):
    def test_ignores_all_later_bars(self):
        feed = FakeFeed()
        account = {"positions": [], "total": 100_000}
        before = plan(feed.rows, feed.data, account, DAY)
        for rows in feed.rows.values():
            rows.append(dict(date="2026-12-14", open=999, close=.01, volume=0))
        self.assertEqual(before, plan(feed.rows, feed.data, account, DAY))
        self.assertTrue(all(i["end"] == DAY for i in before["items"]))
        self.assertEqual([i["code"] for i in before["items"] if i["delta"]], list(POOL[:4]))

    def test_unusable_inputs_never_liquidate_an_existing_position(self):
        feed = FakeFeed()
        feed.data.pop(POOL[0])
        feed.data[POOL[1]]["asof"] = "2026-12-14 09:30:00"
        feed.rows[POOL[2]].pop()
        feed.rows[POOL[3]] = feed.rows[POOL[3]][-101:]
        feed.rows[POOL[4]][-1]["volume"] = 0
        feed.data[POOL[5]]["price"] += 1
        account = {"positions": [{"code": c, "qty": 100} for c in POOL[:6]], "total": 100_000}
        for item in plan(feed.rows, feed.data, account, DAY)["items"][:6]:
            with self.subTest(code=item["code"]):
                self.assertIsNone(item["score_bp"])
                self.assertEqual((item["target"], item["delta"]), (100, 0))

    def test_suspended_position_reserves_a_slot(self):
        feed = FakeFeed()
        feed.rows[POOL[-1]][-1]["volume"] = 0
        account = {"positions": [{"code": POOL[-1], "qty": 100}], "total": 100_000}
        items = plan(feed.rows, feed.data, account, DAY)["items"]
        self.assertEqual(items[-1]["target"], 100)
        self.assertEqual(sum(i["target"] > 0 for i in items), 4)
        self.assertEqual(sum(i["delta"] > 0 for i in items), 3)


class CycleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=TESTS, prefix="cycle-")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.feed = FakeFeed()
        self.clock = self.enterContext(patch.object(service, "now_cn", return_value=FRIDAY))
        self.s = self.open_service()

    def open_service(self):
        app = service.Service(self.home, feed=self.feed)
        for book in app.books.values():
            self.addCleanup(book.close)
        return app

    def close_market(self):
        self.s.refresh()
        self.s.after_close()
        self.assertEqual(self.s.dates(), [DAY])
        return self.s.state()["accounts"]["agent"]

    def tick(self, now, asof, offset=0):
        self.clock.return_value = now
        self.feed.update(asof, offset)
        self.s.refresh()
        return self.s.state()["accounts"]

    def test_archive_and_order_ids_survive_reruns_and_restart(self):
        agent = self.close_market()
        self.assertEqual(len(agent["orders"]), 4)
        self.assertTrue(all(o["status"] == "pending" for o in agent["orders"]))
        self.assertEqual(agent["positions"], [])
        self.assertEqual(agent["cash"], agent["initial"])
        self.assertLess(agent["available_cash"], agent["cash"])
        archive = self.s.archive / (DAY + ".json")
        original = archive.read_bytes()
        decision = self.s.runs / DAY / "decision.json"
        saved_plan = json.loads(decision.read_text(encoding="utf8"))
        self.assertEqual(self.s.state(DAY)["plan"], saved_plan)
        self.assertEqual({i["order_id"] for i in saved_plan["items"] if i["delta"]},
                         {o["id"] for o in agent["orders"]})
        self.s.after_close()
        restarted = self.open_service()
        restarted.refresh()
        restarted.after_close()
        self.assertEqual(archive.read_bytes(), original)
        self.assertEqual(restarted.state()["plan"], saved_plan)
        self.assertEqual(restarted.state()["accounts"]["agent"], agent)
        self.assertEqual(restarted.chart(SYMBOL, DAY)["daily"], self.feed.rows[SYMBOL])

    def test_no_archive_before_cutoff_or_with_incomplete_pool(self):
        self.clock.return_value = FRIDAY.replace(hour=15, minute=59)
        self.feed.update(self.clock.return_value)
        self.s.refresh()
        self.s.after_close()
        self.assertEqual(self.s.dates(), [])
        self.clock.return_value = FRIDAY
        bars = self.feed.rows[SYMBOL]
        self.feed.rows[SYMBOL] = bars[:-1]
        with self.assertLogs(level="WARNING"):
            self.s.after_close()
        self.assertEqual(self.s.dates(), [])
        self.assertEqual(self.s.state()["accounts"]["agent"]["orders"], [])
        self.feed.rows[SYMBOL] = bars
        self.close_market()

    def test_missing_quote_prevents_plan_until_restored(self):
        q = self.feed.data.pop(SYMBOL)
        self.s.refresh()
        self.s.after_close()
        self.assertFalse(self.s.dates())
        self.assertIsNone(self.s.state()["plan"])
        self.feed.data[SYMBOL] = q
        self.close_market()

    def test_cached_same_day_chart_is_not_proof_of_final_close(self):
        self.s.refresh()
        self.s.chart(SYMBOL)
        daily = self.feed.daily

        def unavailable(code, limit):
            if code == SYMBOL:
                raise TimeoutError
            return daily(code, limit)

        with patch.object(self.feed, "daily", side_effect=unavailable), self.assertLogs(level="WARNING"):
            self.s.after_close()
        self.assertEqual(self.s.dates(), [])
        self.assertFalse(self.s.state()["accounts"]["agent"]["orders"])
        self.close_market()

    def test_future_quote_cannot_poison_snapshot_or_block_recovery(self):
        self.feed.data[SYMBOL]["asof"] = (FRIDAY + timedelta(hours=1)).isoformat(" ")
        self.s.refresh()
        self.s.after_close()
        self.assertEqual(self.s.dates(), [])
        self.assertNotIn(SYMBOL, self.s.state()["quotes"])
        self.feed.update(FRIDAY)
        self.close_market()

    def test_weekend_start_waits_for_new_and_fresh_market_quotes(self):
        saturday = FRIDAY + timedelta(days=1)
        self.clock.return_value = saturday
        agent = self.close_market()
        self.assertEqual(agent["fills"], [])
        self.assertEqual(self.s.state()["plan"]["date"], DAY)
        self.assertEqual(self.s.state()["plan"]["created_at"][:10], "2026-12-12")
        pre = MONDAY - timedelta(minutes=5)
        for now, stamp in ((saturday, FRIDAY), (pre, pre), (MONDAY, pre),
                           (MONDAY + timedelta(seconds=61), MONDAY)):
            with self.subTest(now=now):
                waiting = self.tick(now, stamp)["agent"]
                self.assertFalse(waiting["fills"])
                self.assertEqual(len(waiting["orders"]), 4)
        self.feed.data.clear()
        self.s.refresh()
        self.assertEqual(self.s.state()["accounts"]["agent"]["fills"], [])
        fresh = MONDAY + timedelta(seconds=65)
        agent = self.tick(fresh, fresh, .10)["agent"]
        self.assertEqual(len(agent["fills"]), 4)
        self.assertEqual({o["code"] for o in agent["fills"]}, set(POOL[:4]))
        for fill in agent["fills"]:
            self.assertEqual(fill["quote_asof"], fresh.isoformat(" "))
            self.assertEqual(fill["price"], self.feed.data[fill["code"]]["price"])
        self.assertAlmostEqual(agent["total"], agent["initial"] - sum(o["fee"] for o in agent["fills"]))
        self.assertTrue(all(p["available"] == 0 for p in agent["positions"]))
        self.s.refresh()
        self.assertEqual(self.s.state()["accounts"]["agent"]["fills"], agent["fills"])
        self.assertFalse(self.s.state(DAY)["accounts"]["agent"]["fills"])
        self.assertEqual(self.s.chart(SYMBOL, DAY)["intraday"]["date"], DAY)

    def test_manual_cancel_and_fill_do_not_mutate_agent_book(self):
        before = self.close_market()
        order = dict(code=POOL[-1], side="buy", qty=100, request_id="manual-test-one")
        manual = self.s.order(order)
        self.assertEqual(manual["status"], "pending")
        self.assertEqual(self.s.order(order), manual)
        self.s.cancel(manual["id"])
        self.assertEqual(self.s.state()["accounts"]["agent"], before)
        self.s.order(dict(order, request_id="manual-test-two"))
        accounts = self.tick(MONDAY, MONDAY)
        self.assertEqual([o["code"] for o in accounts["manual"]["fills"]], [POOL[-1]])
        self.assertEqual({o["code"] for o in accounts["agent"]["fills"]}, set(POOL[:4]))
        self.assertNotEqual(accounts["manual"]["cash"], accounts["agent"]["cash"])
        self.assertEqual(self.s.state(DAY)["accounts"]["manual"]["orders"], [])

    def test_equity_curve_observes_fresh_minutes_without_backfill(self):
        self.close_market()
        self.assertFalse(self.s.state()["curve"])
        first = MONDAY + timedelta(seconds=10)
        self.tick(first,first)
        self.tick(first+timedelta(seconds=20),first+timedelta(seconds=20),.01)
        self.assertEqual(len(self.s.state()["curve"]["agent"]),1)
        self.tick(first+timedelta(minutes=3),first)
        fresh=first+timedelta(minutes=4)
        self.tick(fresh,fresh,.05)
        state=self.s.state()
        self.assertEqual([p["time"] for p in state["curve"]["agent"]],["09:30","09:34"])
        self.assertEqual(state["curve"]["agent"][-1]["pnl"],state["accounts"]["agent"]["daily_pnl"])
        self.assertEqual(state["curve"]["manual"][-1]["pnl"],0)
        self.assertEqual(self.open_service().state()["curve"],state["curve"])

    def test_current_chart_uses_local_fallback_without_changing_archived_prices(self):
        self.close_market()
        archived = self.s.chart(SYMBOL, DAY)
        fresh = MONDAY + timedelta(minutes=5)
        self.tick(fresh, fresh, .10)
        self.s.marks.clear()
        with patch.object(self.feed, "daily", side_effect=TimeoutError), \
                patch.object(self.feed, "intraday", side_effect=TimeoutError), \
                self.assertLogs(level="WARNING"):
            live = self.s.chart(SYMBOL)
        self.assertEqual(len(live["warnings"]), 2)
        self.assertEqual(live["intraday"]["date"], DAY)
        self.assertEqual(live["daily"][-1]["date"], MONDAY.date().isoformat())
        self.assertEqual(live["daily"][-1]["close"], self.feed.data[SYMBOL]["price"])
        self.assertEqual(self.s.chart(SYMBOL, DAY), archived)


if __name__ == "__main__":
    unittest.main()
