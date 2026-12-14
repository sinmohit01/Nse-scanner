import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import live_monitor as monitor
import live_server as server
from trigger_history import merge_triggers, read_snapshot, save_snapshot

NOW = datetime(2026, 12, 14, 10, 30, 5, tzinfo=monitor.IST)
DAY = NOW.date().isoformat()
RED = dict(symbol="EXAMPLE", entry_above=100, sl_below=95, sl_pct=5, mcap_cr=4000, close=99)
UC = dict(symbol="EXAMPLE", mcap_cr=4000, close=99)
SCAN = {"red_pause": [RED], "upper_circuit": [UC]}
ANGEL = SimpleNamespace(is_configured=False)


def quotes(price):
    return {"EXAMPLE": dict(ltp=price, open=99, low=96, high=price, volume=10,
                            chg_pct=price - 99, received_at=NOW.timestamp())}


class TriggerHistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.snapshot = root / "live_quotes.json"
        scan = root / "latest.json"
        scan.write_text(json.dumps(SCAN))
        self.enterContext(patch.multiple(monitor, DOCS_DATA_DIR=root, LATEST_JSON=scan,
                                        LIVE_QUOTES_JSON=self.snapshot,
                                        ALERT_STATE_FILE=root/"sent.json", UC_ORB_STATE_FILE=root/"orb.json"))
        self.enterContext(patch.multiple(server, LIVE_QUOTES_JSON=self.snapshot, _LIVE_PAYLOAD={}))
        self.send = self.enterContext(patch.object(monitor, "_send_telegram", return_value=True))
        self.clock = self.enterContext(patch.object(server, "datetime"))
        self.clock.now.return_value = NOW
        monitor._save_uc_orb_state(DAY, {"EXAMPLE": {"high": 101, "low": 96, "locked": True}})

    def observe(self, price, minute=0):
        self.clock.now.return_value = NOW + timedelta(minutes=minute)
        server._evaluate_and_store(SCAN, quotes(price) if price else {}, "TEST", 1, ANGEL)
        return server._LIVE_PAYLOAD

    def test_pullback_stop_quote_loss_and_recross_keep_first_hit_for_each_setup(self):
        red = self.observe(100)
        self.assertEqual(red["live_triggers_count"], 1)
        self.assertEqual(red["uc_live_triggers_count"], 0)
        both = self.observe(103, 1)
        self.assertEqual(both["uc_live_triggers_count"], 1)
        self.assertEqual(both["live_triggers"][0]["trigger_price"], 100)
        self.assertEqual(both["uc_live_triggers"][0]["trigger_price"], 103)
        for minute, price in enumerate([98, 90, None, 105], start=2):
            result = self.observe(price, minute)
            self.assertEqual(result["live_triggers"], red["live_triggers"])
            self.assertEqual(result["uc_live_triggers"], both["uc_live_triggers"])
            if price:
                self.assertEqual(result["quotes"]["EXAMPLE"]["ltp"], price)
            else:
                self.assertFalse(result["is_market_live"])
        self.assertEqual(self.send.call_count, 2)

    def test_restart_recovers_first_candle_and_does_not_repeat_alerts(self):
        first = self.observe(103)
        server._LIVE_PAYLOAD = {}
        monitor._save_uc_orb_state(DAY, {})
        monitor._save_sent_alerts(DAY, set())
        server._load_initial_state()
        second = self.observe(97, 20)
        self.assertEqual(second["uc_live_triggers"], first["uc_live_triggers"])
        self.assertEqual(second["quotes"]["EXAMPLE"]["orb_5m_high"], 101)
        self.observe(107, 21)
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.observe(98, 1440)["live_triggers"], [])
        self.assertEqual(server._LIVE_PAYLOAD["uc_live_triggers"], [])

    def test_cold_actions_run_keeps_render_hits_and_local_snapshot_while_offline(self):
        first = self.observe(103)
        save_snapshot(self.snapshot, {})
        with (patch.object(monitor, "datetime") as clock,
              patch.object(monitor, "fetch_google_finance_quotes", return_value={}),
              patch.object(monitor, "render_history", side_effect=[first, {}])):
            clock.now.return_value = NOW + timedelta(minutes=30)
            for _ in range(2):
                monitor.run_once(ANGEL, sync_render=True)
                saved = read_snapshot(self.snapshot)
                self.assertEqual(saved["live_triggers"], first["live_triggers"])
                self.assertEqual(saved["uc_live_triggers"], first["uc_live_triggers"])
                self.assertEqual(saved["quotes"], {})

    def test_migration_preserves_earliest_same_day_observation_only(self):
        legacy = {"updated_ist": "14 Dec 2026, 10:30:00 AM IST", "is_market_live": True,
                  "live_triggers": [{"symbol": "A", "ltp": 100, "triggered_at": "10:30 AM IST"}]}
        newer = {"trigger_date": DAY,
                 "live_triggers": [{"symbol": "A", "ltp": 104, "triggered_at": "01:00:00 PM IST"}]}
        self.assertEqual(merge_triggers(DAY, newer, legacy)["live_triggers"][0]["trigger_price"], 100)
        self.assertEqual(merge_triggers("2026-12-15", newer, legacy)["live_triggers_count"], 0)
        self.assertEqual(merge_triggers(DAY, {**legacy, "is_market_live": False})["live_triggers_count"], 0)

    def test_no_false_events_on_eod_startup_or_gap_above_limit(self):
        for now, eod in [(NOW.replace(hour=18), False), (NOW, True)]:
            result = monitor.evaluate_triggers(SCAN, quotes(110), now, ANGEL, {}, eod)
            self.assertEqual(result["live_triggers_count"] + result["uc_live_triggers_count"], 0)
        gap = quotes(112)
        gap["EXAMPLE"]["open"] = 106
        result = monitor.evaluate_triggers({"red_pause":[RED]}, gap, NOW, ANGEL, {})
        self.assertEqual(result["live_triggers_count"], 0)
        self.send.assert_not_called()

    def test_dropped_quotes_expire_individually(self):
        current = server._merge_quotes({}, quotes(103), {"EXAMPLE"}, 100)
        self.assertEqual(server._merge_quotes(current, {}, {"EXAMPLE"}, 279), current)
        self.assertEqual(server._merge_quotes(current, {}, {"EXAMPLE"}, 280), {})
