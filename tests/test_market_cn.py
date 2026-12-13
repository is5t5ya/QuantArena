"""仅用合成响应检验行情适配器，不依赖网络和开市日期。"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code"))
from markets import cn


def body(data):
    return json.dumps({"data": data}).encode()


def fields():
    values = [""] * 38
    values[1:7] = ["测 试", "000001", "10.20", "10.00", "10.10", "34"]
    values[30] = "20250103160959"
    values[33:38] = ["10.50", "9.99", "10.20/34/34600", "34", "3"]
    return values


class MarketTests(unittest.TestCase):
    @patch.object(cn, "_read")
    def test_quotes_units_and_timestamp(self, read):
        read.return_value = ('v_sz000001="' + "~".join(fields()) + '";').encode("gb18030")
        q = cn.quotes(["000001", "600036", "000001"])
        read.assert_called_once_with("https://qt.gtimg.cn/q=sz000001,sh600036")
        self.assertEqual(set(q), {"000001"})
        self.assertEqual(q["000001"], dict(code="000001", name="测试", price=10.2, prev=10,
                         open=10.1, high=10.5, low=9.99, volume=3400, amount=34600,
                         asof="2025-01-03 16:09:59", source="腾讯自选股"))

    @patch.object(cn, "_read")
    def test_quote_requires_fixed_width_ascii_timestamp_per_symbol(self, read):
        good, bad = fields(), fields()
        bad[2] = "600036"
        stamp = good[30]
        for invalid in (stamp[:-1], stamp+"0", "２"+stamp[1:], stamp[:-2]+"65"):
            with self.subTest(invalid=invalid):
                bad[30] = invalid
                read.return_value = ('v_sz000001="' + "~".join(good) + '";'
                                     'v_sh600036="' + "~".join(bad) + '";').encode("gb18030")
                self.assertEqual(set(cn.quotes(["000001", "600036"])), {"000001"})

    @patch.object(cn, "_read")
    def test_no_valid_quote_timestamps_retries_alternate(self, read):
        bad = fields()
        bad[30] = bad[30][:-1]
        fallback = dict(f12="000001", f13=0, f14="样本", f124=1, f2=10, f18=10,
                        f17=10, f15=10, f16=10, f5=1, f6=1000)
        read.side_effect = [('v_sz000001="' + "~".join(bad) + '";').encode("gb18030"),
                            body({"diff": [fallback]})]
        result = cn.quotes(["000001"])
        self.assertEqual(result["000001"]["source"], "东方财富")
        self.assertEqual(read.call_count, 2)

    @patch.object(cn, "_read")
    def test_unadjusted_daily_ignores_dividend_field(self, read):
        read.return_value = body({"sz000001":{"day":[
            ["2025-01-02","10.1","10.2","10.4","9.9","408",{"event":"dividend"}],
            ["2025-01-03","11.1","11.2","11.4","10.9","502.0"]
        ]}})
        rows = cn.daily("000001", 2)
        self.assertTrue(read.call_args.args[0].endswith("sz000001,day,,,2,"))
        self.assertEqual(rows[0]["volume"],40800)
        self.assertEqual(rows[1]["close"],11.2)
        self.assertEqual(rows[0]["low"],9.9)

    @patch.object(cn, "_read")
    def test_hourly_times_per_bar_lots_and_limit(self, read):
        rows = [
            ["202501021500", "9.9", "10", "10", "9.9", "9"],
            ["202501031030", "10", "10.1", "10.2", "9.9", "5.27", {}, "0.2"],
            ["202501031130", "10.1", "10.2", "10.2", "10", "3.00"],
            ["202501031400", "10.2", "10.3", "10.4", "10", "10.02"],
            ["202501031500", "10.3", "10.2", "10.3", "10.1", "4"],
        ]
        read.return_value = body({"sh600036": {"m60": rows}})
        bars = cn.hourly("600036", 4)
        self.assertTrue(read.call_args.args[0].endswith("param=sh600036,m60,,4"))
        self.assertEqual([r["time"] for r in bars], ["10:30", "11:30", "14:00", "15:00"])
        self.assertEqual([r["volume"] for r in bars], [527, 300, 1002, 400])
        self.assertEqual(bars[0], dict(date="2025-01-03", time="10:30", open=10,
                         high=10.2, low=9.9, close=10.1, volume=527, source="腾讯自选股"))

    @patch.object(cn, "_read")
    def test_partial_hour_replaces_same_bucket_and_changes_at_boundary(self, read):
        for minute, expected in (("0930", "10:30"), ("1005", "10:30"), ("1031", "11:30"),
                                 ("1300", "14:00"), ("1359", "14:00"), ("1401", "15:00")):
            with self.subTest(minute=minute):
                row = ["20250103" + minute, "10", "10", "10", "10", "1"]
                read.return_value = body({"sz000001": {"m60": [row]}})
                self.assertEqual(cn.hourly("000001")[0]["time"], expected)

    @patch.object(cn, "_read")
    def test_invalid_hour_retries_whole_series_in_share_units(self, read):
        fallback = json.dumps([dict(day="2025-01-03 14:02:05", open="10", high="10.2",
                                    low="9.9", close="10.1", volume="523")]).encode()
        for stamp in ("202501030959", "202501031060", "202501031230", "202501031530", "20250103130"):
            with self.subTest(stamp=stamp):
                qq = [["202501031030", "10", "10", "10", "10", "1"],
                      [stamp, "10", "10", "10", "10", "2"]]
                read.side_effect = [body({"sz000001": {"m60": qq}}), fallback]
                result = cn.hourly("000001")
                self.assertIn("symbol=sz000001&scale=60", read.call_args.args[0])
                self.assertEqual(result, [dict(date="2025-01-03", time="15:00", open=10,
                                 high=10.2, low=9.9, close=10.1, volume=523, source="新浪财经")])

    @patch.object(cn, "_read")
    def test_wrong_symbol_and_invalid_ohlc_never_produce_a_bar(self, read):
        read.side_effect = [
            body({"sz000002": {"m60": [["202501031030", "10", "10", "10", "10", "3"]]}}),
            json.dumps([dict(day="2025-01-03 10:30:00", open="10", high="9",
                             low="8", close="10.1", volume="123")]).encode()]
        with self.assertRaisesRegex(cn.MarketDataError, "新浪财经"):
            cn.hourly("000001")

    @patch.object(cn, "_read")
    def test_intraday_regular_session_differences_not_cumulative(self, read):
        reads = {"date":"20250103","data":[
            "0930 10.10 10 10100","0931 10.30 20 20400","1130 10.30 20 20400",
            "1300 10.30 20 20400","1301 10.20 26 26520","1500 10.20 34 34680",
            "1506 10.20 36 36720"]}
        read.return_value = body({"sz000001":{"data":reads,"qt":{"sz000001":fields()}}})
        r = cn.intraday("000001")
        self.assertEqual(r["date"],"2025-01-03")
        self.assertEqual(r["prev"],10)
        self.assertEqual([p["volume"] for p in r["points"]],[1000,1000,0,600,800])
        self.assertEqual(r["points"][-1],dict(time="15:00",price=10.2,volume=800,avg=10.2))

    @patch.object(cn, "_read")
    def test_invalid_minute_retries_without_mixing_feeds(self, read):
        alternate = body({"market": 0, "code": "000001", "preClose": 10,
                          "trends": ["2025-01-03 10:00,10,10,10,10,3,3000,10"]})
        for minute in ("0960", "10x1", "101", "10100"):
            with self.subTest(minute=minute):
                rows = ["0959 10 1", f"{minute} 10 2", "1100 10 4"]
                primary = body({"sz000001": {"qt": {}, "data": {"date": "20250103", "data": rows}}})
                read.side_effect = [primary, alternate]
                result = cn.intraday("000001")
                self.assertEqual(result["source"], "东方财富")
                self.assertEqual([(p["time"], p["volume"]) for p in result["points"]], [("10:00", 300)])

    @patch.object(cn, "_read")
    def test_invalid_minute_in_alternate_rejects_series(self, read):
        read.side_effect = [TimeoutError(), body({
            "market": 0, "code": "000001", "preClose": 10,
            "trends": ["2025-01-03 13:59,10,10,10,10,1,1000,10",
                       "2025-01-03 13:60,10,10,10,10,2,2000,10"]})]
        with self.assertRaises(cn.MarketDataError):
            cn.intraday("000001")

    @patch.object(cn, "_read")
    def test_alternate_intraday_volume_is_already_per_minute(self, read):
        read.side_effect = [TimeoutError(),body({"market":0,"code":"000001","preClose":10,
            "trends":["2025-01-03 09:29,10,10,10,10,1,1000,10",
                      "2025-01-03 09:30,10,10.1,10.1,10,12,12120,10.1",
                      "2025-01-03 09:31,10.1,10.2,10.2,10.1,5,5100,10.129"]})]
        r=cn.intraday("000001")
        self.assertEqual(r["source"],"东方财富")
        self.assertEqual([p["volume"] for p in r["points"]],[1200,500])

    @patch.object(cn, "_read")
    def test_no_guessed_prices_if_both_feeds_fail(self, read):
        read.side_effect = [TimeoutError(),body({"market":1,"code":"600519",
                                                "klines":["2025-01-03,10,10,10,10,100"]})]
        with self.assertRaises(cn.MarketDataError):
            cn.daily("600036")
        read.side_effect = [b"not market data",TimeoutError()]
        with self.assertRaises(cn.MarketDataError):
            cn.quotes(["000001"])

    @patch.object(cn, "_read")
    def test_invalid_request_makes_no_http_call(self, read):
        for bad in ("sh600519","300750","000001,600036",None):
            with self.assertRaises(ValueError):
                cn.intraday(bad)
            with self.assertRaises(ValueError):
                cn.hourly(bad)
        for limit in (0,-1,641,0.5):
            with self.assertRaises(ValueError):
                cn.daily("000001",limit)
            with self.assertRaises(ValueError):
                cn.hourly("000001",limit)
        self.assertEqual(cn.quotes([]),{})
        read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
