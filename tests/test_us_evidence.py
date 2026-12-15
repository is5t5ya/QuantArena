"""公开资料的可用时刻和来源校验。全部请求使用合成响应。"""
from datetime import date, timedelta
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"code"))
from markets import us_evidence as source
from us_fixture import BEFORE


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(source,"utc",return_value=BEFORE))

    @patch.object(source,"_sec")
    def test_filings_match_accession_and_quarter_never_take_later_revision(self, fetch):
        forms = dict(accessionNumber=["old","new","late"],
                     acceptanceDateTime=["2025-10-31T21:00:00Z","2026-10-31T21:00:00Z","2026-12-15T13:00:00Z"])
        def fact(year,accn,value,month="07"):
            return dict(start=f"{year}-{month}-01",end=f"{year}-09-30",accn=accn,val=value,form="10-Q")
        facts=[fact(2025,"old",100),fact(2026,"new",120),fact(2026,"late",15),
               fact(2026,"unknown",9),fact(2026,"new",900,"01")]
        fetch.side_effect=[dict(cik="320193",tickers=["AAPL"],filings={"recent":forms}),
                           dict(cik=320193,tag="NetIncomeLoss",units={"USD":facts})]
        f=source.sec_income("AAPL","test")
        self.assertEqual((f["value"],f["change_pct"],f["vote"]),(120,20,1))
        self.assertIn("new-index",f["url"])
        self.assertIn("old-index",f["prior_url"])
        self.assertEqual(f["published"],"2026-10-31T21:00:00+00:00")

    @patch.dict("os.environ",{"QUANTRIVALS_SEC_USER_AGENT":""})
    @patch.object(source,"read")
    def test_observation_is_not_an_invented_publication_time(self, read):
        def row(end,value,unit="USD"):
            return dict(periodType="3M",asOfDate=end,currencyCode=unit,reportedValue={"raw":value})
        rows=[row("2025-09-30",50),row("2026-09-30",35),row("2026-12-31",80),row("2026-10-31",100,"CAD")]
        data=dict(meta=dict(symbol=["XOM"],type=["quarterlyNetIncome"]),quarterlyNetIncome=rows)
        read.return_value=json.dumps(dict(timeseries=dict(result=[data]))).encode()
        f=source.finance("XOM")
        self.assertEqual(f["observed"],BEFORE.isoformat())
        self.assertIsNone(f["published"])
        self.assertEqual(f["change_pct"],-30)
        self.assertEqual(f["vote"],-1)
        self.assertRaises(ValueError,source.finance,"MSFT")
        self.assertRaises(ValueError,source._income,{date(2025,1,1):(90,None,None)},BEFORE,"","")

    @patch.object(source,"read")
    def test_news_rejects_future_old_duplicate_unrelated_and_unsafe_url(self, read):
        def row(title,when="15 Dec 2026 11:00:00 GMT",url="https://example.org/one"):
            return f"<item><title>{title}</title><pubDate>{when}</pubDate><link>{url}</link></item>"
        items=[row("Apple beats forecasts"),row("APPLE BEATS FORECASTS"),row("Apple slumps","15 Dec 2026 13:00:00 GMT"),
               row("AAPL falls","11 Dec 2026 19:00:00 GMT"),row("MSFT gains"),row("Apple slumps",url="file:///bad"),
               row("Business drops"),row("Apple falls","unknown")]
        read.return_value=("<rss><channel>"+"".join(items)+"</channel></rss>").encode()
        data=source.news("AAPL")
        self.assertEqual(len(data["items"]),1)
        self.assertEqual(data["vote"],1)
        self.assertTrue(source.news("XOM")["missing"])

    @patch.object(source,"read")
    def test_treasury_respects_cutoff_and_missing_data_neutral(self, read):
        rows=[]
        for i in range(22):
            day=date(2026,11,24)+timedelta(days=i)
            rate=4.3 if i==20 else 4
            rows.append(f"<m:properties><d:NEW_DATE>{day}T00:00:00</d:NEW_DATE>"
                        f"<d:BC_2YEAR>4.1</d:BC_2YEAR><d:BC_10YEAR>{rate}</d:BC_10YEAR></m:properties>")
        read.return_value=('<feed xmlns:m="urn:m" xmlns:d="urn:d">'+"".join(rows)+'</feed>').encode()
        out=source.macro("2026-12-14")
        self.assertEqual((out["day"],out["vote"],out["delta_bp"]),("2026-12-14",-1,30.))
        read.side_effect=TimeoutError()
        result=source.collect("2026-12-14")
        self.assertEqual(result["macro"]["vote"],0)
        for asset in result["assets"].values():
            self.assertTrue(asset["finance"]["missing"])
            self.assertTrue(asset["news"]["missing"])
