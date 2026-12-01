#!/usr/bin/env python3
"""
Daily Automated NSE 100D RVOL + Red-Pause Breakout Runner (1-Day, 2-Day & 3-Day Windows).

Runs post-market (Mon-Fri after 6:30 PM IST) to:
1. Sync the latest official NSE Bhavcopy & Market Cap (> Rs 1,000 Cr) list.
2. Generate List 1: Positive Green-Candle Stocks with Green 100D RVOL (> 1.0x)
   -> output/rvol_mcap1000_screener_YYYY-MM-DD.csv
3. Generate List 2: 3D+ Continuous Green 100D RVOL Red-Pause Breakout Watchlist
   supporting 1-Day (T-1), 2-Day (T-2), and 3-Day (T-3) unbroken Red Pause candles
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
    max_pause_age: int = 3,
) -> Tuple[date, List[tuple]]:
    """
    Filter 3D+ Continuous Green 100D RVOL Red-Pause Candle breakout watches across
    1-Day (latest bar), 2-Day (bar[-2]), and 3-Day (bar[-3]) unbroken setups.

    A 2-Day or 3-Day setup remains valid only if:
    - RVOL_100 stayed continuously green (> 1.0) on all bars after the Red Pause Candle.
    - No subsequent bar broke above the Red Pause High (unbroken breakout).
    - No subsequent bar closed below the Red Pause Low (SL intact).
    - If a stock has a newer Red Pause Candle, the most recent age (1D > 2D > 3D) is used.
    """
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
        latest_bar = bars[-1]
        if latest_bar.trade_date != latest_dt or latest_bar.close < 30.0:
            continue

        # Check age = 1 (bars[-1]), age = 2 (bars[-2]), age = 3 (bars[-3])
        for age in range(1, max_pause_age + 1):
            red_idx = len(bars) - age
            if red_idx < 5:
                continue
            red_bar = bars[red_idx]

            # 1. Candidate bar must be RED with GREEN RVOL_100 (> 1.0)
            rv_red = _rvol(red_bar)
            if not (red_bar.close < red_bar.open and rv_red > 1.0):
                continue

            # 2. For 2D/3D setups, verify all subsequent bars kept Green RVOL,
            #    did NOT break above Red High, and did NOT close below Red Low
            valid_after = True
            for k in range(red_idx + 1, len(bars)):
                sb = bars[k]
                if _rvol(sb) <= 1.0:
                    valid_after = False
                    break
                if sb.high > red_bar.high * 1.001:
                    valid_after = False
                    break
                if sb.close < red_bar.low * 0.997:
                    valid_after = False
                    break
            if not valid_after:
                continue

            # 3. Count continuous Green RVOL streak ending at latest_bar
            streak = 0
            rvols = []
            prior_greens = 0
            for idx in range(len(bars) - 1, -1, -1):
                rv = _rvol(bars[idx])
                if rv > 1.0:
                    streak += 1
                    rvols.append(rv)
                    if idx < red_idx and (red_idx - idx) <= 3 and bars[idx].close > bars[idx].open:
                        prior_greens += 1
                else:
                    break

            if streak < min_streak or prior_greens == 0:
                continue
            peak_rv = max(rvols[:6])
            if peak_rv < min_peak_rvol:
                continue

            entry_trig = round(red_bar.high * 1.001, 2)
            sl_px = round(red_bar.low * 0.997, 2)
            sl_pct = (entry_trig - sl_px) / entry_trig * 100.0
            if not (1.5 <= sl_pct <= 9.0):
                continue

            turn_cr = (latest_bar.close * latest_bar.volume) / 1e7
            if turn_cr < 3.0:
                continue

            hits.append((
                sym,                        # 0
                mcap_map[sym],              # 1
                latest_bar.close,           # 2
                _rvol(latest_bar),          # 3
                peak_rv,                    # 4
                streak,                     # 5
                entry_trig,                 # 6
                sl_px,                      # 7
                sl_pct,                     # 8
                turn_cr,                    # 9
                age,                        # 10 (1, 2, or 3)
                red_bar.trade_date.strftime("%d %b"),  # 11
            ))
            break  # Take most recent valid Red Pause age for this symbol

    hits.sort(key=lambda x: (x[10], -x[5], -x[4], -x[9]))

    config.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_csv = config.OUTPUT_DIR / f"red_pause_watchlist_{latest_dt.strftime('%Y-%m-%d')}.csv"
    with open(out_csv, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Symbol", "Pause_Age", "Red_Date", "Market_Cap_Cr", "Close", "RVOL_Today",
            "Peak_RVOL", "Green_RVOL_Streak", "Entry_Above_High", "SL_Below_Low", "SL_Pct", "Turnover_Cr",
        ])
        for h in hits:
            w.writerow([
                h[0], f"{h[10]}D", h[11], f"{h[1]:.0f}", f"{h[2]:.2f}", f"{h[3]:.2f}x",
                f"{h[4]:.2f}x", f"{h[5]}D", f"{h[6]:.2f}", f"{h[7]:.2f}", f"{h[8]:.2f}%", f"{h[9]:.1f}",
            ])

    c1 = sum(1 for h in hits if h[10] == 1)
    c2 = sum(1 for h in hits if h[10] == 2)
    c3 = sum(1 for h in hits if h[10] == 3)
    print("\n" + "=" * 104)
    print(f"NEXT-SESSION RED-PAUSE WATCHLIST ({latest_dt.strftime('%d-%b-%Y')}) | Total: {len(hits)} (1D={c1}, 2D={c2}, 3D={c3})")
    print("=" * 104)
    print(
        f"{'SYMBOL':<13} {'AGE':>4} {'RED_DT':<7} {'MCAP(Cr)':>9} {'CLOSE':>8} {'RVOL':>7} "
        f"{'PEAK':>7} {'STRK':>5} {'ENTRY>':>9} {'SL<':>9} {'SL%':>6}"
    )
    print("-" * 104)
    for h in hits[:30]:
        print(
            f"{h[0]:<13} {str(h[10])+'D':>4} {h[11]:<7} {h[1]:>9,.0f} {h[2]:>8.2f} {h[3]:>6.2f}x "
            f"{h[4]:>6.2f}x {str(h[5])+'D':>5} {h[6]:>9.2f} {h[7]:>9.2f} {h[8]:>5.1f}%"
        )
    print("=" * 104)
    print(f"Saved Red-Pause Watchlist CSV -> {out_csv}")
    return latest_dt, hits


def main() -> None:
    parser = argparse.ArgumentParser(description="Daily NSE 100D RVOL + Red-Pause Breakout Runner")
    parser.add_argument("--no-sync", action="store_true", help="Skip downloading latest Bhavcopy")
    parser.add_argument("--min-mcap", type=float, default=1000.0)
    args = parser.parse_args()

    run_screener(
        universe="mcap1000",
        min_mcap_cr=args.min_mcap,
        min_rvol=1.0,
        min_streak=1,
        sync_latest=not args.no_sync,
        top_n=20,
    )
    build_red_pause_watchlist(min_mcap_cr=args.min_mcap)


if __name__ == "__main__":
    main()
