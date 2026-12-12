"""盘中显示隔离、小时分段、成交量与收盘归档的离线回归。"""
from datetime import datetime, timedelta
import tempfile
import unittest
from unittest.mock import patch

from test_cycle import FakeFeed, FRIDAY, MONDAY, DAY, SYMBOL, TESTS, service
from markets import live


def bar(end, volume=500, day="2026-12-14"):
    return dict(date=day, time=end, open=10, high=10.2, low=9.9, close=10.1,
                volume=volume, source="小时源")


def quote(time, price=10.4, volume=750):
    return dict(asof="2026-12-14 "+time, price=price, volume=volume, open=9.7,
                high=max(10.8,price), low=9.6, prev=9.5, source="报价", code=SYMBOL)


class LiveTailTests(unittest.TestCase):
    def test_end_labels_are_right_closed_and_skip_lunch(self):
        cases={"09:29:59":None,"09:30:00":"10:30","10:30:00":"10:30","10:30:01":"11:30",
               "11:30:00":"11:30","11:30:01":None,"12:59:59":None,"13:00:00":"14:00",
               "14:00:00":"14:00","14:00:01":"15:00","15:00:00":"15:00","15:00:01":None}
        for time, expected in cases.items():
            with self.subTest(time=time):
                self.assertEqual(live.hour_end(quote(time)["asof"]),expected)

    def test_one_candle_for_repeated_updates_and_hourly_volume_only(self):
        bars=[bar("10:30"), bar("11:30",100)]
        first=live.hourly_tail(bars,quote("10:31:11"))
        updated=live.hourly_tail(bars,quote("10:31:16",9.85,810),first[-1])
        self.assertEqual(len(updated),2)
        self.assertEqual(bars[-1],bar("11:30",100))
        tail=updated[-1]
        self.assertEqual((tail["open"],tail["high"],tail["low"],tail["close"]), (10,10.4,9.85,9.85))
        self.assertEqual(tail["volume"],310)
        self.assertTrue(tail["provisional"])
        self.assertFalse(tail["sampled"])

    def test_afternoon_waits_for_correct_source_open(self):
        bars=[bar("10:30"),bar("11:30")]
        obs=quote("13:03:00",10.5,1250)
        a=live.hourly_tail(bars,obs)
        self.assertTrue(a[-1]["sampled"])
        self.assertEqual(a[-1]["volume"],250)
        self.assertEqual(a[-1]["time"],"14:00")
        self.assertEqual(a[-1]["open"],10.5)
        b=live.hourly_tail(bars+[bar("14:00",200)],obs,a[-1])
        self.assertEqual(b[-1]["open"],10)
        self.assertFalse(b[-1]["sampled"])
        self.assertIsNone(live.hourly_tail(bars[:1],obs)[-1]["volume"])
        self.assertEqual(live.hourly_tail(bars,quote("12:15:00")),bars)

    def test_newer_source_is_never_replaced_with_older_quote(self):
        bars=[bar("10:30"),bar("11:30")]
        self.assertEqual(live.hourly_tail(bars,quote("10:00:00")),bars)
        result=live.hourly_tail(bars,quote("10:35:00"))
        self.assertEqual(result[-1]["close"],10.1)

    def test_minutes_do_not_fill_gaps_or_copy_daily_volume(self):
        line=dict(date="2026-12-14",points=[dict(time="10:00",price=10,volume=200,avg=10)])
        tick=live.minute_tail(line,quote("10:00:42"))
        self.assertEqual(tick["points"][0]["volume"],200)
        self.assertEqual(len(tick["points"]),1)
        new=live.minute_tail(tick,quote("10:04:01"))
        self.assertEqual([v["time"] for v in new["points"]],["10:00","10:04"])
        self.assertIsNone(new["points"][-1]["volume"])
        self.assertEqual(line["points"][0]["price"],10)


class LiveServiceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(temp.cleanup)
        self.clock=self.enterContext(patch.object(service,"now_cn",return_value=MONDAY))
        self.feed=FakeFeed()
        self.feed.update(MONDAY)
        self.feed.hourly=lambda c,limit:[bar("15:00",day=DAY)]
        self.s=service.Service(temp.name,self.feed)
        for book in self.s.books.values():
            self.addCleanup(book.close)
        self.s.refresh()

    def test_chart_quote_is_shared_without_changing_account_quotes(self):
        self.clock.return_value=MONDAY+timedelta(seconds=5)
        before=self.s.state()
        self.feed.update(self.clock.return_value,.2)
        with patch.object(self.feed,"quotes",wraps=self.feed.quotes) as read:
            a=self.s.chart(SYMBOL,period="hour")
            b=self.s.chart(SYMBOL,period="standard")
            self.assertEqual(read.call_count,1)
        self.assertTrue(a["live"])
        self.assertEqual(a["hourly"][-1]["close"],self.feed.data[SYMBOL]["price"])
        self.assertEqual(b["daily"][-1]["close"],a["hourly"][-1]["close"])
        self.assertEqual(self.s.state()["quotes"],before["quotes"])
        self.assertEqual(self.s.state()["accounts"],before["accounts"])

    def test_stale_future_and_midday_snapshots_do_not_advance_chart(self):
        self.clock.return_value=MONDAY+timedelta(minutes=2)
        self.feed.update(self.clock.return_value+timedelta(seconds=10))
        result=self.s.chart(SYMBOL,period="hour")
        self.assertFalse(result["live"])
        self.assertEqual(result["hourly"][-1]["date"],DAY)
        self.clock.return_value=MONDAY.replace(hour=12)
        with patch.object(self.feed,"quotes",side_effect=AssertionError):
            self.assertFalse(self.s.chart(SYMBOL,period="hour")["active"])

    def test_archive_reads_the_stored_hourly_and_never_a_newer_price(self):
        self.clock.return_value=FRIDAY
        self.feed.update(FRIDAY)
        other=self.s.home/"archive-test"
        app=service.Service(other,self.feed)
        for book in app.books.values():
            self.addCleanup(book.close)
        app.refresh()
        app.after_close()
        self.clock.return_value=MONDAY
        with patch.object(self.feed,"hourly",side_effect=AssertionError):
            result=app.chart(SYMBOL,DAY,"hour")
            self.assertEqual(result["hourly"],[bar("15:00",day=DAY)])
