import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import publish_daily as daily
from trigger_history import read_snapshot, save_snapshot

NOW = datetime(2026, 12, 14, 18, 12, tzinfo=daily.IST)
DAY = NOW.date().isoformat()
STAMP = "14 Dec 2026, 06:13 PM IST"
BULK = ("Date,Symbol,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price\n"
        "14-Dec-2026,ABC,Example,BUY,5000,105\n")
SCAN = {"trade_date": DAY, "updated_ist": STAMP, "upper_circuit": [],
        "bulk_deal_days": [{"date": DAY}]}


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(daily, "_build_ssl_context"))
        self.bhav = self.enterContext(patch.object(daily, "_download_bhavcopy_day", return_value=[1]))
        self.bulk = self.enterContext(patch.object(daily, "_fetch_url_text", return_value=BULK))

    def test_early_weekend_and_duplicate_runs_skip_before_downloading(self):
        for when in (NOW.replace(hour=10), NOW.replace(day=13), NOW.replace(hour=0)):
            self.assertFalse(daily.ready(when, {}))
        self.assertFalse(daily.ready(NOW, SCAN))
        self.bhav.assert_not_called()
        self.assertTrue(daily.ready(NOW, SCAN, manual=True))

    def test_uses_ist_and_requires_today_bhavcopy_even_on_late_retry(self):
        self.assertTrue(daily.ready(NOW.astimezone(timezone.utc), {"trade_date": "2026-12-11"}))
        self.assertEqual(self.bhav.call_args.args[0], NOW.date())
        self.bhav.return_value = []
        self.assertFalse(daily.ready(NOW.replace(hour=21), {}))

    def test_late_bulk_does_not_block_close_or_cause_duplicate_publications(self):
        late = NOW.replace(hour=19, minute=30)
        missing = dict(SCAN, bulk_deal_days=[{"date":"2026-12-11"}])
        self.bulk.return_value = BULK.replace("14-Dec", "11-Dec")
        self.assertFalse(daily.ready(NOW, {}))
        self.assertTrue(daily.ready(late, {}))
        self.assertFalse(daily.ready(late, missing))
        self.bulk.return_value = BULK
        self.assertTrue(daily.ready(late, missing))
        self.assertFalse(daily.ready(late, SCAN))

    def test_verify_preserves_first_triggers_and_real_quote_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            feed = {"trigger_date": DAY, "updated_ist": "14 Dec 2026, 03:30:00 PM IST",
                    "live_triggers": [{"symbol":"ROTO","breakout_at":"12:23 PM IST"}]}
            save_snapshot(folder / "latest.json", SCAN)
            save_snapshot(folder / "market.json", {"trade_date": DAY, "stocks": [{}]})
            save_snapshot(folder / "ipo_listed.json", {"trade_date":"2026-12-11", "ipos":[{}]})
            path = folder / "live_quotes.json"
            save_snapshot(path, feed)
            with self.assertRaises(ValueError):
                daily.verify(folder, NOW)
            self.assertEqual(read_snapshot(path), feed)
            save_snapshot(folder / "ipo_listed.json", {"trade_date": DAY, "ipos": [{}]})
            daily.verify(folder, NOW)
            self.assertEqual(read_snapshot(path), dict(feed, scan_updated_ist=STAMP))
