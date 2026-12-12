import csv
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import build_web_data as web
import ipo_subscriptions as ipo
from ohlcv_fetcher import Bar


def year_page(rows):
    payload = {"props": {"pageProps": {"screenerRows": rows}}}
    return f'<script type="application/json" id="__NEXT_DATA__">{json.dumps(payload)}</script>'


LISTED = date(2026, 9, 4)
ITEM = {"symbol": "ABC", "listing_date": LISTED, "company_name": "ABC Power Limited"}
KEY = "ABC|2026-09-04"
SOURCE = {"NSEcode": "ABC", "listing_date": "04 Sep 26", "qib": 51.28,
          "total_subscription": 23.56, "issue_price": 200}
SAVED = {"qib_sub": 51.28, "total_sub": 23.56, "issue_price": 200}


class SubscriptionTests(unittest.TestCase):
    def test_full_year_matches_ticker_and_date_beyond_first_page(self):
        other = dict(SOURCE, NSEcode="OTHER", company_name="ABC Power Limited", qib=100)
        old = dict(SOURCE, listing_date="04 Sep 25", qib=88)
        history = {}
        ipo.refresh(history, [ITEM], LISTED, lambda url: year_page([other] * 25 + [old, SOURCE]))
        self.assertEqual(history, {KEY: SAVED})

    def test_partial_data_fills_gaps_without_overwriting_saved_values(self):
        history = {KEY: {"qib_sub": 51.28, "issue_price": 200}}
        incoming = dict(SOURCE, qib=0, issue_price=None)
        ipo.refresh(history, [ITEM], LISTED, lambda url: year_page([incoming]))
        self.assertEqual(history, {KEY: SAVED})
        self.assertEqual(ipo.parse_year(year_page([dict(SOURCE, qib=0)]))[KEY]["qib_sub"], 0)

    def test_invalid_data_does_not_become_a_number(self):
        for raw in ("", "blocked", '<script id="__NEXT_DATA__">{</script>', year_page(None)):
            self.assertEqual(ipo.parse_year(raw), {})
        for v in ("--", "12%", "10-20", -1, True, float("nan"), float("inf")):
            row = dict(SOURCE, qib=v, total_subscription=None, issue_price=0)
            self.assertEqual(ipo.parse_year(year_page([row, None, {}])), {})

    def test_table_fallback_requires_full_name_and_recent_closing_date(self):
        def table(name, closed):
            return (f"<table><tr><th>Name</th><th>QIB</th><th>Closing Date</th></tr>"
                    f"<tr><td>{name} IPO</td><td>12.3x</td><td>{closed}</td></tr></table>")

        item = dict(ITEM, company_name="Triveni Power Transmission Limited")
        history = {}
        invalid = (table("Om Power Transmission", "01-09-2026")
                   + table("Triveni Power Transmission", "01-08-2026"))
        ipo.refresh(history, [item], LISTED, lambda url: invalid)
        self.assertEqual(history, {})
        ipo.refresh(history, [item], LISTED,
                    lambda url: table("Triveni Power Transmission", "01-09-2026"))
        self.assertEqual(history, {KEY: {"qib_sub": 12.3}})

    def test_offline_build_recovers_published_data_and_reuses_saved_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cache = folder / "cache.json"
            published = folder / "ipo_listed.json"
            prior = {**ITEM, **SAVED, "listing_date": LISTED.isoformat(), "segment": "Mainboard"}
            published.write_text(json.dumps({"ipos": [prior]}))
            bar = Bar(LISTED, 215, 225, 211, 220, 1000, rvol_100=1.1)
            with (patch.multiple(web, DOCS_DATA_DIR=folder, IPO_QIB_CACHE=cache,
                                 NSE_EQ_LIST_CACHE=folder/"eq.csv", NSE_SME_LIST_CACHE=folder/"sme.csv"),
                  patch.object(web, "_fetch_url_text", return_value=None),
                  patch.object(web, "load_cached_bars", return_value=[bar])):
                rows = web.build_ipo_listed_bundle(True, {}, {}, LISTED)
                self.assertEqual(rows[0]["gain_since_listing"], 10)
                self.assertEqual(json.loads(cache.read_text()), {KEY: SAVED})
                published.write_text(json.dumps({"ipos": [{**prior, "qib_sub": None}]}))
                rows = web.build_ipo_listed_bundle(True, {}, {}, LISTED)
                self.assertEqual(rows[0]["qib_sub"], 51.28)

    def test_guard_rejects_empty_output_or_lost_values(self):
        with self.assertRaises(ValueError):
            ipo.validate([{**ITEM, "qib_sub": None}], {})
        with self.assertRaises(ValueError):
            ipo.validate([{**ITEM, **SAVED, "total_sub": None}], {KEY: SAVED})

    def test_published_json_csv_and_tracked_cache_agree(self):
        payload = json.loads((web.DOCS_DATA_DIR / "ipo_listed.json").read_text())
        rows = payload["ipos"]
        cache = json.loads(web.IPO_QIB_CACHE.read_text())
        ipo.validate(rows, cache)
        stats = payload["stats"]
        self.assertEqual(len(rows), stats["total_count"])
        self.assertEqual(sum((r["qib_sub"] or 0) >= 50 for r in rows), stats["high_qib_count"])
        with (web.DOCS_DATA_DIR / "ipo_listed.csv").open(newline="", encoding="utf-8") as f:
            for row, export in zip(rows, csv.DictReader(f), strict=True):
                self.assertEqual(row["symbol"], export["Symbol"])
                self.assertEqual(row["listing_date_disp"], export["Listing_Date"])
                qib = row["qib_sub"]
                self.assertEqual(export["QIB_Sub_x"], "" if qib is None else f"{qib}x")
                self.assertEqual(export["Gain_Since_Listing_Pct"], f"{row['gain_since_listing']}%")


if __name__ == "__main__":
    unittest.main()
