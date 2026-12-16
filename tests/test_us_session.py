"""收盘源分批到达、开盘错过及次日独立计划。"""
from collections import Counter
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"code"))
from us_service import USDesk
from core.files import load, dump
from markets.us_symbols import SYMBOLS
from agent import us_research as model, us_forward as live
from us_fixture import BEFORE, DAY, OPEN, NEXT, prices, evidence, quotes


class USSession(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.desk = USDesk(self.home)
        self.series = prices()
        self.time = self.enterContext(patch("us_service.sources.utc",return_value=BEFORE))
        self.src = self.enterContext(patch("us_service.us.history"))
        self.collect = self.enterContext(patch("us_service.sources.collect",return_value=evidence()))
        self.replay = self.enterContext(patch.object(model,"replay",return_value={"end":DAY}))

    def test_retry_missing_only_then_freeze_full_panel(self):
        count = Counter()
        def receive(k, wall):
            count[k] += 1
            if k == "JNJ" and count[k] == 1:
                raise TimeoutError
            if k == "SPY" and count[k] < 3:
                return self.series[k][:-1]
            return self.series[k]
        self.src.side_effect = receive
        self.assertEqual(self.desk.tick(),300)
        self.assertEqual(set(self.desk.view()["awaiting"]),{"JNJ","SPY"})
        self.assertEqual(self.desk.tick(),300)
        self.assertEqual(self.desk.view()["awaiting"],["SPY"])
        self.collect.assert_not_called()
        self.replay.assert_not_called()
        self.assertIsNone(self.desk.view()["live"])
        self.assertFalse((self.home/"data"/"us"/"closes"/(DAY+".json")).exists())
        self.desk.tick()
        self.assertEqual(self.desk.awaiting,[])
        self.assertEqual(self.desk.arrived,{})
        self.collect.assert_called_once()
        self.replay.assert_called_once()
        self.assertEqual(self.desk.state["status"],"pending")
        self.assertEqual(count,Counter({k:3 if k=="SPY" else 2 if k=="JNJ" else 1 for k in SYMBOLS}))
        archive = load(self.home/"data"/"us"/"closes"/(DAY+".json"),{})
        self.assertEqual(archive["collected_at"].keys(), SYMBOLS.keys())
        self.assertEqual(archive["series"], self.series)

    def test_change_of_day_never_mix_cached_rows(self):
        self.src.side_effect = lambda k,t: self.series[k][:-1] if k=="MSFT" else self.series[k]
        self.time.return_value = OPEN-timedelta(minutes=21)
        self.assertEqual(self.desk.tick(),60)
        self.assertEqual(self.desk.awaiting,["MSFT"])
        self.time.return_value = BEFORE+timedelta(days=1)
        updated = prices(day=NEXT)
        self.src.side_effect = lambda k,t: updated[k][:-1] if k=="AAPL" else updated[k]
        self.assertEqual(self.desk.tick(),300)
        self.assertEqual(self.desk.awaiting,["AAPL"])
        self.assertEqual(self.src.call_count,2*len(SYMBOLS))
        self.assertTrue(all(v[0][-1]["date"]==NEXT for v in self.desk.arrived.values()))
        self.collect.assert_not_called()

    def test_expired_details_come_from_original_decision_only(self):
        self.src.side_effect = lambda k,t:self.series[k]
        self.desk.tick()
        origin = deepcopy(self.desk.state["plan"])
        self.time.return_value = OPEN+timedelta(minutes=24)
        with patch("us_service.us.batch",return_value=quotes(self.series)):
            self.desk.tick()
        expired = self.desk.view()["missed"][0]
        self.assertEqual(expired["day"],NEXT)
        self.assertEqual(expired["orders"],origin["orders"])
        self.assertEqual(expired["open_bjt"],"2026-12-15 22:30")
        self.assertEqual(self.desk.state["status"],"expired")
        self.assertTrue(all(not items for items in self.desk.state["fills"].values()))
        tomorrow = BEFORE+timedelta(days=1)
        self.time.return_value = tomorrow
        updated = prices(day=NEXT)
        self.src.side_effect = lambda k,t:updated[k]
        self.collect.return_value=evidence(day=NEXT,at=tomorrow)
        self.replay.return_value={"end":NEXT}
        self.desk.tick()
        self.assertEqual(self.desk.view()["missed"][0],expired)
        self.assertEqual(self.desk.state["plan"]["day"],NEXT)
        self.assertEqual(self.desk.state["status"],"pending")
        self.assertEqual(self.desk.view()["live"]["last_checked"],"")
        self.assertEqual(self.desk.state["curve"],[])
        self.assertFalse((self.desk.root/"executions"/(NEXT+".json")).exists())

    def test_reopen_without_quote_keeps_verified_replay_and_only_executes_once(self):
        self.src.side_effect = lambda k,t:self.series[k]
        self.desk.tick()
        pending = self.desk.ledger.read_bytes()
        self.time.return_value = OPEN
        reopened = USDesk(self.home)
        with patch("us_service.us.batch",side_effect=ValueError("KO 开盘价尚不可用")):
            with self.assertRaisesRegex(ValueError,"KO"):
                reopened.tick()
        self.assertEqual(reopened.view()["history"],self.desk.history)
        self.assertEqual(reopened.ledger.read_bytes(),pending)
        self.assertEqual(reopened.state["status"],"pending")
        with patch("us_service.us.batch",return_value=quotes(self.series)):
            reopened.tick()
        confirmed = reopened.ledger.read_bytes()
        restarted = USDesk(self.home)
        with patch("us_service.us.batch",side_effect=TimeoutError):
            self.assertRaises(TimeoutError,restarted.tick)
        self.assertEqual(restarted.view()["history"],self.desk.history)
        self.assertEqual(restarted.state["status"],"executed")
        with patch("us_service.us.batch",return_value=quotes(self.series)):
            restarted.tick()
        self.assertEqual(restarted.ledger.read_bytes(),confirmed)
        self.assertEqual(restarted.view()["live"]["accounts"]["SPY"]["trades"],1)
        self.replay.assert_called_once()
        self.collect.assert_called_once()
        self.assertEqual(self.src.call_count,len(SYMBOLS))

    def test_quote_failure_never_rebuilds_missing_history_or_uses_wrong_archive(self):
        self.src.side_effect = lambda k,t:self.series[k]
        self.desk.tick()
        self.time.return_value = OPEN
        path = self.desk.root/"history"/(DAY+".json")
        close = self.desk.data/"closes"/(DAY+".json")
        ledger = self.desk.ledger.read_bytes()
        with patch("us_service.us.batch",side_effect=TimeoutError):
            for field in ("version","end","sha256"):
                with self.subTest(field=field):
                    dump(path,{**self.desk.history,field:"invalid"})
                    desk = USDesk(self.home)
                    with self.assertRaisesRegex(ValueError,"历史实验"):
                        desk.tick()
                    self.assertIsNone(desk.history)
            path.unlink()
            desk = USDesk(self.home)
            self.assertRaises(TimeoutError,desk.tick)
            self.assertIsNone(desk.history)
            self.assertFalse(path.exists())
            dump(path,self.desk.history)
            data = load(close,None)
            data["series"]["SPY"][-1]["close"] += 1
            dump(close,data)
            with self.assertRaisesRegex(ValueError,"归档摘要"):
                desk.tick()
            self.assertIsNone(desk.history)
        self.assertEqual(desk.ledger.read_bytes(),ledger)
        self.replay.assert_called_once()
        self.collect.assert_called_once()
        self.assertEqual(self.src.call_count,len(SYMBOLS))

    def test_same_error_logs_once_until_recovery(self):
        with patch.object(self.desk,"tick",side_effect=[ValueError("开盘未齐"),ValueError("开盘未齐"),
                ValueError("另一标的缺价"),KeyboardInterrupt()]), patch.object(self.desk.wake,"wait"), \
                patch("us_service.logging.exception") as log:
            self.assertRaises(KeyboardInterrupt,self.desk.run)
        self.assertEqual(log.call_count,2)
        self.assertEqual(self.desk.warning,"另一标的缺价")

    def test_previous_record_without_decision_cannot_infer_orders(self):
        state=live.empty()
        state["skipped"]=[NEXT]
        self.assertFalse(self.desk.missed(state)[0]["orders"])
        dump(self.desk.root/"decisions"/(DAY+".json"),
             dict(day=DAY,execute_on="2026-12-16",orders={"SPY":[1]},frozen_at=BEFORE.isoformat()))
        self.assertFalse(self.desk.missed(state)[0]["orders"])
