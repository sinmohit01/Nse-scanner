#!/usr/bin/env python3
"""
NSE Relative Volume (1D, Length=100) + Positive Stock Screener.

Filters NSE stocks where:
1. 100-Day Relative Volume (RVOL_100) is GREEN / Positive (> 1.0, or custom --min-rvol).
2. Stock is POSITIVE today (Close > Prev Close and Green Candle: Close > Open).
   (Optionally also lists Continuous Green RVOL + Red Pause Candle setups with --include-red-pause.)

Default Universe (`mcap1000`):
- Downloads official NSE End-of-Day Press Release ZIP (`PRddmmyy.zip`) -> `MCAPDDMMYYYY.csv`
  to select ALL NSE EQ stocks with Market Cap > Rs 1,000 Cr (`data/mcap_gt_1000cr.csv`),
  then syncs 100+ trading days of official NSE Bhavcopy OHLCV into `data/ohlcv_mcap1000/`.
"""

from __future__ import annotations

import argparse
import csv
import io
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Tuple

import config
from ohlcv_fetcher import (
    YF_HEADERS,
    Bar,
    _build_ssl_context,
    _download_bhavcopy_day,
    compute_indicators,
    load_cached_bars,
    save_cached_bars,
    sync_ohlcv_from_nse_bhavcopy,
)

TOP300_CACHE_DIR = config.DATA_DIR / "ohlcv_top300"
MCAP_CSV_PATH = config.DATA_DIR / "mcap_gt_1000cr.csv"
MCAP_OHLCV_DIR = config.DATA_DIR / "ohlcv_mcap1000"
NSE_PR_ZIP_URL = "https://nsearchives.nseindia.com/archives/equities/bhavcopy/pr/PR{dmy}.zip"


