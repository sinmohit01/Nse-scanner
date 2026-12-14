"""
OHLCV Daily Price Fetcher & Technical Indicator Engine (Pure Python Stdlib).

Supports two live NSE daily price sources with automatic local CSV caching
in `data/ohlcv/<SYMBOL>.csv`:
1. Official NSE Daily UDiFF Equity Bhavcopy Archives (`nsearchives.nseindia.com`) —
   100% official exchange OHLCV for all NSE EQ/BE/SM stocks with zero rate limits.
2. Yahoo Finance v8 Chart API fallback (`<SYMBOL>.NS`) with cookie+crumb session.

Computes 10-EMA, 20-EMA, 50-SMA, 200-SMA, 20-day average volume, and
20-day average daily turnover (Rs Cr).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import csv
import http.client
import http.cookiejar
import io
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from config import OHLCV_CACHE_DIR

YF_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

NSE_BHAVCOPY_URL = (
    "https://nsearchives.nseindia.com/content/cm/"
    "BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip"
)

_WARN_COUNT = 0
_YF_SESSION: Optional[Tuple[urllib.request.OpenerDirector, str]] = None


def _build_ssl_context() -> ssl.SSLContext:
    for cafile in ("/etc/ssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem"):
        if Path(cafile).exists():
            return ssl.create_default_context(cafile=cafile)
    return ssl.create_default_context()


@dataclass
class Bar:
    trade_date: date
    open: float
    high: float
    low: float
    close: float
    volume: int
    ema10: Optional[float] = None
    ema20: Optional[float] = None
    sma50: Optional[float] = None
    sma200: Optional[float] = None
    avg_vol20: Optional[float] = None
    avg_vol100: Optional[float] = None
    rvol_100: Optional[float] = None
    avg_turnover20_cr: Optional[float] = None

    @property
    def range_position(self) -> float:
        rng = self.high - self.low
        if rng <= 0:
            return 0.5
        return (self.close - self.low) / rng


def compute_indicators(bars: List[Bar]) -> List[Bar]:
    """Attach EMA10, EMA20, SMA50, SMA200, AvgVol20, AvgVol100, RVOL_100, and AvgTurnover20_Cr."""
    if not bars:
        return bars

    bars.sort(key=lambda b: b.trade_date)
    closes: List[float] = []
    vols: List[int] = []
    turnovers: List[float] = []

    ema10: Optional[float] = None
    ema20: Optional[float] = None
    k10 = 2.0 / (10 + 1)
    k20 = 2.0 / (20 + 1)

    for i, b in enumerate(bars):
        closes.append(b.close)
        vols.append(b.volume)
        turnovers.append((b.close * b.volume) / 1e7)

        if ema10 is None:
            if i + 1 == 10:
                ema10 = sum(closes[-10:]) / 10.0
        else:
            ema10 = b.close * k10 + ema10 * (1.0 - k10)

        if ema20 is None:
            if i + 1 == 20:
                ema20 = sum(closes[-20:]) / 20.0
        else:
            ema20 = b.close * k20 + ema20 * (1.0 - k20)

        b.ema10 = ema10
        b.ema20 = ema20
        b.sma50 = (sum(closes[-50:]) / 50.0) if i + 1 >= 50 else None
        b.sma200 = (sum(closes[-200:]) / 200.0) if i + 1 >= 200 else None

        if i >= 20:
            b.avg_vol20 = sum(vols[i - 20 : i]) / 20.0
            b.avg_turnover20_cr = sum(turnovers[i - 20 : i]) / 20.0
        elif i >= 5:
            b.avg_vol20 = sum(vols[:i]) / float(i)
            b.avg_turnover20_cr = sum(turnovers[:i]) / float(i)

        # 100-Day Relative Volume (matches TradingView 1D Anchor + Length 100)
        if i >= 100:
            b.avg_vol100 = sum(vols[i - 100 : i]) / 100.0
        elif i >= 20:
            b.avg_vol100 = sum(vols[:i]) / float(i)
        if b.avg_vol100 and b.avg_vol100 > 0:
            b.rvol_100 = b.volume / b.avg_vol100

    return bars


def _cache_path(symbol: str, cache_dir: Path = OHLCV_CACHE_DIR) -> Path:
    safe = symbol.upper().replace("/", "_").replace("&", "_")
    return cache_dir / f"{safe}.csv"


def load_cached_bars(symbol: str, cache_dir: Path = OHLCV_CACHE_DIR) -> List[Bar]:
    path = _cache_path(symbol, cache_dir)
    if not path.exists():
        return []
    bars: List[Bar] = []
    with open(path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            try:
                bars.append(
                    Bar(
                        trade_date=datetime.strptime(r["date"], "%Y-%m-%d").date(),
                        open=float(r["open"]),
                        high=float(r["high"]),
                        low=float(r["low"]),
                        close=float(r["close"]),
                        volume=int(float(r["volume"])),
                    )
                )
            except (KeyError, ValueError):
                continue
    return compute_indicators(bars)


def save_cached_bars(symbol: str, bars: List[Bar], cache_dir: Path = OHLCV_CACHE_DIR) -> None:
    path = _cache_path(symbol, cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "open", "high", "low", "close", "volume"])
        for b in sorted(bars, key=lambda x: x.trade_date):
            w.writerow([
                b.trade_date.strftime("%Y-%m-%d"),
                f"{b.open:.2f}",
                f"{b.high:.2f}",
                f"{b.low:.2f}",
                f"{b.close:.2f}",
                b.volume,
            ])


# ---------------------------------------------------------------------------
# Primary Source: Official NSE Daily UDiFF Equity Bhavcopy Archives
# ---------------------------------------------------------------------------

def read_nse_archive(url: str, ctx: ssl.SSLContext, timeout: int = 15) -> bytes:
    """Try the same file on both NSE archives, rejecting HTML and invalid ZIPs."""
    primary = "https://nsearchives.nseindia.com/"
    if not url.startswith(primary):
        raise ValueError("Not an NSE archive URL")
    errors = []
    for host in (primary, "https://archives.nseindia.com/"):
        req = urllib.request.Request(host + url[len(primary):], headers=YF_HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as response:
                raw = response.read()
            if url.lower().endswith(".zip"):
                if not zipfile.is_zipfile(io.BytesIO(raw)):
                    raise ValueError("invalid ZIP")
            elif not raw.strip() or raw.lstrip().startswith(b"<"):
                raise ValueError("expected a CSV file")
            return raw
        except (OSError, http.client.HTTPException, ValueError) as exc:
            errors.append(f"{req.host}: {exc}")
    raise OSError(", ".join(errors))


def _download_bhavcopy_day(
    dt: date,
    target_symbols: Optional[Set[str]],
    ctx: ssl.SSLContext,
) -> List[Tuple[str, Bar]]:
    """Download one day's NSE UDiFF Bhavcopy ZIP and extract matching symbols."""
    url = NSE_BHAVCOPY_URL.format(ymd=dt.strftime("%Y%m%d"))
    try:
        raw_zip = read_nse_archive(url, ctx, timeout=12)
    except OSError as exc:
        if dt == date.today():
            print(f"::warning::Bhavcopy {dt} unavailable on NSE archives ({exc})")
        return []

    out: List[Tuple[str, Bar]] = []
    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
            csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
            if not csv_names:
                return []
            with zf.open(csv_names[0]) as f:
                text_stream = io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace")
                reader = csv.DictReader(text_stream)
                for rec in reader:
                    if rec.get("TradDt") and rec["TradDt"].strip() != dt.isoformat():
                        continue
                    sym = (rec.get("TckrSymb") or rec.get("SYMBOL") or "").strip().upper()
                    if not sym:
                        continue
                    if target_symbols is not None and sym not in target_symbols:
                        continue
                    srs = (rec.get("SctySrs") or rec.get("SERIES") or "").strip().upper()
                    if srs not in ("EQ", "BE", "BZ", "SM", "ST", ""):
                        continue
                    try:
                        o = float(rec.get("OpnPric") or rec.get("OPEN") or 0)
                        h = float(rec.get("HghPric") or rec.get("HIGH") or 0)
                        l = float(rec.get("LwPric") or rec.get("LOW") or 0)
                        c = float(rec.get("ClsPric") or rec.get("CLOSE") or 0)
                        v = int(float(rec.get("TtlTradgVol") or rec.get("TOTTRDQTY") or 0))
                    except ValueError:
                        continue
                    if c <= 0:
                        continue
                    out.append((sym, Bar(dt, o, h, l, c, v)))
    except Exception:
        return []
    return out


