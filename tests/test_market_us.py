"""美股图表使用合成响应，覆盖跨日、提前收市、来源切换与旧缓存标记。"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from markets import cn, us


def east(*rows, code="AAPL"):
    return json.dumps(dict(data=dict(code=code, market=105, klines=rows))).encode()


def sina(stamp):
    return dict(d=stamp, o="10.12", c="10.44", h="11", l="9.20", v="245")


class StreetTimeTest(unittest.TestCase):
    @patch.object(us, "_NY", None)
    def test_windows_without_tzdata_on_dst_boundaries(self):
        for utc, local in (("03-08 06:59", "01:59"), ("03-08 07:00", "03:00"),
                           ("11-01 05:59", "01:59"), ("11-01 06:00", "01:00")):
            dt = datetime.fromisoformat("2026-" + utc).replace(tzinfo=timezone.utc)
            self.assertEqual(us._eastern(dt).strftime("%H:%M"), local)

    def test_eastern_trade_day_and_last_half_hour(self):
        rows = [d + ",100,101,102,99,12345" for d in
                ("2026-07-01 22:30", "2026-07-02 04:00", "2026-11-28 02:00", "2026-12-12 05:00")]
        bars = us._bars(rows, True, datetime(2026, 12, 11, 15, 36), us._EAST)
        self.assertEqual([(b["date"], b["time"]) for b in bars],
                         [("2026-07-01", "10:30"), ("2026-07-01", "16:00"),
                          ("2026-11-27", "13:00"), ("2026-12-11", "16:00")])
        self.assertNotIn("provisional", bars[0])
        self.assertTrue(bars[-1]["provisional"])
        self.assertEqual(bars[-1]["volume"], 12345)

    def test_early_close_normalizes_sina_and_daily(self):
        now = datetime(2026, 11, 27, 13, 1)
        rows = [sina("2026-11-27 13:30:00")]
        bar, = us._bars(rows, True, now, us._SINA)
        self.assertEqual((bar["time"], bar["close"], bar["volume"]), ("13:00", 10.44, 245))
        self.assertNotIn("provisional", bar)
        day, = us._bars([sina("2026-11-27")], False, now, us._SINA)
        self.assertNotIn("provisional", day)
        with self.assertRaises(ValueError):
            us._bars([sina("2026-11-27 14:30:00")], True, now, us._SINA)

    def test_market_holidays_follow_new_york_date(self):
        now = datetime(2028, 12, 29, 16)
        for day in ("2025-01-09", "2026-07-03", "2027-07-05", "2028-07-04"):
            with self.subTest(day=day), self.assertRaises(ValueError):
                us._bars([sina(day)], False, now, us._SINA)
            with self.subTest(day=day), self.assertRaises(ValueError):
                us._bars([sina(day + " 10:30:00")], True, now, us._SINA)
        # 北京时间 7 月 3 日清晨仍是纽约 7 月 2 日，次日同一时刻才落在休市日。
        line = " 04:00,10,10,10,10,100"
        accepted, = us._bars(["2026-07-03" + line], True, now, us._EAST)
        self.assertEqual(accepted["date"], "2026-07-02")
        with self.assertRaises(ValueError):
            us._bars(["2026-07-04" + line], True, now, us._EAST)

    def test_open_days_around_observed_holidays(self):
        now = datetime(2028, 12, 29, 16)
        days = ["2026-07-06", "2026-10-12", "2028-07-03"]
        bars = us._bars([sina(d) for d in days], False, now, us._SINA)
        self.assertEqual([bar["date"] for bar in bars], days)

    def test_reject_impossible_prices_future_sessions_and_bad_labels(self):
        at = datetime(2026, 12, 11, 10, 35)
        line = "2026-12-11,10,10,10,10,10"
        for rows, hourly in (([line, line], False), (["2026-12-11,10,nan,10,10,0"], False),
                             (["2026-12-11,10,12,11,10,0"], False),
                             (["2026-12-12,10,10,10,10,0"], False),
                             (["2026-12-12 01:30,10,10,10,10,0"], True),
                             (["2026-12-11 22:00,10,10,10,10,0"], True)):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                us._bars(rows, hourly, at, us._EAST)


@patch.object(us, "_read")
class USChartTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(us._CACHE, clear=True))

    def test_read_only_universe(self, read):
        for code, period in (("000001", "day"), ("AAPL", "minute"), ("AA&", "day"), (None, "day")):
            with self.assertRaises(ValueError):
                us.chart(code, period)
        read.assert_not_called()

    def test_daily_cache_and_chart_contract(self, read):
        read.return_value = east("2024-12-10,10,11,11,10,51", "2024-12-11,11,12,13,10,114")
        first = us.chart("AAPL")
        self.assertEqual(us.chart("AAPL"), first)
        self.assertEqual(read.call_count, 1)
        self.assertIn("klt=101&fqt=0", read.call_args.args[0])
        self.assertEqual(first["timezone"], "America/New_York")
        self.assertEqual(first["currency"], "USD")
        self.assertEqual(first["hourly"], [])
        self.assertEqual(first["quote"]["prev"], 11)
        self.assertEqual(first["quote"]["price"], 12)
        self.assertEqual(first["quote"]["volume"], 114)
        self.assertFalse(first["stale"])
        self.assertTrue(first["warnings"])

    def test_delayed_daily_uses_complete_hours_for_display_only(self, read):
        read.side_effect = [json.dumps([sina("2026-12-15")]).encode(), json.dumps([
            dict(sina("2026-12-16 10:30:00"), h="11.7", v="325"),
            dict(sina("2026-12-16 11:30:00"), c="10.75", l="8.7", v="513")]).encode()]
        with patch.object(us, "_eastern", return_value=datetime(2026,12,16,10,37)):
            panel = us.chart("DIS")
            self.assertEqual(us.chart("DIS"), panel)
        self.assertEqual(read.call_count, 2)
        self.assertEqual([b["date"] for b in panel["daily"]], ["2026-12-15","2026-12-16"])
        latest = panel["daily"][-1]
        self.assertTrue(latest["provisional"])
        self.assertEqual([latest[k] for k in ("open","high","low","close","volume")],
                         [10.12,11.7,8.7,10.75,838])
        self.assertEqual(panel["quote"]["prev"],10.44)
        self.assertEqual(panel["quote"]["price"],10.75)
        self.assertEqual(panel["asof"],"2026-12-16")
        self.assertIn("小时线",panel["source"])
        self.assertEqual(us._CACHE["DIS","day"][1]["asof"],"2026-12-15")
        with patch.object(us, "_eastern", return_value=datetime(2026,12,16,16,1)):
            self.assertEqual(us.chart("DIS")["asof"],"2026-12-15")

    def test_incomplete_hours_leave_previous_close_and_explain(self, read):
        for hours in ([], ["10:30"], ["10:30","12:30"], ["12:30"]):
            us._CACHE.clear()
            read.side_effect = [json.dumps([sina("2026-12-15")]).encode(),
                                json.dumps([sina("2026-12-16 "+s+":00") for s in hours]).encode()]
            with self.subTest(hours=hours), patch.object(us, "_eastern", return_value=datetime(2026,12,16,12,0)):
                view = us.chart("KO")
                self.assertEqual(view["asof"],"2026-12-15")
                self.assertTrue(any("前一交易日" in s for s in view["warnings"]))

    def test_stale_native_daily_is_replaced_once_without_changing_cache(self, read):
        native = json.dumps([sina("2026-12-15"),sina("2026-12-16")]).encode()
        hours = json.dumps([dict(sina("2026-12-16 10:30:00"), c="10.9", v="600")]).encode()
        read.side_effect = [native, OSError(), hours]
        with patch.object(us,"_eastern",return_value=datetime(2026,12,16,9,45)):
            with patch.object(us,"monotonic",return_value=0):
                first=us.chart("DIS")
            with patch.object(us,"monotonic",return_value=61):
                view=us.chart("DIS")
        self.assertEqual([b["date"] for b in view["daily"]],["2026-12-15","2026-12-16"])
        self.assertEqual(view["quote"]["price"],10.9)
        self.assertEqual(view["daily"][-1]["volume"],600)
        self.assertEqual(us._CACHE["DIS","day"][1]["daily"],first["daily"])

    def test_cached_hourly_cannot_be_used_after_update_failure(self, read):
        previous = json.dumps([sina("2026-12-15")]).encode()
        live = json.dumps([sina("2026-12-16 10:30:00")]).encode()
        read.side_effect=[previous, live, previous, OSError()]
        with patch.object(us,"_eastern",return_value=datetime(2026,12,16,9,45)):
            with patch.object(us,"monotonic",return_value=0):
                self.assertEqual(us.chart("DIS")["asof"],"2026-12-16")
            with patch.object(us,"monotonic",return_value=61):
                view=us.chart("DIS")
        self.assertEqual(view["asof"],"2026-12-15")
        self.assertNotIn("provisional",view["daily"][-1])
        self.assertTrue(any("前一交易日" in s for s in view["warnings"]))

    def test_native_daily_is_preferred_to_hourly(self, read):
        read.return_value = json.dumps([sina("2026-12-15"),sina("2026-12-16")]).encode()
        with patch.object(us, "_eastern", return_value=datetime(2026,12,16,9,35)):
            view=us.chart("KO")
        self.assertEqual(read.call_count,1)
        self.assertTrue(view["daily"][-1]["provisional"])
        self.assertEqual(view["source"],us._SINA)

    def test_early_close_final_half_hour_counts_once(self, read):
        today="2026-11-27"
        read.side_effect=[json.dumps([sina("2026-11-25")]).encode(),json.dumps(
            [sina(today+" "+t+":00") for t in ("10:30","11:30","12:30","13:30")]).encode()]
        with patch.object(us, "_eastern", return_value=datetime(2026,11,27,12,53)):
            view=us.chart("KO")
        self.assertEqual(view["asof"],today)
        self.assertEqual(view["daily"][-1]["volume"],980)

    def test_reject_wrong_symbol_use_only_backup_rows(self, read):
        read.side_effect = [east("2024-12-12 05:00,19,19,19,19,1", code="MSFT"),
                            json.dumps([sina("2024-12-11 16:00:00")]).encode()]
        result = us.chart("AAPL", "hour")
        self.assertIn("type=60", read.call_args.args[0])
        self.assertEqual(result["daily"], [])
        self.assertEqual(result["source"], us._SINA)
        self.assertEqual(result["asof"], "2024-12-11 16:00")
        self.assertEqual(len(result["hourly"]), 1)
        self.assertEqual(result["quote"]["price"], 10.44)
        self.assertTrue(any("备源" in w for w in result["warnings"]))

    def test_holiday_batch_falls_back_without_merging_or_polluting_cache(self, read):
        bad = east("2025-01-08,8,9,9,8,22", "2025-01-09,9,10,10,9,25")
        read.side_effect = [bad, json.dumps([sina("2025-01-08")]).encode(), bad,
                            json.dumps([sina("2025-01-09")]).encode()]
        with patch.object(us, "monotonic", return_value=0):
            safe = us.chart("AAPL")
        self.assertEqual(safe["source"], us._SINA)
        self.assertEqual(safe["asof"], "2025-01-08")
        self.assertEqual(safe["quote"]["close"], 10.44)
        with patch.object(us, "monotonic", return_value=61):
            cached = us.chart("AAPL")
        self.assertTrue(cached["stale"])
        self.assertEqual(cached["daily"], safe["daily"])
        self.assertEqual(cached["fetched_at"], safe["fetched_at"])

    def test_older_or_missing_response_never_replaces_last_data(self, read):
        read.side_effect = [east("2024-12-11,10,10,10,10,20"),
                            east("2024-12-10,10,10,10,10,30"), OSError()]
        with patch.object(us, "monotonic", return_value=0):
            previous = us.chart("AAPL")
        with patch.object(us, "monotonic", return_value=61):
            cached = us.chart("AAPL")
            self.assertEqual(cached, us.chart("AAPL"))
        self.assertEqual(read.call_count, 3)
        self.assertTrue(cached["stale"])
        self.assertEqual(cached["asof"], "2024-12-11")
        self.assertEqual(cached["fetched_at"], previous["fetched_at"])
        self.assertNotEqual(cached["warnings"], previous["warnings"])

    def test_network_outage_without_cache(self, read):
        read.side_effect = OSError()
        for _ in range(2):
            with self.assertRaises(cn.MarketDataError):
                us.chart("MSFT", "hour")
        self.assertEqual(read.call_count, 2)
