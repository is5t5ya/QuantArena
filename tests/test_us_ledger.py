"""纯离线日历、快照和美元现金交易约束。"""
from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"code"))
from core import us_book as book
from markets import us, us_calendar as cal
from markets.us_symbols import SYMBOLS


class Calendar(unittest.TestCase):
    def test_holidays_and_nonsettlement(self):
        self.assertEqual(cal.shift("2025-01-08"), "2025-01-10")
        self.assertEqual(cal.shift("2026-12-24"), "2026-12-28")
        self.assertEqual(cal.shift("2027-03-25"), "2027-03-29")
        self.assertEqual(cal.shift("2027-12-31"), "2028-01-03")
        self.assertEqual(cal.shift("2026-11-10"), "2026-11-11")
        self.assertEqual(cal.shift("2026-11-10", settlement=True), "2026-11-12")
        self.assertEqual(cal.shift("2026-10-09", settlement=True), "2026-10-13")
        self.assertRaises(ValueError, cal.trading, "2029-02-02")

    def test_regular_and_half_day(self):
        for wall,phase,closed in [
                ("2026-11-26 09:30","休市","2026-11-25"),
                ("2026-11-27 09:29","盘前","2026-11-25"),
                ("2026-11-27 09:30","交易中","2026-11-25"),
                ("2026-11-27 13:19","收盘核对","2026-11-25"),
                ("2026-11-27 13:20","已收盘","2026-11-27"),
                ("2026-12-14 16:00","收盘核对","2026-12-11"),
                ("2026-12-14 16:20","已收盘","2026-12-14")]:
            with self.subTest(wall=wall):
                c=cal.clock(datetime.fromisoformat(wall))
                self.assertEqual((c["phase"],c["last"]),(phase,closed))

    def test_quote_validation(self):
        now=datetime(2026,12,15,9,48)
        def raw(stamp="2026-12-15 09:33:22", currency="USD"):
            rows=[]
            for k in SYMBOLS:
                f=[""]*36
                f[2:7]=[k+".OQ","82","82","83","52"]
                f[30]=stamp
                f[33:36]=["83","81",currency]
                rows.append('v_us'+k+'="'+"~".join(f)+'";')
            return "".join(rows).encode()
        quotes=us.parse_quotes(raw(),now)
        self.assertEqual(quotes.keys(), SYMBOLS.keys())
        self.assertEqual(quotes["SPY"]["open"],83)
        # 其余标的可用但单只开盘价未到，整批继续等待并告知是哪一只。
        missing_open=raw().replace(b"KO.OQ~82~82~83~", b"KO.OQ~82~82~0.00~")
        with self.assertRaisesRegex(ValueError,"KO.*开盘价"):
            us.parse_quotes(missing_open,now)
        for invalid in (raw("2026-12-14 09:43:21"),raw("2026-12-15 09:29:59"),
                        raw("2026-12-15 09:49:00"),raw(currency="CNY"),
                        raw().replace(b"AAPL.OQ",b"QQQ.AM"), raw()[:-20], raw()+raw(),
                        raw().replace(b"~52~",b"~0~")):
            with self.assertRaises(ValueError):
                us.parse_quotes(invalid,now)
        self.assertRaises(ValueError,us.parse_quotes,raw(),datetime(2026,12,15,10,10))
        self.assertRaises(ValueError,us.parse_quotes,raw("2026-12-15 16:04:46"),datetime(2026,12,15,16,5))

    @patch.object(us, "_sina")
    def test_history_uses_distinct_permitted_symbols(self,fetch):
        self.assertRaises(ValueError,us.history,"SOME",datetime(2026,12,15))
        fetch.assert_not_called()
        fetch.return_value=[dict(d="2026-12-15",o="10",l="9",h="11",c="10.5",v="1234")]
        b=us.history("JPM",datetime(2026,12,15,10))[0]
        self.assertTrue(b["provisional"])


class DollarBook(unittest.TestCase):
    def setUp(self):
        self.b=book.new()

    def trade(self,day,targets,price=100.):
        pending=book.orders(self.b,targets)
        bars={row["code"]:dict(date=day,open=price,close=999,volume=15,source="合成") for row in pending}
        return book.execute(self.b,day,pending,bars)

    def test_unsettled_sale_cannot_fund_another_order(self):
        self.trade("2026-11-09",{"AAPL":999})
        sell,buy=self.trade("2026-11-10",{"MSFT":999})
        self.assertEqual(sell["due"],"2026-11-12")
        self.assertEqual(sell["filled"],999)
        self.assertEqual(buy["filled"],0)
        self.assertTrue(buy["reason"])
        self.assertEqual(self.b["cash"],5005)
        self.assertEqual(book.balance(self.b,{}),book.START-9990)
        self.trade("2026-11-11", {"MSFT":999})
        self.assertFalse(self.b["positions"])
        self.trade("2026-11-12", {"MSFT":999})
        self.assertEqual(self.b["positions"]["MSFT"]["qty"],998)
        self.assertFalse(self.b["unsettled"])

    def test_price_gap_caps_buys_and_open_only(self):
        fill,=self.trade("2026-12-14",{"AAPL":1200},100)
        self.assertEqual((fill["price"],fill["filled"],fill["fee"]),(100,999,49.95))
        self.assertGreaterEqual(self.b["cash"],0)
        self.assertRaises(ValueError,self.trade,"2026-12-14",{"AAPL":0})
        self.assertRaises(ValueError,self.trade,"2026-12-13",{})
        self.assertRaises(ValueError,book.orders,self.b,{"MSFT":-1})
        self.assertRaises(ValueError,book.orders,self.b,{"QQQ":1.5})
        self.assertRaises(ValueError,book.orders,self.b,{"000001":200})

    def test_partial_reduction_cost_and_drawdown(self):
        self.trade("2026-12-14",{"AAPL":3},100)
        book.mark(self.b,"2026-12-14",{"AAPL":120})
        self.trade("2026-12-15",{"AAPL":2},115)
        book.mark(self.b,"2026-12-15",{"AAPL":105})
        snap=book.snapshot(self.b,{"AAPL":105},"2026-12-15")
        self.assertEqual(snap["positions"][0]["avg"],100.05)
        self.assertEqual(snap["positions"][0]["pnl"],9.9)
        self.assertEqual(snap["daily"],-35.06)
        self.assertEqual(snap["total"],100024.79)
        self.assertGreater(snap["drawdown_pct"],0)
        self.assertEqual(snap["trades"],2)
        self.assertEqual(snap["costs"],.21)

    def test_fail_before_booking_invalid_orders(self):
        day="2026-12-15"
        bar=dict(open=1,volume=150,source="合成",date=day)
        order=dict(code="AAPL",side="sell",qty=1)
        for plan,bars in (([order],{"AAPL":bar}),([order,order],{"AAPL":bar}),
                          ([dict(order,side="buy")],{}),([dict(order,side="buy")],{"AAPL":dict(bar,volume=0)})):
            with self.assertRaises(ValueError):
                book.execute(self.b,day,plan,bars)
            self.assertEqual(self.b,book.new())