def sync_ohlcv_from_nse_bhavcopy(
    symbols: Set[str],
    start_date: date,
    end_date: date,
    cache_dir: Path = OHLCV_CACHE_DIR,
    max_workers: int = 12,
) -> Dict[str, List[Bar]]:
    """
    Download official NSE daily Bhavcopies across [start_date - 110d, end_date]
    in parallel and cache per-symbol OHLCV CSVs in `data/ohlcv/`.
    (110 calendar days padding ensures 50-DMA & 20D avg volume are ready from day 1.)
    """
    # Check which symbols already have sufficient cache
    padded_start = start_date - timedelta(days=110)
    missing_syms: Set[str] = set()
    result: Dict[str, List[Bar]] = {}

    for sym in symbols:
        cached = load_cached_bars(sym, cache_dir)
        if cached and cached[0].trade_date <= start_date and cached[-1].trade_date >= end_date - timedelta(days=5):
            result[sym] = cached
        else:
            missing_syms.add(sym)

    if not missing_syms:
        return result

    # Build weekday list
    weekdays: List[date] = []
    cur = padded_start
    while cur <= end_date:
        if cur.weekday() < 5:
            weekdays.append(cur)
        cur += timedelta(days=1)

    print(
        f"Syncing official NSE Bhavcopy OHLCV for {len(missing_syms)} symbols "
        f"across {len(weekdays)} weekdays ({padded_start} to {end_date})..."
    )

    ctx = _build_ssl_context()
    collected: Dict[str, Dict[date, Bar]] = defaultdict(dict)
    ok_days = 0

    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {
            pool.submit(_download_bhavcopy_day, dt, missing_syms, ctx): dt
            for dt in weekdays
        }
        done_count = 0
        for fut in concurrent.futures.as_completed(futures):
            done_count += 1
            day_rows = fut.result()
            if day_rows:
                ok_days += 1
                for sym, bar in day_rows:
                    collected[sym][bar.trade_date] = bar
            if done_count % 60 == 0 or done_count == len(weekdays):
                print(f"  Bhavcopy progress: {done_count}/{len(weekdays)} days checked ({ok_days} trading days loaded)")

    for sym in missing_syms:
        # Merge with any existing cached bars
        existing = {b.trade_date: b for b in load_cached_bars(sym, cache_dir)}
        existing.update(collected.get(sym, {}))
        bars = compute_indicators(list(existing.values()))
        if bars:
            save_cached_bars(sym, bars, cache_dir)
        result[sym] = bars

    print(f"NSE Bhavcopy sync complete: {sum(1 for b in result.values() if b)}/{len(symbols)} symbols loaded.")
    return result


