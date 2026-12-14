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


class ArchiveTests(unittest.TestCase):
    @patch("ohlcv_fetcher.urllib.request.urlopen")
    def test_official_mirror_on_bad_zip_and_session_date_match(self, request):
        import io
        import zipfile
        from ohlcv_fetcher import _download_bhavcopy_day

        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("nse.csv", "TradDt,TckrSymb,SctySrs,ClsPric\n"
                             "2026-12-11,OLD,EQ,111\n2026-12-14,NEW,EQ,123\n")
        data.seek(0)
        request.side_effect = [io.BytesIO(b"<html>unavailable</html>"), data]
        rows = _download_bhavcopy_day(NOW.date(), None, None)
        self.assertEqual([(sym, bar.close) for sym, bar in rows], [("NEW", 123)])
        first, second = [call.args[0] for call in request.call_args_list]
        self.assertEqual(first.host, "nsearchives.nseindia.com")
        self.assertEqual(second.host, "archives.nseindia.com")
        self.assertEqual(first.selector, second.selector)

    @patch("ohlcv_fetcher.urllib.request.urlopen")
    def test_unavailable_files_do_not_look_like_successful_downloads(self, request):
        import io
        from ohlcv_fetcher import read_nse_archive
        request.side_effect = [TimeoutError(), io.BytesIO(b"<html>error</html>")]
        with self.assertRaises(OSError):
            read_nse_archive(daily.NSE_BULK_ARCHIVE_URL, None)
        self.assertEqual(request.call_count, 2)
