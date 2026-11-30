#!/usr/bin/env python3
"""
Static Web Dashboard Data Builder for GitHub Pages (100% Free Cloud Deployment).

Generates:
  - docs/data/latest.json              (consumed by docs/index.html)
  - docs/data/rvol_positive_latest.csv (one-click CSV download on website)
  - docs/data/red_pause_latest.csv     (one-click CSV download on website)

Includes:
  1. Next-Session 3D+ Continuous Green RVOL Red-Pause Breakout Watchlist
  2. Auto-computed Top Mid/Small-Cap Focus Buckets (Tight SL < 5% & Peak RVOL >= 10x)
  3. Today's Triggered Follow-Throughs (previous session's Red-Pause setups that broke High & closed green today)
  4. Positive Green-Candle + Green 100D RVOL (> 1.0x) Screener
"""

from __future__ import annotations

import argparse
import csv
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List

import config
from ohlcv_fetcher import load_cached_bars
from run_daily_scan import build_red_pause_watchlist
from rvol_screener import MCAP_OHLCV_DIR, _rvol, fetch_mcap_universe, run_screener

DOCS_DATA_DIR = config.BASE_DIR / "docs" / "data"
IST = timezone(timedelta(hours=5, minutes=30))


def _compute_today_follow_throughs(
    latest_dt: date,
    min_mcap_cr: float = 1000.0,
) -> List[Dict[str, object]]:
    """
    Find stocks that formed a 3D+ Continuous Green RVOL Red-Pause candle on the
    previous trading session (bars[-2]) AND broke above that Red Candle High
    with a positive green close today (bars[-1]).
    """
    mcap_map = fetch_mcap_universe(min_mcap_cr=min_mcap_cr, force_refresh=False)
    triggered: List[Dict[str, object]] = []

    for sym, mc in mcap_map.items():
        bars = load_cached_bars(sym, MCAP_OHLCV_DIR)
        if len(bars) < 26:
            continue
        today_bar = bars[-1]
        prev_bar = bars[-2]
        if today_bar.trade_date != latest_dt or prev_bar.close < 30.0:
            continue

        # Check prev_bar was a Red Pause Candle with Green RVOL_100 (> 1.0)
        rv_prev = _rvol(prev_bar)
        if not (prev_bar.close < prev_bar.open and rv_prev > 1.0):
            continue

        streak = 0
        rvols = []
        prior_greens = 0
        for idx in range(len(bars) - 2, -1, -1):
            rv = _rvol(bars[idx])
            if rv > 1.0:
                streak += 1
                rvols.append(rv)
                if idx < len(bars) - 2 and streak <= 4 and bars[idx].close > bars[idx].open:
                    prior_greens += 1
            else:
                break

        if streak < 3 or prior_greens == 0:
            continue
        peak_rv = max(rvols[:5])
        if peak_rv < 2.0:
            continue

        # Check today broke above prev_bar High & closed positive green
        trigger_px = round(prev_bar.high * 1.001, 2)
        if today_bar.high >= trigger_px and today_bar.close > today_bar.open and today_bar.close > prev_bar.close:
            chg_pct = ((today_bar.close - prev_bar.close) / prev_bar.close) * 100.0
            rv_today = _rvol(today_bar)
            triggered.append({
                "symbol": sym,
                "mcap_cr": round(mc, 1),
                "prev_red_date": prev_bar.trade_date.strftime("%d %b"),
                "trigger_high": trigger_px,
                "today_close": round(today_bar.close, 2),
                "today_high": round(today_bar.high, 2),
                "chg_pct": round(chg_pct, 2),
                "rvol": round(rv_today, 2),
                "streak": streak + (1 if rv_today > 1.0 else 0),
                "turnover_cr": round((today_bar.close * today_bar.volume) / 1e7, 1),
            })

    triggered.sort(key=lambda x: (-x["chg_pct"], -x["rvol"]))
    return triggered