def _parse_float(raw: str) -> float:
    s = (raw or "").replace(",", "").strip()
    if not s or s == "-":
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def fetch_mcap_universe(
    min_mcap_cr: float = 1000.0,
    force_refresh: bool = False,
) -> Dict[str, float]:
    """Return {SYMBOL: mcap_cr} for all NSE EQ stocks with Market Cap > min_mcap_cr."""
    if not force_refresh and MCAP_CSV_PATH.exists():
        out: Dict[str, float] = {}
        with open(MCAP_CSV_PATH, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                sym = (r.get("Symbol") or "").strip().upper()
                mc = _parse_float(r.get("Market_Cap_Cr") or "0")
                if sym and mc > min_mcap_cr:
                    out[sym] = mc
        if out:
            return out

    ctx = _build_ssl_context()
    cur = date.today()
    rows_found: List[Tuple[str, str, float, float]] = []
    used_date = None

    for _ in range(10):
        if cur.weekday() < 5:
            dmy = cur.strftime("%d%m%y")
            url = NSE_PR_ZIP_URL.format(dmy=dmy)
            try:
                req = urllib.request.Request(url, headers=YF_HEADERS)
                with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
                    raw_zip = resp.read()
                with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                    mcap_files = [
                        n for n in zf.namelist()
                        if n.upper().startswith("MCAP") and n.lower().endswith(".csv")
                    ]
                    if not mcap_files:
                        cur -= timedelta(days=1)
                        continue
                    with zf.open(mcap_files[0]) as f:
                        reader = csv.DictReader(
                            io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace")
                        )
                        for rec in reader:
                            norm = {str(k).strip().lower(): str(v).strip() for k, v in rec.items() if k}
                            srs = norm.get("series", "").upper()
                            if srs != "EQ":
                                continue
                            sym = norm.get("symbol", "").upper()
                            if not sym or sym.endswith("BEES") or sym.endswith("ETF"):
                                continue
                            name = norm.get("security name", sym)
                            close_px = _parse_float(
                                norm.get("close price/paid up value(rs.)", norm.get("close price", "0"))
                            )
                            mcap_rs = _parse_float(
                                norm.get("market cap(rs.)", norm.get("market cap", "0"))
                            )
                            mcap_cr = mcap_rs / 1e7 if mcap_rs > 1e6 else mcap_rs
                            if mcap_cr > min_mcap_cr:
                                rows_found.append((sym, name, close_px, mcap_cr))
                if rows_found:
                    used_date = cur
                    break
            except Exception:
                pass
        cur -= timedelta(days=1)

    if not rows_found:
        if MCAP_CSV_PATH.exists():
            out_cached: Dict[str, float] = {}
            with open(MCAP_CSV_PATH, "r", encoding="utf-8") as f:
                for r in csv.DictReader(f):
                    sym = (r.get("Symbol") or "").strip().upper()
                    mc = _parse_float(r.get("Market_Cap_Cr") or "0")
                    if sym and mc > min_mcap_cr:
                        out_cached[sym] = mc
            if out_cached:
                return out_cached
        raise RuntimeError(
            "Could not download official NSE PRddmmyy.zip (MCAP report) from nsearchives.nseindia.com."
        )

    rows_found.sort(key=lambda x: -x[3])
    MCAP_CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(MCAP_CSV_PATH, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Rank", "Symbol", "Security_Name", "Close_Rs", "Market_Cap_Cr"])
        for idx, (sym, name, cls, mc) in enumerate(rows_found, 1):
            w.writerow([idx, sym, name, f"{cls:.2f}", f"{mc:.2f}"])

    print(
        f"Official NSE MCAP ({used_date.strftime('%d-%b-%Y')}): "
        f"{len(rows_found)} NSE EQ stocks with Market Cap > Rs {min_mcap_cr:,.0f} Cr -> {MCAP_CSV_PATH}"
    )
    return {sym: mc for sym, _, _, mc in rows_found}


@dataclass
class ScreenerHit:
    symbol: str
    universe: str
    mcap_cr: float
    trade_date: date
    close: float
    day_chg_pct: float
    rvol_100: float
    rvol_streak: int
    turnover_cr: float
    candle_type: str      # "GREEN" or "RED_PAUSE"
    high: float
    low: float


def _rvol(b: Bar) -> float:
    if b.rvol_100 is not None:
        return b.rvol_100
    if b.avg_vol20 and b.avg_vol20 > 0:
        return b.volume / b.avg_vol20
    return 0.0


def _load_stocks(
    universe: str,
    min_mcap_cr: float = 1000.0,
    sync_latest: bool = False,
) -> Tuple[Dict[str, Tuple[str, List[Bar]]], Dict[str, float]]:
    stocks: Dict[str, Tuple[str, List[Bar]]] = {}
    mcap_map: Dict[str, float] = {}

    if universe in ("mcap1000", "all"):
        mcap_map = fetch_mcap_universe(min_mcap_cr=min_mcap_cr, force_refresh=sync_latest)
        cached_count = sum(1 for s in mcap_map if (MCAP_OHLCV_DIR / f"{s}.csv").exists())
        if cached_count < len(mcap_map) * 0.85:
            end_dt = date.today()
            start_dt = end_dt - timedelta(days=65)  # +110d padding inside sync -> ~175 cal days (~115+ trading days)
            bars_dict = sync_ohlcv_from_nse_bhavcopy(
                set(mcap_map.keys()),
                start_dt,
                end_dt,
                cache_dir=MCAP_OHLCV_DIR,
                max_workers=12,
            )
            for sym, bars in bars_dict.items():
                if bars:
                    stocks[sym] = ("MCAP>1K", bars)
        else:
            for sym in sorted(mcap_map.keys()):
                bars = load_cached_bars(sym, MCAP_OHLCV_DIR)
                if bars:
                    stocks[sym] = ("MCAP>1K", bars)

    if universe in ("bulk", "all") and config.OHLCV_CACHE_DIR.exists():
        for f in sorted(config.OHLCV_CACHE_DIR.glob("*.csv")):
            sym = f.stem.upper()
            if sym == "NIFTYBEES":
                continue
            if sym in stocks:
                stocks[sym] = ("BULK+1K", stocks[sym][1])
                continue
            bars = load_cached_bars(sym, config.OHLCV_CACHE_DIR)
            if bars:
                stocks[sym] = ("BULK", bars)

    if universe == "top300" and TOP300_CACHE_DIR.exists():
        for f in sorted(TOP300_CACHE_DIR.glob("*.csv")):
            sym = f.stem.upper()
            if sym == "NIFTYBEES":
                continue
            bars = load_cached_bars(sym, TOP300_CACHE_DIR)
            if bars:
                stocks[sym] = ("TOP300", bars)

    return stocks, mcap_map


def _sync_latest_bhavcopy(stocks: Dict[str, Tuple[str, List[Bar]]], universe: str) -> None:
    if not stocks:
        return
    ctx = _build_ssl_context()
    syms = set(stocks.keys())
    cur = date.today()
    for _ in range(7):
        if cur.weekday() < 5:
            day_rows = _download_bhavcopy_day(cur, syms, ctx)
            if day_rows:
                print(f"Synced latest NSE Bhavcopy for {cur.strftime('%d-%b-%Y')} ({len(day_rows)} matched stocks)")
                for sym, bar in day_rows:
                    tag, bars = stocks[sym]
                    by_dt = {b.trade_date: b for b in bars}
                    by_dt[bar.trade_date] = bar
                    updated = compute_indicators(list(by_dt.values()))
                    stocks[sym] = (tag, updated)
                    if universe in ("mcap1000", "all") and "1K" in tag:
                        save_cached_bars(sym, updated, MCAP_OHLCV_DIR)
                    elif "BULK" in tag:
                        save_cached_bars(sym, updated, config.OHLCV_CACHE_DIR)
                    elif "300" in tag:
                        save_cached_bars(sym, updated, TOP300_CACHE_DIR)
                return
        cur -= timedelta(days=1)


def run_screener(
    universe: str = "mcap1000",
    min_mcap_cr: float = 1000.0,
    min_rvol: float = 1.0,
    min_streak: int = 1,
    min_chg_pct: float = 0.0,
    min_price: float = 20.0,
    include_red_pause: bool = False,
    sync_latest: bool = False,
    top_n: int = 30,
) -> List[ScreenerHit]:
    stocks, mcap_map = _load_stocks(universe, min_mcap_cr=min_mcap_cr, sync_latest=sync_latest)
    if not stocks:
        print("No OHLCV files found.")
        return []

    if sync_latest:
        _sync_latest_bhavcopy(stocks, universe)

    latest_dt = max(bars[-1].trade_date for _, bars in stocks.values() if bars)
    hits: List[ScreenerHit] = []

    for sym, (tag, bars) in stocks.items():
        if len(bars) < 25:
            continue
        b = bars[-1]
        if b.trade_date != latest_dt or b.close < min_price:
            continue

        rv = _rvol(b)
        if rv <= min_rvol:
            continue

        streak = 0
        for idx in range(len(bars) - 1, -1, -1):
            if _rvol(bars[idx]) > 1.0:
                streak += 1
            else:
                break
        if streak < min_streak:
            continue

        prev_c = bars[-2].close
        day_chg = ((b.close - prev_c) / prev_c) * 100.0 if prev_c > 0 else 0.0
        turnover_cr = (b.close * b.volume) / 1e7

        is_positive_green = (day_chg > min_chg_pct) and (b.close > b.open)
        is_red_pause = (b.close < b.open) and (streak >= 3)

        if is_positive_green:
            ctype = "GREEN"
        elif include_red_pause and is_red_pause:
            ctype = "RED_PAUSE"
        else:
            continue

        hits.append(
            ScreenerHit(
                symbol=sym,
                universe=tag,
                mcap_cr=round(mcap_map.get(sym, 0.0), 1),
                trade_date=b.trade_date,
                close=round(b.close, 2),
                day_chg_pct=round(day_chg, 2),
                rvol_100=round(rv, 2),
                rvol_streak=streak,
                turnover_cr=round(turnover_cr, 2),
                candle_type=ctype,
                high=round(b.high, 2),
                low=round(b.low, 2),
            )
        )

    hits.sort(key=lambda h: (-h.rvol_streak, -h.rvol_100, -h.day_chg_pct))

    print("\n" + "=" * 114)
    print(
        f"NSE 100D GREEN RVOL (> {min_rvol:.1f}x) + POSITIVE STOCK SCREENER | "
        f"Date: {latest_dt.strftime('%d-%b-%Y')} | Universe: {universe.upper()} ({len(stocks)} stocks)"
    )
    print("=" * 114)
    print(f"Matched Stocks: {len(hits)} (showing top {min(top_n, len(hits))})")
    print("-" * 114)
    print(
        f"{'SYMBOL':<13} {'MCAP(Cr)':>10} {'CLOSE':>9} {'CHG%':>8} {'RVOL100':>8} "
        f"{'STREAK':>7} {'TURN(Cr)':>9} {'STATUS':<10} {'HIGH / LOW'}"
    )
    print("-" * 114)
    for h in hits[:top_n]:
        mc_str = f"{h.mcap_cr:,.0f}" if h.mcap_cr > 0 else "-"
        print(
            f"{h.symbol:<13} {mc_str:>10} {h.close:>9.2f} {h.day_chg_pct:>+7.2f}% "
            f"{h.rvol_100:>7.2f}x {str(h.rvol_streak)+'D':>7} {h.turnover_cr:>9.1f} "
            f"{h.candle_type:<10} {h.high:.2f} / {h.low:.2f}"
        )
    print("=" * 114)

    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = config.OUTPUT_DIR / f"rvol_mcap1000_screener_{latest_dt.strftime('%Y-%m-%d')}.csv"
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Date", "Symbol", "Market_Cap_Cr", "Universe", "Close", "Day_Chg_Pct",
            "RVOL_100", "Green_RVOL_Streak_Days", "Turnover_Cr", "Status", "Day_High", "Day_Low",
        ])
        for h in hits:
            w.writerow([
                h.trade_date, h.symbol, h.mcap_cr, h.universe, h.close, f"{h.day_chg_pct:+.2f}%",
                h.rvol_100, h.rvol_streak, h.turnover_cr, h.candle_type, h.high, h.low,
            ])
    print(f"Saved full screener CSV -> {out_csv}")
    return hits


