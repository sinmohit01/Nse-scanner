#!/usr/bin/env python3
"""
Top 300 Liquid NSE EQ Stocks — 1-Year Official Bhavcopy Backtester
for the User's Zero-Lagging-Indicator Setup:
  Continuous Green 100D RVOL -> Red Pause Candle High Breakout -> Red Candle Low SL + Trail.

Automatically:
1. Ranks all NSE EQ stocks by 3-day average daily turnover from official NSE Bhavcopy
   to select the Top 300 most liquid NSE EQ stocks (saved to `data/top300_watchlist.csv`).
2. Syncs 1-year official NSE daily Bhavcopy OHLCV (315+ trading days) into `data/ohlcv_top300/`.
3. Benchmarks U7 and pure price-action upgrades across all Top 300 NSE stocks.
"""

from __future__ import annotations

import csv
import io
import ssl
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import config
from continuous_rvol_backtester import Setup, Trade, _rvol, run_backtest
from ohlcv_fetcher import (
    NSE_BHAVCOPY_URL,
    YF_HEADERS,
    Bar,
    _build_ssl_context,
    sync_ohlcv_from_nse_bhavcopy,
)

TOP300_CACHE_DIR = config.DATA_DIR / "ohlcv_top300"
TOP300_WATCHLIST = config.DATA_DIR / "top300_watchlist.csv"