def build_web_bundle(sync_latest: bool = True, min_mcap_cr: float = 1000.0) -> Path:
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Run Positive + Green 100D RVOL screener
    pos_hits = run_screener(
        universe="mcap1000",
        min_mcap_cr=min_mcap_cr,
        min_rvol=1.0,
        min_streak=1,
        sync_latest=sync_latest,
        top_n=10,
    )

    # 2. Run 3D+ Continuous Green RVOL Red-Pause Breakout watchlist
    latest_dt, red_hits = build_red_pause_watchlist(min_mcap_cr=min_mcap_cr)

    # 3. Compute Previous-Session Red-Pause Follow-Throughs triggered today
    triggered_today = _compute_today_follow_throughs(latest_dt, min_mcap_cr=min_mcap_cr)

    positive_records = [
        {
            "symbol": h.symbol,
            "mcap_cr": round(h.mcap_cr, 1),
            "close": h.close,
            "chg_pct": h.day_chg_pct,
            "rvol": h.rvol_100,
            "streak": h.rvol_streak,
            "turnover_cr": h.turnover_cr,
            "high": h.high,
            "low": h.low,
        }
        for h in pos_hits
    ]

    red_pause_records = [
        {
            "symbol": h[0],
            "mcap_cr": round(h[1], 1),
            "close": round(h[2], 2),
            "rvol": round(h[3], 2),
            "peak_rvol": round(h[4], 2),
            "streak": int(h[5]),
            "entry_above": round(h[6], 2),
            "sl_below": round(h[7], 2),
            "sl_pct": round(h[8], 2),
            "turnover_cr": round(h[9], 1),
            "is_mid_small": h[1] <= 20000.0,
        }
        for h in red_hits
    ]

    # Focus buckets for Mid/Small-Cap (Rs 1,000 - 20,000 Cr)
    focus_tight_sl = sorted(
        [r for r in red_pause_records if r["is_mid_small"] and r["sl_pct"] < 5.0],
        key=lambda r: (r["sl_pct"], -r["rvol"]),
    )
    focus_high_rvol = sorted(
        [r for r in red_pause_records if r["is_mid_small"] and r["peak_rvol"] >= 10.0],
        key=lambda r: (-r["peak_rvol"], r["sl_pct"]),
    )

    payload = {
        "trade_date": latest_dt.strftime("%Y-%m-%d"),
        "trade_date_display": latest_dt.strftime("%d %b %Y"),
        "updated_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "min_mcap_cr": min_mcap_cr,
        "stats": {
            "red_pause_count": len(red_pause_records),
            "red_pause_mid_small": sum(1 for r in red_pause_records if r["is_mid_small"]),
            "triggered_today_count": len(triggered_today),
            "positive_green_count": len(positive_records),
            "positive_rvol2x_count": sum(1 for r in positive_records if r["rvol"] >= 2.0),
        },
        "focus_tight_sl": focus_tight_sl,
        "focus_high_rvol": focus_high_rvol,
        "triggered_today": triggered_today,
        "red_pause": red_pause_records,
        "positive_green": positive_records,
    }

    json_path = DOCS_DATA_DIR / "latest.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    with open(DOCS_DATA_DIR / "red_pause_latest.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Symbol", "Market_Cap_Cr", "Close", "RVOL_Today", "Peak_RVOL",
            "Streak_Days", "Entry_Above_High", "SL_Below_Low", "SL_Pct", "Turnover_Cr",
        ])
        for r in red_pause_records:
            w.writerow([
                r["symbol"], r["mcap_cr"], r["close"], r["rvol"], r["peak_rvol"],
                r["streak"], r["entry_above"], r["sl_below"], f"{r['sl_pct']}%", r["turnover_cr"],
            ])

    with open(DOCS_DATA_DIR / "rvol_positive_latest.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Symbol", "Market_Cap_Cr", "Close", "Day_Chg_Pct",
            "RVOL_100", "Streak_Days", "Turnover_Cr", "High", "Low",
        ])
        for r in positive_records:
            w.writerow([
                r["symbol"], r["mcap_cr"], r["close"], f"{r['chg_pct']}%",
                r["rvol"], r["streak"], r["turnover_cr"], r["high"], r["low"],
            ])

    print(f"\nWeb bundle ready -> {json_path} (Triggered Follow-Throughs Today: {len(triggered_today)})")
    return json_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build static JSON & CSV bundle for GitHub Pages")
    parser.add_argument("--no-sync", action="store_true", help="Use cached NSE Bhavcopy without downloading")
    parser.add_argument("--min-mcap", type=float, default=1000.0)
    args = parser.parse_args()
    build_web_bundle(sync_latest=not args.no_sync, min_mcap_cr=args.min_mcap)


if __name__ == "__main__":
    main()
