from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import live_monitor
import live_server
from breakout_candles import IST, crossing, instrument_map, scan_minutes, session_minutes
from trigger_history import merge_triggers, read_snapshot

OPEN = datetime(2026, 12, 14, 9, 15, tzinfo=IST)
END = OPEN.replace(hour=15, minute=35)
DAY = OPEN.date().isoformat()
SCAN = {
    "trade_date": "2026-12-11",
    "trigger_isins": {"ROTO": "INE535D01037", "IVALUE": "INE056801025"},
    "red_pause": [
        {"symbol": "ROTO", "entry_above": 78.08, "sl_below": 73.98, "mcap_cr": 1405, "sl_pct": 5.25},
        {"symbol": "IVALUE", "entry_above": 304.58, "sl_below": 279.26, "mcap_cr": 1566, "sl_pct": 8.31},
    ],
}
OBSERVED = {"trigger_date": DAY, "live_triggers": [
    {"symbol":"ROTO", "entry_above":78.08, "triggered_at":"01:05 PM IST", "ltp":80.12},
    {"symbol":"IVALUE", "entry_above":304.58, "triggered_at":"10:58 AM IST", "ltp":325},
]}


def bar(index, op=75, high=76, low=74, close=75, volume=50):
    return [(OPEN + timedelta(minutes=index)).isoformat(), op, high, low, close, volume, 0]


def sample(isin):
    if isin == SCAN["trigger_isins"]["IVALUE"]:
        return [bar(0, 305, 307.13, 299.47, 301.31)]
    rows = [bar(n) for n in range(188)]
    rows.extend([bar(188, 77.79, 78.49, 77.79, 78.18), bar(189, 78.05, 78.17, 77.5, 77.75)])
    return rows[::-1]


class CandleTests(unittest.TestCase):
    def test_replay_before_pullback_and_above_entry_open_no_fake_detection(self):
        replay = scan_minutes(SCAN, END, sample)
        history = merge_triggers(DAY, replay)
        ivalue, roto = history["live_triggers"]
        self.assertEqual(ivalue["breakout_at"], "09:15 AM IST")
        self.assertEqual(roto["breakout_at"], "12:23 PM IST")
        self.assertIsNone(roto["triggered_at"])
        self.assertIsNone(roto["trigger_price"])
        # Merge order and another update must not move either timestamp or quote price.
        for sources in ((OBSERVED, replay), (replay, OBSERVED), (history, OBSERVED, replay)):
            merged = merge_triggers(DAY, *sources)
            self.assertEqual([(r["breakout_at"], r["triggered_at"], r["trigger_price"])
                              for r in merged["live_triggers"]],
                             [("09:15 AM IST","10:58 AM IST",325), ("12:23 PM IST","01:05 PM IST",80.12)])
        self.assertEqual(merge_triggers("2026-12-15", replay)["live_triggers_count"], 0)

    def test_reject_partial_wrong_day_missing_minutes_and_zero_volume(self):
        cross = bar(2, high=90)
        for rows in ([cross], [bar(0),cross], [bar(0),bar(1),bar(2,high=90,volume=0)],
                     [bar(0),bar(1),bar(2,high=90,low=89)], [bar(0),bar(1440,high=90)],
                     [bar(0),bar(1),bar(1,high=95)], [bar(-1,high=90),bar(375,high=90)]):
            self.assertEqual(crossing(session_minutes(rows, END), 78), {})
        self.assertFalse(crossing(session_minutes([bar(0),bar(1),cross], OPEN+timedelta(minutes=2,seconds=59)),78))
        bars = session_minutes([bar(0),bar(1),bar(2,high=78)],END)
        self.assertEqual(crossing(bars,78)["breakout_at"],"09:17 AM IST")

    def test_actual_open_gap_filter_scan_date_and_outage(self):
        for op, count in [(105,1), (105.01,0)]:
            scan = {**SCAN,"red_pause":[dict(SCAN["red_pause"][0],entry_above=100)]}
            result = scan_minutes(scan, END, lambda _: [bar(0,op,110,99,100)])
            self.assertEqual(len(result["live_triggers"]), count)
        for now in (OPEN, END - timedelta(days=3), END + timedelta(days=5)):
            scan_minutes(SCAN, now, lambda _:self.fail("not a valid session"))
        with patch("builtins.print"):
            result = scan_minutes(SCAN, END, lambda _: (_ for _ in ()).throw(TimeoutError()))
        self.assertEqual(merge_triggers(DAY, OBSERVED, result)["live_triggers_count"], 2)

    def test_upper_circuit_strictly_above_verified_range_after_five_minutes(self):
        scan = {**SCAN, "red_pause": [], "upper_circuit": [{"symbol":"ROTO"}]}
        rows = [bar(i) for i in range(5)]
        rows[1] = bar(1,high=83,low=70)
        rows.extend([bar(5,high=83),bar(6,high=84)])
        recovered = scan_minutes(scan, END, lambda _: rows)
        self.assertEqual(recovered["ranges"]["ROTO"], (83,70))
        hit, = recovered["uc_live_triggers"]
        self.assertEqual(hit["breakout_at"], "09:21 AM IST")
        wrong = {"trigger_date":DAY, "uc_live_triggers":[{"symbol":"ROTO", "orb_5m_high":77,
                 "orb_5m_low":77, "triggered_at":"11:56:35 AM IST", "ltp":78}]}
        flagged = merge_triggers(DAY, wrong, scan_minutes(scan, END, lambda _: rows[:6]))
        self.assertTrue(flagged["uc_live_triggers"][0]["range_mismatch"])
        self.assertNotIn("breakout_at",flagged["uc_live_triggers"][0])

    def test_replay_preserves_quote_age_and_restart_with_no_telegram(self):
        stored = {**OBSERVED, "quotes":{}, "updated_ist":"14 Dec 2026, 01:05:39 PM IST"}
        with (tempfile.TemporaryDirectory() as tmp,
              patch.multiple(live_server,_LIVE_PAYLOAD=stored,_CANDLE_DATA={},
                             LIVE_QUOTES_JSON=Path(tmp)/"snapshot.json"),
              patch.object(live_server, "scan_minutes", return_value=scan_minutes(SCAN, END, sample)),
              patch.object(live_monitor, "_send_telegram") as send):
            live_server._refresh_candles(SCAN, END)
            saved = read_snapshot(live_server.LIVE_QUOTES_JSON)
            self.assertEqual(saved["updated_ist"], stored["updated_ist"])
            self.assertEqual(saved["live_triggers"][1]["breakout_at"], "12:23 PM IST")
            self.assertEqual(merge_triggers(DAY, saved, OBSERVED)["live_triggers"], saved["live_triggers"])
            send.assert_not_called()

    def test_instrument_matches_exact_nse_equity(self):
        rows = [dict(trading_symbol="ROTO", segment=seg, isin=isin, instrument_type="EQ")
                for seg,isin in [("NSE_EQ","INE535D01037"),("BSE_EQ","INE000000000")]]
        self.assertEqual(instrument_map(rows,{"ROTO"}),{"ROTO":"INE535D01037"})


if __name__ == "__main__":
    unittest.main()