def main() -> None:
    parser = argparse.ArgumentParser(description="NSE Market Cap > 1000 Cr Green RVOL + Positive Stock Screener")
    parser.add_argument("--universe", choices=["mcap1000", "bulk", "top300", "all"], default="mcap1000")
    parser.add_argument("--min-mcap", type=float, default=1000.0, help="Min Market Cap in Rs Cr (default 1000)")
    parser.add_argument("--min-rvol", type=float, default=1.0, help="Min 100D Relative Volume (default > 1.0)")
    parser.add_argument("--min-streak", type=int, default=1, help="Min consecutive Green RVOL days (default 1)")
    parser.add_argument("--min-chg", type=float, default=0.0, help="Min daily % change (default > 0%)")
    parser.add_argument("--include-red-pause", action="store_true", help="Also list 3D+ Green RVOL Red Pause setups")
    parser.add_argument("--sync-latest", action="store_true", help="Refresh NSE MCAP & latest Bhavcopy")
    parser.add_argument("--top", type=int, default=25, help="Max rows to print")
    args = parser.parse_args()

    run_screener(
        universe=args.universe,
        min_mcap_cr=args.min_mcap,
        min_rvol=args.min_rvol,
        min_streak=args.min_streak,
        min_chg_pct=args.min_chg,
        include_red_pause=args.include_red_pause,
        sync_latest=args.sync_latest,
        top_n=args.top,
    )


if __name__ == "__main__":
    main()
