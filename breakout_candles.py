"""Recover first intraday crossings from completed NSE one-minute bars.

No trade price or exact second is inferred from OHLC. Live detections are
recorded independently by the quote monitor.
"""

import csv
import gzip
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
OPEN = 9 * 60 + 15
CLOSE = 15 * 60 + 30
INSTRUMENTS = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
CANDLES = "https://api.upstox.com/v3/historical-candle/intraday/NSE_EQ%7C{}/minutes/1"
HEADERS = {"Accept": "application/json", "User-Agent": "AMX-Screener/1.0"}


def watchlist_isins(symbols, nse_files, previous, refresh=True):
    """Build a small lookup with the daily scan, not on every live poll."""
    symbols = set(symbols)
    found = {s: previous[s] for s in symbols if s in previous}
    for path in nse_files:
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig", newline="") as f:
            for raw in csv.DictReader(f):
                row = {k.strip().upper(): (v or "").strip() for k, v in raw.items() if k}
                symbol = row.get("SYMBOL")
                if symbol in symbols and row.get("ISIN NUMBER"):
                    found[symbol] = row["ISIN NUMBER"]
    if refresh and symbols:
        try:
            req = urllib.request.Request(INSTRUMENTS, headers={"User-Agent": HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=15) as response:
                found.update(instrument_map(json.loads(gzip.decompress(response.read())), symbols))
        except (OSError, EOFError, ValueError, TypeError) as exc:
            print(f"Using available NSE identifiers. Instrument refresh failed: {exc}")
    return {s: found[s] for s in sorted(found) if re.fullmatch(r"IN[A-Z0-9]{10}", found[s])}


def instrument_map(rows, symbols):
    return {r["trading_symbol"]: r["isin"] for r in rows if isinstance(r, dict)
            and r.get("segment") == "NSE_EQ" and r.get("instrument_type") in ("EQ", "BE", "BZ")
            and r.get("trading_symbol") in symbols and re.fullmatch(r"IN[A-Z0-9]{10}", r.get("isin") or "")}


def fetch_minutes(isin):
    if not re.fullmatch(r"IN[A-Z0-9]{10}", isin):
        return []
    headers = dict(HEADERS)
    token = os.getenv("UPSTOX_ACCESS_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(CANDLES.format(isin), headers=headers)
    with urllib.request.urlopen(req, timeout=6) as response:
        payload = json.load(response)
    return payload["data"]["candles"] if payload.get("status") == "success" else []


def session_minutes(rows, now):
    """Require continuous coverage from 09:15 through the first cross.

    Zero-volume carry-forward bars occupy a minute but cannot trigger a signal.
    Ignore other sessions, incomplete minutes and the post-close auction.
    """
    now = now.astimezone(IST)
    end = min(CLOSE, now.hour * 60 + now.minute)
    indexed = {}
    for row in rows:
        try:
            stamp = datetime.fromisoformat(row[0])
            if stamp.tzinfo is None or stamp.second or stamp.microsecond:
                continue
            stamp = stamp.astimezone(IST)
            minute = stamp.hour * 60 + stamp.minute
            if stamp.date() != now.date() or not OPEN <= minute < end:
                continue
            op, hi, lo, close, vol = map(float, row[1:6])
            if not all(map(math.isfinite, (op, hi, lo, close, vol))):
                continue
            if not (0 < lo <= min(op, close) <= max(op, close) <= hi and vol >= 0):
                continue
            bar = (stamp, op, hi, lo, vol, close)
            if minute in indexed and indexed[minute] != bar:
                return []
            indexed[minute] = bar
        except (KeyError, ValueError, TypeError, IndexError, OverflowError):
            continue
    result = []
    for minute in range(OPEN, end):
        if minute not in indexed:
            break
        result.append(indexed[minute])
    return result


def crossing(bars, entry, *, upper=False):
    """Red Pause touches entry. Upper Circuit must exceed the first five-minute high."""
    for stamp, op, high, low, vol, _ in (bars[5:] if upper else bars):
        if vol and (high > entry if upper else high >= entry):
            return {"breakout_at": stamp.strftime("%I:%M %p IST"), "breakout_high": high,
                    "breakout_source": "Upstox 1m"}
    return {}


def scan_minutes(scan, now, fetch=fetch_minutes):
    """Read a complete morning-to-now history, including spikes between polls."""
    now = now.astimezone(IST)
    day = now.date().isoformat()
    result = {"trigger_date": day, "opens": {}, "ranges": {},
              "live_triggers": [], "uc_live_triggers": []}
    if (now.weekday() >= 5 or now.hour * 60 + now.minute <= OPEN
            or not scan.get("trade_date") or scan["trade_date"] >= day):
        return result
    ids = scan.get("trigger_isins", {})
    red = {row["symbol"]: row for row in scan.get("red_pause", [])}
    upper = {row["symbol"]: row for row in scan.get("upper_circuit", [])}
    symbols = sorted((red.keys() | upper.keys()) & ids.keys())

    def read(sym):
        try:
            return session_minutes(fetch(ids[sym]), now)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 429):
                raise
        except (OSError, TypeError, KeyError, ValueError, AttributeError):
            pass
        return []

    # Limit parallel requests and stop the sweep on throttling or an outage.
    with ThreadPoolExecutor(max_workers=4) as pool:
        for start in range(0, len(symbols), 4):
            batch = symbols[start:start+4]
            try:
                results = list(pool.map(read, batch))
            except urllib.error.HTTPError as exc:
                print(f"Minute data unavailable (HTTP {exc.code}). Keeping prior records.")
                break
            for sym, bars in zip(batch, results):
                if not bars or not bars[0][4]:
                    continue
                opening = bars[0][1]
                result["opens"][sym] = opening
                if sym in red:
                    row = red[sym]
                    entry = row["entry_above"]
                    if entry > 0 and opening <= entry * 1.05:
                        event = crossing(bars, entry)
                        if event:
                            result["live_triggers"].append({**row, **event})
                if sym in upper and len(bars) >= 5:
                    traded = [bar for bar in bars[:5] if bar[4]]
                    high, low = max(b[2] for b in traded), min(b[3] for b in traded)
                    result["ranges"][sym] = (high, low)
                    event = crossing(bars, high, upper=True)
                    if event:
                        result["uc_live_triggers"].append({
                            **upper[sym], **event, "orb_5m_high": high, "orb_5m_low": low,
                            "sl_pct": round(100 * (high - low) / high, 2),
                        })
            if start == 0 and len(batch) == 4 and not any(results):
                break
            if start + 4 < len(symbols):
                time.sleep(0.25)
    if symbols:
        print(f"Minute histories available for {len(result['opens'])}/{len(symbols)} watchlist stocks.")
    return result