def get_or_build_top300_watchlist(end_dt: date = date(2026, 11, 26)) -> List[str]:
    """Build Top 300 most liquid NSE EQ stocks from recent official NSE Bhavcopies."""
    if TOP300_WATCHLIST.exists():
        syms = []
        with open(TOP300_WATCHLIST, "r", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("Symbol"):
                    syms.append(r["Symbol"].strip().upper())
        if len(syms) >= 290:
            return syms[:300]

    ctx = _build_ssl_context()
    turnover_sum: Dict[str, float] = defaultdict(float)
    days_seen: Dict[str, int] = defaultdict(int)
    last_close: Dict[str, float] = {}

    checked = 0
    loaded_days = 0
    cur = end_dt
    while loaded_days < 3 and checked < 12:
        if cur.weekday() < 5:
            url = NSE_BHAVCOPY_URL.format(ymd=cur.strftime("%Y%m%d"))
            try:
                req = urllib.request.Request(url, headers=YF_HEADERS)
                with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                    raw_zip = resp.read()
                with zipfile.ZipFile(io.BytesIO(raw_zip)) as zf:
                    csv_name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
                    with zf.open(csv_name) as f:
                        reader = csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", errors="replace"))
                        for rec in reader:
                            srs = (rec.get("SctySrs") or "").strip().upper()
                            if srs != "EQ":
                                continue
                            sym = (rec.get("TckrSymb") or "").strip().upper()
                            if not sym or sym.endswith("BEES") or sym.endswith("ETF") or "NIFTY" in sym:
                                continue
                            try:
                                c = float(rec.get("ClsPric") or 0)
                                tv = float(rec.get("TtlTrfVal") or 0)
                            except ValueError:
                                continue
                            if c >= 30.0 and tv > 0:
                                turnover_sum[sym] += tv
                                days_seen[sym] += 1
                                last_close[sym] = c
                loaded_days += 1
            except Exception:
                pass
        cur -= timedelta(days=1)
        checked += 1

    ranked = sorted(
        [(sym, turnover_sum[sym] / days_seen[sym] / 1e7, last_close[sym]) for sym in turnover_sum if days_seen[sym] >= 2],
        key=lambda x: -x[1],
    )[:300]

    TOP300_WATCHLIST.parent.mkdir(parents=True, exist_ok=True)
    with open(TOP300_WATCHLIST, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Rank", "Symbol", "Avg_Turnover_Cr", "Last_Close"])
        for idx, (sym, avg_cr, cls) in enumerate(ranked, 1):
            w.writerow([idx, sym, f"{avg_cr:.2f}", f"{cls:.2f}"])

    print(f"Built Top {len(ranked)} liquid NSE EQ watchlist -> {TOP300_WATCHLIST}")
    return [x[0] for x in ranked]


def scan_top300_setups(
    bars_map: Dict[str, List[Bar]],
    start_dt: date,
    min_prior_green_days: int = 3,
    min_peak_rvol: float = 2.0,
    require_20d_breakout: bool = False,
    require_hh_hl: bool = False,
    max_sl_pct: float = 9.0,
) -> List[Setup]:
    setups: List[Setup] = []
    for sym, bars in bars_map.items():
        if len(bars) < 35:
            continue
        for i in range(25, len(bars) - 1):
            red_bar = bars[i]
            next_bar = bars[i + 1]
            if red_bar.trade_date < start_dt or red_bar.close < 30.0:
                continue

            # 1. Red Pause Candle with GREEN RVOL_100 (> 1.0)
            if not (red_bar.close < red_bar.open and _rvol(red_bar) > 1.0):
                continue

            # 2. Prior continuous GREEN RVOL streak + green impulse candle
            rvol_vals = [_rvol(red_bar)]
            prior_green = 0
            streak_ok = True
            for k in range(1, min_prior_green_days + 1):
                pb = bars[i - k]
                rv = _rvol(pb)
                if rv <= 1.0:
                    streak_ok = False
                    break
                rvol_vals.append(rv)
                if pb.close > pb.open:
                    prior_green += 1
            if not streak_ok or prior_green == 0:
                continue

            peak_rv = max(rvol_vals)
            if peak_rv < min_peak_rvol:
                continue

            # Optional pure price-action horizontal breakout filter (like AERPACE chart, zero MA!)
            if require_20d_breakout:
                prior_20_hi = max(x.high for x in bars[i - 20 : i - min_prior_green_days])
                streak_hi = max(x.high for x in bars[i - min_prior_green_days : i + 1])
                if streak_hi <= prior_20_hi:
                    continue

            # Optional pure price-action Higher-Low filter (zero MA!)
            if require_hh_hl:
                low_rec = min(x.low for x in bars[i - 5 : i + 1])
                low_prev = min(x.low for x in bars[i - 15 : i - 5])
                if low_rec < low_prev * 0.99:
                    continue

            # 3. Entry Day (T+1) breaks above Red Candle High while RVOL stays Green
            trigger_px = red_bar.high * 1.001
            if next_bar.high < trigger_px or _rvol(next_bar) <= 1.0:
                continue

            entry_px = max(next_bar.open, trigger_px)
            if (entry_px - trigger_px) / trigger_px * 100.0 > 5.0:
                continue

            sl_px = red_bar.low * 0.997
            sl_w = (entry_px - sl_px) / entry_px * 100.0
            if sl_w < 1.5 or sl_w > max_sl_pct:
                continue

            setups.append(
                Setup(
                    red_date=red_bar.trade_date,
                    entry_date=next_bar.trade_date,
                    symbol=sym,
                    entry_idx=i + 1,
                    red_high=red_bar.high,
                    red_low=red_bar.low,
                    entry_px=entry_px,
                    sl_px=sl_px,
                    rvol_streak=min_prior_green_days + 1,
                    peak_rvol=peak_rv,
                )
            )
    setups.sort(key=lambda s: (s.entry_date, -s.peak_rvol))
    return setups


def main() -> None:
    top300 = get_or_build_top300_watchlist(date(2026, 11, 26))
    start_dt = date(2025, 11, 27)
    end_dt = date(2026, 11, 26)

    bars_map = sync_ohlcv_from_nse_bhavcopy(
        set(top300),
        start_dt,
        end_dt,
        cache_dir=TOP300_CACHE_DIR,
        max_workers=12,
    )
    loaded = {k: v for k, v in bars_map.items() if len(v) >= 60}
    print(f"Ready for Top 300 backtest: {len(loaded)}/300 NSE EQ stocks loaded.")

    s_u7 = scan_top300_setups(loaded, start_dt, min_prior_green_days=3, min_peak_rvol=2.0)
    s_u7_bo = scan_top300_setups(loaded, start_dt, min_prior_green_days=3, min_peak_rvol=2.0, require_20d_breakout=True)
    s_u7_hl = scan_top300_setups(loaded, start_dt, min_prior_green_days=3, min_peak_rvol=2.0, require_hh_hl=True)
    s_u7_both = scan_top300_setups(loaded, start_dt, min_prior_green_days=3, min_peak_rvol=2.0, require_20d_breakout=True, require_hh_hl=True)
    s_u2_bo = scan_top300_setups(loaded, start_dt, min_prior_green_days=2, min_peak_rvol=2.5, require_20d_breakout=True)

    runs = [
        run_backtest("T1: Top300 Exact U7 (3D+ RVOL>=2x + RedLowTrail)", loaded, s_u7, exit_mode="red_low_trail", max_pos=4, alloc_pct=0.25),
        run_backtest("T2: Top300 U7 + 20D Horiz Breakout (Zero MA)", loaded, s_u7_bo, exit_mode="red_low_trail", max_pos=4, alloc_pct=0.25),
        run_backtest("T3: Top300 U7 + Higher-Low Struct (Zero MA)", loaded, s_u7_hl, exit_mode="red_low_trail", max_pos=4, alloc_pct=0.25),
        run_backtest("T4: Top300 U7 + 20D BO + HH/HL (AERPACE Exact)", loaded, s_u7_both, exit_mode="red_low_trail", max_pos=4, alloc_pct=0.25),
        run_backtest("T5: Top300 2D+ RVOL>=2.5x + 20D BO + RedLowTrail", loaded, s_u2_bo, exit_mode="red_low_trail", max_pos=4, alloc_pct=0.25),
        run_backtest("T6: Top300 U7 + 20D BO (5 Slots x 20% Alloc)", loaded, s_u7_bo, exit_mode="red_low_trail", max_pos=5, alloc_pct=0.20),
    ]

    print("\n" + "=" * 118)
    print("TOP 300 NSE EQ STOCKS — 1-YEAR REAL BHAVCOPY BACKTEST (USER'S CONTINUOUS GREEN 100D RVOL SETUP)")
    print("=" * 118)
    print(f"{'VARIANT':<52} {'TRD':>4} {'WR%':>6} {'PF':>6} {'1Y RET%':>8} {'MAXDD%':>8} {'AVGW':>7} {'AVGL':>7} {'BEST_M':>7}")
    print("-" * 118)
    for r in sorted(runs, key=lambda x: (-x["ret"], -x["pf"])):
        print(
            f"{r['name']:<52} {r['trades']:>4} {r['wr']:>5.1f}% {r['pf']:>6.2f} "
            f"{r['ret']:>+7.2f}% {-r['dd']:>+7.2f}% {r['avg_w']:>+6.1f}% {r['avg_l']:>+6.1f}% {r['best_m']:>+6.1f}%"
        )
    print("=" * 118)

    best = max(runs, key=lambda x: (x["ret"], x["pf"]))
    save_map = {
        "T1": (s_u7, 4, 0.25),
        "T2": (s_u7_bo, 4, 0.25),
        "T3": (s_u7_hl, 4, 0.25),
        "T4": (s_u7_both, 4, 0.25),
        "T5": (s_u2_bo, 4, 0.25),
        "T6": (s_u7_bo, 5, 0.20),
    }
    key = best["name"].split(":")[0]
    b_setups, b_pos, b_alloc = save_map[key]
    run_backtest(best["name"], loaded, b_setups, exit_mode="red_low_trail", max_pos=b_pos, alloc_pct=b_alloc, save_prefix="top300_u7_best")

    print(f"\nBest Top-300 Monthly Breakdown ({best['name']}):")
    for ym, pnl, rm in best["m_list"]:
        print(f"  {ym}: Rs {pnl:>+10,.2f}  ({rm:>+6.2f}%)")


if __name__ == "__main__":
    main()
