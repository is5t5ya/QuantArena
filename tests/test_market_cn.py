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
        for limit in (0,-1,641,0.5):
            with self.assertRaises(ValueError):
                cn.daily("000001",limit)
        self.assertEqual(cn.quotes([]),{})
        read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
