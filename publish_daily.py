"""Gate the evening Actions job and verify its outputs before committing them."""

import argparse
import csv
import io
import os
from datetime import datetime, time

from build_web_data import DOCS_DATA_DIR, IST, NSE_BULK_ARCHIVE_URL, _fetch_url_text
from nse_bulk_fetcher import _row_from_dict
from ohlcv_fetcher import _build_ssl_context, _download_bhavcopy_day
from trigger_history import read_snapshot, save_snapshot


def has_bulk(scan, day):
    return any(row["date"] == day for row in scan.get("bulk_deal_days", []))


def ready(now, published, manual=False):
    now = now.astimezone(IST)
    day = now.date().isoformat()
    if now.weekday() >= 5 or now.time() < time(17, 30):
        print("Outside the weekday evening window in India.")
        return False
    current = published.get("trade_date", "")
    if current > day or (not manual and current == day and has_bulk(published, day)):
        print(f"Already published for {current}.")
        return False

    # A holiday and a late release can both look like a missing Bhavcopy.
    # Never republish yesterday's close just to advance the update timestamp.
    if not _download_bhavcopy_day(now.date(), None, _build_ssl_context()):
        print(f"::warning::No NSE Bhavcopy available for {day}. Keeping the last scan.")
        return False

    # Bulk deals can arrive after the close. Don't hold back the main scan
    # past 19:30 IST. Only rebuild it again if the missing deals arrive.
    if now.time() < time(19, 30) or (current == day and not manual):
        raw = _fetch_url_text(NSE_BULK_ARCHIVE_URL) or ""
        deals = (_row_from_dict(row) for row in csv.DictReader(io.StringIO(raw)))
        if not any(deal and deal.trade_date == now.date() for deal in deals):
            print(f"Waiting for the {day} bulk deals file.")
            return False
    return True


def verify(folder, now):
    now = now.astimezone(IST)
    day = now.date().isoformat()
    scan = read_snapshot(folder / "latest.json")
    market = read_snapshot(folder / "market.json")
    ipo = read_snapshot(folder / "ipo_listed.json")
    if any(data.get("trade_date") != day for data in (scan, market, ipo)):
        raise ValueError(f"Daily files must all match {day}. Keeping the previous publication.")
    if not market.get("stocks") or not ipo.get("ipos") or not isinstance(scan.get("upper_circuit"), list):
        raise ValueError("Incomplete daily files.")
    if not has_bulk(scan, day):
        if now.time() < time(19, 30):
            raise ValueError("Bulk deals were not loaded. Retry on the next run.")
        print("::warning::Today's bulk deals are pending. Later runs will recheck them.")

    # Signal open tabs through the existing quote poll, preserving the
    # original quote timestamp and today's locked trigger history.
    path = folder / "live_quotes.json"
    feed = read_snapshot(path)
    if feed.get("trigger_date") != day:
        raise ValueError("The breakout history was not checkpointed for this session.")
    save_snapshot(path, {**feed, "scan_updated_ist": scan["updated_ist"]})
    print(f"Verified {day} with {len(market['stocks'])} market rows.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=("check", "verify"))
    args = parser.parse_args()
    now = datetime.now(IST)
    if args.step == "check":
        run = ready(now, read_snapshot(DOCS_DATA_DIR / "latest.json"),
                    manual=os.getenv("GITHUB_EVENT_NAME") == "workflow_dispatch")
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"run={str(run).lower()}", file=output)
    else:
        verify(DOCS_DATA_DIR, now)