# ---------------------------------------------------------------------------
# Secondary Source: Yahoo Finance v8 Chart API (with cookie + crumb)
# ---------------------------------------------------------------------------

def _get_yf_session() -> Tuple[urllib.request.OpenerDirector, str]:
    global _YF_SESSION
    if _YF_SESSION is not None:
        return _YF_SESSION

    ctx = _build_ssl_context()
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(cj),
        urllib.request.HTTPSHandler(context=ctx),
    )
    for seed_url in ("https://fc.yahoo.com",):
        try:
            opener.open(urllib.request.Request(seed_url, headers=YF_HEADERS), timeout=8)
        except Exception:
            pass

    crumb = ""
    try:
        req = urllib.request.Request("https://query1.finance.yahoo.com/v1/test/getcrumb", headers=YF_HEADERS)
        with opener.open(req, timeout=8) as resp:
            c = resp.read().decode("utf-8", errors="ignore").strip()
            if c and "<" not in c:
                crumb = c
    except Exception:
        pass

    _YF_SESSION = (opener, crumb)
    return _YF_SESSION


def fetch_ohlcv(
    symbol: str,
    start_date: date,
    end_date: date,
    cache_dir: Path = OHLCV_CACHE_DIR,
    use_cache: bool = True,
) -> List[Bar]:
    """Fetch daily OHLCV for one symbol (uses local cache first, then Yahoo Finance)."""
    global _WARN_COUNT
    padded_start = start_date - timedelta(days=320)

    if use_cache:
        cached = load_cached_bars(symbol, cache_dir)
        if cached and cached[0].trade_date <= start_date and cached[-1].trade_date >= end_date - timedelta(days=5):
            return cached

    ticker = urllib.parse.quote(f"{symbol.upper()}.NS")
    p1 = int(datetime(padded_start.year, padded_start.month, padded_start.day, tzinfo=timezone.utc).timestamp())
    p2 = int(datetime(end_date.year, end_date.month, end_date.day, tzinfo=timezone.utc).timestamp()) + 86400

    opener, crumb = _get_yf_session()
    crumb_q = f"&crumb={urllib.parse.quote(crumb)}" if crumb else ""
    url = (
        f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
        f"?period1={p1}&period2={p2}&interval=1d&events=history{crumb_q}"
    )

    try:
        with opener.open(urllib.request.Request(url, headers=YF_HEADERS), timeout=12) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        if _WARN_COUNT < 5:
            _WARN_COUNT += 1
            print(f"  [OHLCV WARN] {symbol}: {type(exc).__name__}: {exc}")
        return load_cached_bars(symbol, cache_dir)

    result = (payload.get("chart") or {}).get("result")
    if not result:
        return load_cached_bars(symbol, cache_dir)

    entry = result[0]
    timestamps = entry.get("timestamp") or []
    quote = ((entry.get("indicators") or {}).get("quote") or [{}])[0]
    bars_by_date: Dict[date, Bar] = {}
    for ts, o, h, l, c, v in zip(
        timestamps,
        quote.get("open") or [],
        quote.get("high") or [],
        quote.get("low") or [],
        quote.get("close") or [],
        quote.get("volume") or [],
    ):
        if None in (o, h, l, c) or c <= 0:
            continue
        dt = datetime.fromtimestamp(ts, tz=timezone(timedelta(hours=5, minutes=30))).date()
        bars_by_date[dt] = Bar(dt, float(o), float(h), float(l), float(c), int(v or 0))

    bars = compute_indicators(list(bars_by_date.values()))
    if bars and use_cache:
        save_cached_bars(symbol, bars, cache_dir)
    time.sleep(0.1)
    return bars


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test NSE Bhavcopy OHLCV source")
    parser.add_argument("--test-source", action="store_true")
    args = parser.parse_args()
    if args.test_source:
        ctx = _build_ssl_context()
        rows = _download_bhavcopy_day(date(2026, 11, 26), {"RALLIS", "RELIANCE", "TCS"}, ctx)
        print("NSE Bhavcopy 26-Nov-2026 test rows:", rows)
