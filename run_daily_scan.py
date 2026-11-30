#!/usr/bin/env python3
"""
Daily Automated NSE 100D RVOL + Red-Pause Breakout Runner.

Runs post-market (Mon-Fri after 6:30 PM IST) to:
1. Sync the latest official NSE Bhavcopy & Market Cap (> Rs 1,000 Cr) list.
2. Generate List 1: Positive Green-Candle Stocks with Green 100D RVOL (> 1.0x)
   -> output/rvol_mcap1000_screener_YYYY-MM-DD.csv
3. Generate List 2: 3D+ Continuous Green 100D RVOL Red-Pause Breakout Watchlist
   (next-session Entry > High, SL < Low, SL %)
   -> output/red_pause_watchlist_YYYY-MM-DD.csv

Usage:
  python3 run_daily_scan.py                  # Sync latest NSE Bhavcopy & generate both lists
  python3 run_daily_scan.py --no-sync        # Run offline on latest cached Bhavcopy
"""

from __future__ import annotations

import argparse
import csv
from datetime import date
from typing import List, Tuple

import config
from ohlcv_fetcher import load_cached_bars
from rvol_screener import (
    MCAP_OHLCV_DIR,
    _rvol,
    fetch_mcap_universe,
    run_screener,
)


def build_red_pause_watchlist(
    min_mcap_cr: float = 1000.0,
    min_streak: int = 3,
    min_peak_rvol: float = 2.0,
) -> Tuple[date, List[tuple]]:
    """Filter 3D+ Continuous Green 100D RVOL Red-Pause Candle breakout watches."""
    mcap_map = fetch_mcap_universe(min_mcap_cr=min_mcap_cr, force_refresh=False)
    latest_dt = None
    bars_by_sym = {}

    for sym in mcap_map:
        bars = load_cached_bars(sym, MCAP_OHLCV_DIR)
        if len(bars) >= 25:
            bars_by_sym[sym] = bars
            if latest_dt is None or bars[-1].trade_date > latest_dt:
                latest_dt = bars[-1].trade_date

    if latest_dt is None:
        return date.today(), []

    hits = []
    for sym, bars in bars_by_sym.items():
        b = bars[-1]
        if b.trade_date != latest_dt or b.close < 30.0:
            continue
        rv_today = _rvol(b)
        if not (b.close < b.open and rv_today > 1.0):
            continue

        streak = 0
        rvols = []
        prior_greens = 0
        for idx in range(len(bars) - 1, -1, -1):
            rv = _rvol(bars[idx])
            if rv > 1.0:
                streak += 1
                rvols.append(rv)
                if idx < len(bars) - 1 and streak <= 4 and bars[idx].close > bars[idx].open:
                    prior_greens += 1
            else:
                break

        if streak < min_streak or prior_greens == 0:
            continue
        peak_rv = max(rvols[:5])
        if peak_rv < min_peak_rvol:
            continue

        entry_trig = round(b.high * 1.001, 2)
        sl_px = round(b.low * 0.997, 2)
        sl_pct = (entry_trig - sl_px) / entry_trig * 100.0
        if not (1.5 <= sl_pct <= 9.0):
            continue

        turn_cr = (b.close * b.volume) / 1e7
        if turn_cr < 3.0:
            continue

        hits.append((
            sym, mcap_map[sym], b.close, rv_today, peak_rv,
            streak, entry_trig, sl_px, sl_pct, turn_cr,
        ))

    hits.sort(key=lambda x: (-x[5], -x[4], -x[9]))

    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = config.OUTPUT_DIR / f"red_pause_watchlist_{latest_dt.strftime('%Y-%m-%d')}.csv"
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Symbol", "Market_Cap_Cr", "Close", "RVOL_Today", "Peak_RVOL",
            "Green_RVOL_Streak", "Entry_Above_High", "SL_Below_Low", "SL_Pct", "Turnover_Cr",
        ])
        for h in hits:
            w.writerow([
                h[0], f"{h[1]:.0f}", f"{h[2]:.2f}", f"{h[3]:.2f}x", f"{h[4]:.2f}x",
                f"{h[5]}D", f"{h[6]:.2f}", f"{h[7]:.2f}", f"{h[8]:.2f}%", f"{h[9]:.1f}",
            ])

    print("\n" + "=" * 96)
    print(f"NEXT-SESSION RED-PAUSE BREAKOUT WATCHLIST ({latest_dt.strftime('%d-%b-%Y')}) | Total: {len(hits)}")
    print("=" * 96)
    print(
        f"{'SYMBOL':<13} {'MCAP(Cr)':>9} {'CLOSE':>8} {'RVOL':>7} {'PEAK':>7} "
        f"{'STRK':>5} {'ENTRY>':>9} {'SL<':>9} {'SL%':>6} {'TURN(Cr)':>9}"
    )
    print("-" * 96)
    for h in hits[:25]:
        print(
            f"{h[0]:<13} {h[1]:>9,.0f} {h[2]:>8.2f} {h[3]:>6.2f}x {h[4]:>6.2f}x "
            f"{str(h[5])+'D':>5} {h[6]:>9.2f} {h[7]:>9.2f} {h[8]:>5.1f}% {h[9]:>9.1f}"
        )
    print("=" * 96)
    print(f"Saved Red-Pause Watchlist CSV -> {out_csv}")
    return latest_dt, hits


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily NSE 100D RVOL + Red-Pause Breakout Runner")
    parser.add_argument("--no-sync", action="store_true", help="Skip downloading latest Bhavcopy")
    parser.add_argument("--min-mcap", type=float, default=1000.0)
    args = parser.parse_args()

    # 1. Sync latest NSE Bhavcopy & generate Positive + Green 100D RVOL list
    run_screener(
        universe="mcap1000",
        min_mcap_cr=args.min_mcap,
        min_rvol=1.0,
        min_streak=1,
        sync_latest=not args.no_sync,
        top_n=20,
    )

    # 2. Generate 3D+ Continuous Green RVOL Red-Pause Breakout Watchlist
    build_red_pause_watchlist(min_mcap_cr=args.min_mcap)


if __name__ == "__main__":
    main()
