"""AMX 1% and 10% volume scan. Session times refer to the END of completed IST bars."""

import csv
from functools import lru_cache
import io
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from breakout_candles import IST, OPEN, CLOSE, fetch_minutes, session_minutes, watchlist_isins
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
    complete = len(window) == 7 and all(history.get(day) for day in window)
    prior = window[-1]
    members = {}
    for day in window:
        for sym in set(history.get(day) or []):
            members.setdefault(sym, []).append(day)
    isins = {r['TckrSymb']: r['ISIN'] for r in prices
             if r['TradDt'] == prior and r['SctySrs'] in ('EQ', 'BE', 'BZ', 'SM', 'ST')
             and re.fullmatch('IN[A-Z0-9]{10}', r['ISIN'])}
    stocks = []
    for row in caps:
        sym = row['Symbol']
        if row['Series'] not in ('EQ', 'BE', 'BZ', 'SM', 'ST'):
            continue
        if datetime.strptime(row['Trade Date'], '%d %b %Y').date().isoformat() != prior:
            raise ValueError('Wrong MCAP date')
        mc = float((row['Market Cap(Rs.)'] or '0').replace(',', '')) / 1e7
        if mc <= 1000:
            continue
        size = int(row['Issue Size'].replace(',', ''))
        if size <= 0:
            raise ValueError(f'Invalid issue size for {sym}')
        deals = members.get(sym, [])
        stocks.append(dict(symbol=sym, issue_size=size, mcap_cr=round(mc, 2),
                           isin=isins.get(sym, ''), last_bulk=deals[-1] if deals else None,
                           bulk_days=len(deals), bulk_complete=complete))
    if not any(s['isin'] for s in stocks):
        raise ValueError('No matching ISINs')
    return dict(as_of=prior, stocks=stocks)


def prepare_watch(folder, day):
    dates = json.loads((folder / 'market.json').read_text())['dates']
    if dates[-1] != day:
        raise ValueError('Market date mismatch')
    try:
        history = json.loads((folder / 'bulk_history.json').read_text()).get('symbol_dates', {})
    except (ValueError, OSError):
        history = {}
    when = date.fromisoformat(day)
    caps = archive_rows(NSE_PR_ZIP_URL.format(dmy=when.strftime('%d%m%y')), 'mcap')
    prices = archive_rows(NSE_BHAVCOPY_URL.format(ymd=when.strftime('%Y%m%d')), 'bhavcopy')
    watch = make_watch(dates, history, caps, prices)
    missing = {r['symbol'] for r in watch['stocks'] if not r['isin']}
    if missing:
        ids = watchlist_isins(missing, [], {})
        for stock in watch['stocks']:
            if stock['symbol'] in ids:
                stock['isin'] = ids[stock['symbol']]
    return watch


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
            # The 10% test is cumulative and independent of the price range.
            if 'ten_at' not in event and total * 10 >= stock['issue_size']:
                event.update(ten_at=clock, ten_price=close, ten_volume=total,
                             ten_pct=round(100 * total / stock['issue_size'], 4))
            if 'range_at' not in event and high is not None and (close > high or close < low):
                event.update(range_at=clock, range_side='High' if close > high else 'Low',
                             range_price=close)
            if 'ten_at' in event and 'range_at' in event:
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
            if event.get('bulk_complete') or 'bulk_complete' not in result:
                for key in ('last_bulk', 'bulk_days', 'bulk_complete'):
                    if key in event:
                        result[key] = event[key]
            for hit in (old, event):
                if hit.get('ten_at', '99:99') < result.get('ten_at', '99:99'):
                    for key in ('ten_at', 'ten_price', 'ten_volume', 'ten_pct'):
                        result[key] = hit[key]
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


def batch_volumes(stocks, day):
    # This feed can be delayed. It only prioritises candle requests, never creates a hit.
    tickers = ['NSE:' + s['symbol'] for s in stocks]
    body = json.dumps({'symbols': {'tickers': tickers}, 'columns': ['volume', 'time'],
                       'range': [0, len(tickers)]}).encode()
    req = urllib.request.Request('https://scanner.tradingview.com/india/scan', data=body,
                                 headers={'Content-Type': 'application/json', 'Accept': 'application/json',
                                          'User-Agent': 'AMX-Screener/1.0'})
    with urllib.request.urlopen(req, timeout=8) as response:
        rows = json.load(response)['data']
    volumes = {}
    for row in rows:
        volume, timestamp = row['d']
        if not isinstance(volume, (int, float)) or not isinstance(timestamp, (int, float)):
            continue
        if volume >= 0 and datetime.fromtimestamp(timestamp, IST).date().isoformat() == day:
            volumes[row['s'].removeprefix('NSE:')] = volume
    return volumes


