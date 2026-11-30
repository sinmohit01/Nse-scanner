#!/usr/bin/env python3
"""
Daily NSE Bulk Deal Swing Scanner.

Scans post-market NSE Bulk Deals (from live NSE API, local CSV, or --demo),
removes HFT/jobber noise, checks institutional buyer quality + technical filters,
and outputs an actionable T+1 to T+5 swing watchlist with exact Entry, SL,
Target 1 (+14%), Trailing 10-EMA rule, and Position Size.

Usage:
  python3 scanner.py                          # Live NSE daily bulk deals
  python3 scanner.py --csv data/bulk_deals/   # Local NSE CSV file or folder
  python3 scanner.py --demo                   # Offline demo scan
"""

from __future__ import annotations

import argparse
import csv
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import config
from demo_data import generate_demo_dataset
from filters import DealCandidate, apply_technical_filter, filter_smart_money_deals
from nse_bulk_fetcher import (
    BulkDealRow,
    fetch_daily_bulk_deals,
    load_bulk_deals_from_csv,
    load_bulk_deals_from_folder,
)
from ohlcv_fetcher import Bar, sync_ohlcv_from_nse_bhavcopy


def _calc_plan(c: DealCandidate, capital: float) -> Dict[str, object]:
    """Compute exact entry, SL, target 1, and position size for a candidate."""
    breakout_entry = round(c.deal_day_high * 1.002, 2)  # 0.2% buffer above deal day high
    retest_zone_low = round(c.weighted_buy_price * 0.99, 2)
    retest_zone_high = round(c.weighted_buy_price * (1.0 + config.RETEST_TOLERANCE_PCT / 100.0), 2)

    raw_sl = c.deal_day_low * 0.995
    max_sl_price = breakout_entry * (1.0 - config.MAX_STOP_LOSS_PCT / 100.0)
    min_sl_price = breakout_entry * (1.0 - config.MIN_STOP_LOSS_PCT / 100.0)
    sl_price = round(min(max(raw_sl, max_sl_price), min_sl_price), 2)
    sl_pct = ((breakout_entry - sl_price) / breakout_entry) * 100.0

    target1 = round(breakout_entry * (1.0 + config.PARTIAL_TARGET_PCT / 100.0), 2)

    # Position sizing: min(20% capital allocation, 2% max capital risk)
    alloc_budget = capital * config.CAPITAL_ALLOC_PCT
    risk_budget = capital * config.MAX_RISK_PER_TRADE_PCT
    risk_per_share = max(0.01, breakout_entry - sl_price)
    qty_by_alloc = int(alloc_budget // breakout_entry)
    qty_by_risk = int(risk_budget // risk_per_share)
    qty = max(1, min(qty_by_alloc, qty_by_risk))
    position_value = round(qty * breakout_entry, 2)

    return {
        "breakout_entry": breakout_entry,
        "retest_zone": f"{retest_zone_low:.2f}-{retest_zone_high:.2f}",
        "sl_price": sl_price,
        "sl_pct": round(sl_pct, 2),
        "target1": target1,
        "qty": qty,
        "position_value": position_value,
    }


def run_scanner(
    deals: List[BulkDealRow],
    ohlcv_override: Optional[Dict[str, List[Bar]]] = None,
    capital: float = config.INITIAL_CAPITAL,
    min_buy_cr: float = config.MIN_NET_BUY_VALUE_CR,
    allow_non_institutional: bool = False,
    latest_day_only: bool = True,
) -> List[DealCandidate]:
    if not deals:
        print("No bulk deals found to scan.")
        return []

    if latest_day_only:
        latest_dt = max(d.trade_date for d in deals)
        deals = [d for d in deals if d.trade_date == latest_dt]
        print(f"Scanning bulk deals for latest date: {latest_dt.strftime('%d-%b-%Y')} ({len(deals)} raw rows)")
    else:
        print(f"Scanning {len(deals)} raw bulk deal rows across all dates...")

    candidates = filter_smart_money_deals(
        deals,
        min_buy_value_cr=min_buy_cr,
        require_institutional=not allow_non_institutional,
    )
    print(f"Smart-money filter passed: {len(candidates)} stocks (HFT/jobbers & sell-conflicts removed)")

    if ohlcv_override is not None:
        bars_cache = ohlcv_override
    elif candidates:
        unique_syms = {c.symbol for c in candidates}
        min_dt = min(c.trade_date for c in candidates)
        bars_cache = sync_ohlcv_from_nse_bhavcopy(unique_syms, min_dt, date.today())
    else:
        bars_cache = {}

    qualified: List[DealCandidate] = []
    for c in candidates:
        bars = bars_cache.get(c.symbol, [])
        if apply_technical_filter(c, bars):
            qualified.append(c)
        else:
            print(f"  [SKIP] {c.symbol:<12} | Deal Rs {c.net_buy_value_cr:>5.1f} Cr | {c.tech_reject_reason}")

    qualified.sort(key=lambda x: (-x.score, -x.net_buy_value_cr))
    _print_and_save_watchlist(qualified, capital)
    return qualified


def _print_and_save_watchlist(qualified: List[DealCandidate], capital: float) -> None:
    if not qualified:
        print("\nNo stocks passed all Smart-Money + Technical filters today.")
        return

    scan_dt = qualified[0].trade_date.strftime("%Y-%m-%d")
    out_path = config.OUTPUT_DIR / f"daily_watchlist_{scan_dt}.csv"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    print("\n" + "=" * 112)
    print(f"NSE BULK DEAL SWING WATCHLIST ({scan_dt}) | Capital: Rs {capital:,.0f}")
    print("=" * 112)
    header = (
        f"{'SYMBOL':<12} {'SCORE':>5} {'BUY(Cr)':>8} {'WATP':>8} "
        f"{'ENTRY(BO)':>10} {'RETEST ZONE':>16} {'SL':>9} {'SL%':>6} "
        f"{'T1(+14%)':>9} {'QTY':>6} {'BUYER'}"
    )
    print(header)
    print("-" * 112)

    csv_rows = []
    for c in qualified:
        plan = _calc_plan(c, capital)
        buyer_str = ", ".join(c.institutional_buyers or c.buyers)[:36]
        print(
            f"{c.symbol:<12} {c.score:>5} {c.net_buy_value_cr:>8.1f} {c.weighted_buy_price:>8.2f} "
            f"{plan['breakout_entry']:>10.2f} {plan['retest_zone']:>16} {plan['sl_price']:>9.2f} "
            f"{plan['sl_pct']:>5.1f}% {plan['target1']:>9.2f} {plan['qty']:>6} {buyer_str}"
        )
        csv_rows.append([
            c.trade_date.strftime("%Y-%m-%d"),
            c.symbol,
            c.score,
            f"{c.net_buy_value_cr:.2f}",
            f"{c.weighted_buy_price:.2f}",
            f"{c.deal_day_high:.2f}",
            f"{c.deal_day_low:.2f}",
            f"{plan['breakout_entry']:.2f}",
            plan["retest_zone"],
            f"{plan['sl_price']:.2f}",
            f"{plan['sl_pct']:.2f}%",
            f"{plan['target1']:.2f}",
            plan["qty"],
            f"{plan['position_value']:.2f}",
            f"{c.vol_ratio:.2f}x",
            " | ".join(c.institutional_buyers or c.buyers),
            " ; ".join(c.reasons),
        ])

    print("=" * 112)
    print("Rule: Enter T+1 to T+5 on Breakout (if gap <= 3%) OR Deal-Price Retest. Trail remaining 50% with 10-EMA.")

    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Deal_Date", "Symbol", "Score", "Net_Buy_Cr", "Deal_WATP",
            "Deal_Day_High", "Deal_Day_Low", "Breakout_Entry", "Retest_Zone",
            "Stop_Loss", "SL_Pct", "Target1_50pct", "Qty", "Position_Value",
            "Vol_Ratio", "Buyers", "Signals",
        ])
        w.writerows(csv_rows)
    print(f"Saved watchlist CSV -> {out_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="NSE Bulk Deal Swing Scanner")
    parser.add_argument("--csv", type=str, help="Path to NSE Bulk Deals CSV file or folder")
    parser.add_argument("--demo", action="store_true", help="Run on offline synthetic demo data")
    parser.add_argument("--all-dates", action="store_true", help="Scan all dates in CSV instead of latest day only")
    parser.add_argument("--capital", type=float, default=config.INITIAL_CAPITAL, help="Trading capital in Rs")
    parser.add_argument("--min-cr", type=float, default=config.MIN_NET_BUY_VALUE_CR, help="Min net buy value (Rs Cr)")
    parser.add_argument("--allow-all-buyers", action="store_true", help="Include non-institutional net buyers")
    args = parser.parse_args()

    if args.demo:
        deals, ohlcv_map = generate_demo_dataset()
        run_scanner(
            deals,
            ohlcv_override=ohlcv_map,
            capital=args.capital,
            min_buy_cr=args.min_cr,
            allow_non_institutional=args.allow_all_buyers,
            latest_day_only=not args.all_dates,
        )
        return

    if args.csv:
        p = Path(args.csv)
        deals = load_bulk_deals_from_folder(p) if p.is_dir() else load_bulk_deals_from_csv(p)
    else:
        print("Fetching live daily NSE Bulk Deals...")
        deals = fetch_daily_bulk_deals()

    run_scanner(
        deals,
        capital=args.capital,
        min_buy_cr=args.min_cr,
        allow_non_institutional=args.allow_all_buyers,
        latest_day_only=not args.all_dates,
    )


if __name__ == "__main__":
    main()
