"""AMX 1% volume scan. Session times refer to the END of completed IST bars."""

import csv
from functools import lru_cache
import io
import json
import re
import time
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from breakout_candles import IST, OPEN, CLOSE, fetch_minutes, session_minutes
from ohlcv_fetcher import NSE_BHAVCOPY_URL, _build_ssl_context, read_nse_archive
from rvol_screener import NSE_PR_ZIP_URL


def archive_rows(url, prefix):
    raw = read_nse_archive(url, _build_ssl_context())
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        name = next(n for n in z.namelist() if n.lower().startswith(prefix) and n.lower().endswith('.csv'))
        with z.open(name) as f:
            for row in csv.DictReader(io.TextIOWrapper(f, encoding='utf-8-sig', errors='replace')):
                yield {k.strip(): (v or '').strip() for k, v in row.items() if k}


def make_watch(dates, history, caps, prices):
    """Use the actual last seven market dates, never extend across a missing bulk file."""
    window = sorted(set(dates))[-7:]
    if len(window) != 7 or any(day not in history for day in window):
        raise ValueError('Waiting for the seven bulk deal sessions')
    prior = window[-1]
    members = {}
    for day in window:
        for sym in set(history[day]):
            members.setdefault(sym, []).append(day)
    isins = {r['TckrSymb']: r['ISIN'] for r in prices
             if r['TradDt'] == prior and r['SctySrs'] in ('EQ', 'BE', 'BZ', 'SM', 'ST')
             and re.fullmatch('IN[A-Z0-9]{10}', r['ISIN'])}
    stocks = []
    for row in caps:
        sym = row['Symbol']
        if sym not in members or row['Series'] not in ('EQ', 'BE', 'BZ', 'SM', 'ST'):
            continue
        if datetime.strptime(row['Trade Date'], '%d %b %Y').date().isoformat() != prior:
            raise ValueError('Wrong MCAP date')
        mc = float(row['Market Cap(Rs.)'].replace(',', '')) / 1e7
        if mc <= 1000:
            continue
        size = int(row['Issue Size'].replace(',', ''))
        if size <= 0:
            raise ValueError(f'Invalid issue size for {sym}')
        stocks.append(dict(symbol=sym, issue_size=size, mcap_cr=round(mc, 2),
                           isin=isins.get(sym, ''), last_bulk=members[sym][-1],
                           bulk_days=len(members[sym])))
    if not any(s['isin'] for s in stocks):
        raise ValueError('No matching ISINs')
    return dict(as_of=prior, stocks=stocks)


def prepare_watch(folder, day):
    dates = json.loads((folder / 'market.json').read_text())['dates']
    if dates[-1] != day:
        raise ValueError('Market date mismatch')
    history = json.loads((folder / 'bulk_history.json').read_text())['symbol_dates']
    when = date.fromisoformat(day)
    caps = archive_rows(NSE_PR_ZIP_URL.format(dmy=when.strftime('%d%m%y')), 'mcap')
    prices = archive_rows(NSE_BHAVCOPY_URL.format(ymd=when.strftime('%Y%m%d')), 'bhavcopy')
    return make_watch(dates, history, caps, prices)


def first_volume(stock, bars):
    total, high, low, event = 0, None, None, None
    for stamp, _, hi, lo, volume, close in bars:
        if not volume:
            continue
        total += int(volume)
        if total * 100 >= stock['issue_size']:
            clock = (stamp + timedelta(minutes=1)).strftime('%H:%M')
            if event is None:
                event = {k: v for k, v in stock.items() if k != 'isin'}
                event.update(volume_at=clock, volume_price=close, volume=total,
                             volume_pct=round(100 * total / stock['issue_size'], 4))
            if high is not None and (close > high or close < low):
                event.update(range_at=clock, range_side='High' if close > high else 'Low',
                             range_price=close)
                break
        high = max(high or hi, hi)
        low = min(low or lo, lo)
    return event


def merge_volume(day, *snapshots):
    """Never lose a recorded crossing on an incomplete sweep, restart or quote refresh."""
    events = {}
    meta = {}
    for snap in snapshots:
        if not snap or snap.get('day') != day:
            continue
        if snap.get('checked_at', '') >= meta.get('checked_at', ''):
            meta = snap
        for event in snap.get('hits', []):
            sym = event['symbol']
            old = events.get(sym, {})
            first = event if event['volume_at'] < old.get('volume_at', '99:99') else old
            result = dict(first)
            for hit in (old, event):
                if hit.get('range_at', '99:99') < result.get('range_at', '99:99'):
                    for key in ('range_at', 'range_price', 'range_side'):
                        result[key] = hit[key]
            events[sym] = result
    return {**meta, 'day': day, 'hits': sorted(events.values(), key=lambda e: (e['volume_at'], e['symbol']))}


@lru_cache(maxsize=1)
def _retry_watch(prior, interval):
    try:
        return prepare_watch(Path(__file__).resolve().parent / 'docs/data', prior)
    except Exception as exc:
        print(f'Volume inputs pending: {exc}')
        return {}


def volume_sweep(scan, now, fetch=fetch_minutes):
    now = now.astimezone(IST)
    day = now.date().isoformat()
    watch = scan.get('volume_watch') or {}
    minute = now.hour * 60 + now.minute
    prior = scan.get('trade_date')
    if now.weekday() >= 5 or minute <= OPEN or not prior or prior >= day:
        return {}
    if not watch and 'volume_watch' in scan:
        watch = _retry_watch(prior, int(now.timestamp() // 900))
    if not watch.get('stocks') or watch.get('as_of') != prior:
        return {}
    stocks = watch['stocks']
    hits = []
    checked = 0

    def read(stock):
        try:
            bars = session_minutes(fetch(stock['isin']), now)
            if bars:
                return len(bars), first_volume(stock, bars)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 429):
                raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return 0, None

    with ThreadPoolExecutor(max_workers=4) as pool:
        for start in range(0, len(stocks), 4):
            try:
                results = list(pool.map(read, stocks[start:start+4]))
            except urllib.error.HTTPError:
                break
            for count, hit in results:
                if count and count >= min(CLOSE, minute) - OPEN - int(minute < CLOSE):
                    checked += 1
                if hit:
                    hits.append(hit)
            if start == 0 and len(results) == 4 and not any(n for n, _ in results):
                break
            if start + 4 < len(stocks):
                time.sleep(.4)
    return dict(day=day, as_of=watch['as_of'], checked_at=now.strftime('%H:%M:%S'),
                checked=checked, total=len(stocks), hits=hits)


def update_volume(scan, now, *feeds):
    day = now.astimezone(IST).date().isoformat()
    previous = merge_volume(day, *(feed.get('volume_scan') for feed in feeds))
    try:
        fresh = volume_sweep(scan, now)
    except Exception as exc:
        print(f'Volume scan failed, keeping previous hits: {exc}')
        return previous
    return merge_volume(day, previous, fresh)