def candle_queue(stocks, volumes, previous, limit):
    """Prioritise near-crossings. Always reserve capacity for the wider market."""
    locked = {e['symbol']: e for e in previous.get('hits', [])}
    complete = {sym for sym, hit in locked.items() if hit.get('range_at') and hit.get('ten_at')}
    eligible = [s for s in stocks if s.get('isin') and s['symbol'] not in complete]
    if len(eligible) <= limit:
        return eligible
    cursor = previous.get('cursor', '')
    hot_cursor = str(previous.get('hot_cursor', ''))
    eligible.sort(key=lambda s: (s['symbol'] <= cursor, s['symbol']))
    # If the batch is down, work through all names with the same rotating cursor.
    if not volumes:
        return eligible[:limit]
    def ratio(stock):
        return 100 * volumes.get(stock['symbol'], 0) / stock['issue_size']
    urgent = [s for s in eligible if
              (ratio(s) >= 10 and not locked.get(s['symbol'], {}).get('ten_at'))
              or (ratio(s) >= 1 and s['symbol'] not in locked)]
    hot = [s for s in eligible if s['symbol'] not in volumes or s['symbol'] in locked or ratio(s) >= .8]
    hot.sort(key=lambda s: (s['symbol'] <= hot_cursor, s['symbol']))
    # Deduplicate without weighting repeated deals or changing symbol order.
    priority = list(dict.fromkeys(s['symbol'] for s in urgent + hot))[:limit * 3 // 4]
    by_sym = {s['symbol']: s for s in eligible}
    ordered = [by_sym.pop(sym) for sym in priority]
    return (ordered + list(by_sym.values()))[:limit]


def volume_sweep(scan, now, fetch=fetch_minutes, previous=None, batch=batch_volumes, limit=36):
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
    universe = watch['stocks']
    previous = previous if previous and previous.get('day') == day else {}
    volumes = {}
    if len(universe) > limit:
        try:
            volumes = batch(universe, day)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, AttributeError) as exc:
            print(f'Batch volumes unavailable. Using rotating candle checks: {exc}')
    stocks = candle_queue(universe, volumes, previous, limit)
    hits = []
    covered = {s['symbol'] for s in universe if s['symbol'] in volumes}
    checked = 0
    cursor = previous.get('cursor', '')
    hot_cursor = str(previous.get('hot_cursor', ''))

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

    failures = 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        for start in range(0, len(stocks), 4):
            try:
                results = list(pool.map(read, stocks[start:start+4]))
            except urllib.error.HTTPError:
                break
            for stock, (count, hit) in zip(stocks[start:start+4], results):
                cursor = stock['symbol']
                if volumes and (cursor not in volumes or volumes[cursor] * 100 >= .8 * stock['issue_size']):
                    hot_cursor = cursor
                if count and count >= min(CLOSE, minute) - OPEN - int(minute < CLOSE):
                    checked += 1
                    covered.add(stock['symbol'])
                if hit:
                    hits.append(hit)
            failures = 0 if any(n for n, _ in results) else failures + 1
            if failures >= 3:
                break
            if start + 4 < len(stocks):
                time.sleep(.4)
    return dict(day=day, as_of=watch['as_of'], checked_at=now.strftime('%H:%M:%S'),
                checked=len(covered), total=len(universe), hits=hits, minute_checks=checked,
                cursor=cursor, hot_cursor=hot_cursor)


def update_volume(scan, now, *feeds):
    day = now.astimezone(IST).date().isoformat()
    previous = merge_volume(day, *(feed.get('volume_scan') for feed in feeds))
    try:
        fresh = volume_sweep(scan, now, previous=previous, limit=160)
    except Exception as exc:
        print(f'Volume scan failed, keeping previous hits: {exc}')
        return previous
    return merge_volume(day, previous, fresh)
