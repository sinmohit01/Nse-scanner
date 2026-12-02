#!/usr/bin/env python3
"""
Static Web Dashboard Data Builder for GitHub Pages (100% Free Cloud Deployment).

Generates `docs/data/latest.json` (+ CSV downloads) containing:
  1. Red-Pause Breakout Watchlist (3D+ Continuous Green 100D RVOL)
  2. Prev-Day Red-Pause Follow-Through Breakouts
  3. Positive Green-Candle + Green 100D RVOL (> 1.0x) Screener
  4. 52-Week High Breakouts (within 3% of official NSE 52W High + Green 100D RVOL)
  5. Daily Institutional NSE Bulk Deals (HFT/jobbers & passive index funds removed)
  6. Exact `% from 52W High` attached to EVERY stock (highlighted for Streak >= 3D!)
  7. Official NSE Index Membership (`NIFTY50`, `NIFTY100`, `NIFTY200`, `NIFTY500`)
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Set, Tuple

import config
from filters import filter_smart_money_deals
from nse_bulk_fetcher import (
    BulkDealRow,
    _row_from_dict,
    fetch_daily_bulk_deals,
    load_bulk_deals_from_csv,
)
from ohlcv_fetcher import YF_HEADERS, _build_ssl_context, load_cached_bars
from run_daily_scan import build_red_pause_watchlist
from rvol_screener import MCAP_OHLCV_DIR, _rvol, fetch_mcap_universe, run_screener

DOCS_DATA_DIR = config.BASE_DIR / "docs" / "data"
INDICES_DIR = config.DATA_DIR / "indices"
W52_CACHE_FILE = config.DATA_DIR / "nse_52w_high_low.csv"
BULK_CACHE_FILE = config.DATA_DIR / "nse_daily_bulk.csv"
IST = timezone(timedelta(hours=5, minutes=30))

NSE_INDEX_URLS = {
    "NIFTY50": "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv",
    "NIFTY100": "https://nsearchives.nseindia.com/content/indices/ind_nifty100list.csv",
    "NIFTY200": "https://nsearchives.nseindia.com/content/indices/ind_nifty200list.csv",
    "NIFTY500": "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
}
NSE_52W_URL = "https://nsearchives.nseindia.com/content/CM_52_wk_High_low_{dmy}.csv"
NSE_BULK_ARCHIVE_URL = "https://nsearchives.nseindia.com/content/equities/bulk.csv"


def _parse_float(raw: str) -> float:
    s = (raw or "").replace(",", "").strip()
    if not s or s == "-":
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def load_nifty_indices(force_refresh: bool = False) -> Dict[str, Set[str]]:
    INDICES_DIR.mkdir(parents=True, exist_ok=True)
    ctx = _build_ssl_context()
    index_sets: Dict[str, Set[str]] = {}

    for key, url in NSE_INDEX_URLS.items():
        cache_file = INDICES_DIR / f"{key.lower()}.csv"
        syms: Set[str] = set()
        if force_refresh or not cache_file.exists():
            try:
                req = urllib.request.Request(url, headers=YF_HEADERS)
                with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                    raw = resp.read().decode("utf-8-sig", errors="replace")
                if "Symbol" in raw or "SYMBOL" in raw:
                    cache_file.write_text(raw, encoding="utf-8")
            except Exception:
                pass
        if cache_file.exists():
            with open(cache_file, "r", encoding="utf-8-sig", errors="replace") as f:
                for rec in csv.DictReader(f):
                    sym = (rec.get("Symbol") or rec.get("SYMBOL") or "").strip().upper()
                    if sym:
                        syms.add(sym)
        index_sets[key] = syms

    print("Loaded NSE Indices: " + ", ".join(f"{k}={len(v)}" for k, v in index_sets.items()))
    return index_sets


def load_52w_high_low(force_refresh: bool = False) -> Dict[str, Tuple[float, str]]:
    """
    Download official NSE CM_52_wk_High_low_DDMMYYYY.csv (with 2-line disclaimer skip).
    Returns {SYMBOL: (adjusted_52w_high, high_date_str)}.
    """
    ctx = _build_ssl_context()
    if force_refresh or not W52_CACHE_FILE.exists():
        cur = date.today()
        for _ in range(10):
            if cur.weekday() < 5:
                url = NSE_52W_URL.format(dmy=cur.strftime("%d%m%Y"))
                try:
                    req = urllib.request.Request(url, headers=YF_HEADERS)
                    with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                        raw = resp.read().decode("utf-8-sig", errors="replace")
                    if "SYMBOL" in raw.upper() and "HIGH" in raw.upper():
                        W52_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                        W52_CACHE_FILE.write_text(raw, encoding="utf-8")
                        print(f"Downloaded official NSE 52W High/Low ({cur.strftime('%d-%b-%Y')})")
                        break
                except Exception:
                    pass
            cur -= timedelta(days=1)

    w52_map: Dict[str, Tuple[float, str]] = {}
    if W52_CACHE_FILE.exists():
        lines = W52_CACHE_FILE.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        # Find actual CSV header line (skip NSE disclaimer lines)
        hdr_idx = 0
        for idx, line in enumerate(lines[:10]):
            if "SYMBOL" in line.upper() and "SERIES" in line.upper():
                hdr_idx = idx
                break
        reader = csv.DictReader(lines[hdr_idx:])
        for rec in reader:
            norm = {str(k).strip().lower(): str(v).strip() for k, v in rec.items() if k}
            srs = norm.get("series", "").upper()
            if srs not in ("EQ", "BE", ""):
                continue
            sym = norm.get("symbol", "").upper()
            if not sym:
                continue
            hi = _parse_float(
                norm.get("adjusted_52_week_high")
                or norm.get("52_week_high")
                or norm.get("52 week high")
                or "0"
            )
            hi_dt = (
                norm.get("52_week_high_date")
                or norm.get("52 week high date")
                or ""
            )
            if hi > 0:
                w52_map[sym] = (hi, hi_dt)

    print(f"Loaded official NSE 52W Highs: {len(w52_map)} symbols")
    return w52_map


def _calc_52w_fields(sym: str, close_px: float, w52_map: Dict[str, Tuple[float, str]]) -> Dict[str, object]:
    hi, hi_dt = w52_map.get(sym, (0.0, ""))
    if hi <= 0:
        # Fallback to max high from cached 120-day bars if missing in NSE 52W CSV
        bars = load_cached_bars(sym, MCAP_OHLCV_DIR)
        if bars:
            hi = max(b.high for b in bars)
    if hi <= 0 or close_px <= 0:
        return {"w52_high": 0.0, "pct_from_52w": None, "w52_date": hi_dt}
    # If today's close exceeds yesterday's 52W high, stock is AT new 52W High (0.0%)
    eff_hi = max(hi, close_px)
    pct_from = ((close_px - eff_hi) / eff_hi) * 100.0
    return {"w52_high": round(eff_hi, 2), "pct_from_52w": round(pct_from, 2), "w52_date": hi_dt}


def load_latest_institutional_bulk_deals(
    index_sets: Dict[str, Set[str]],
    w52_map: Dict[str, Tuple[float, str]],
    mcap_map: Dict[str, float],
    force_refresh: bool = True,
) -> List[Dict[str, object]]:
    """
    Fetch latest NSE Bulk Deals (tries nsearchives bulk.csv -> live snapshot API -> local CSV fallback),
    filter out HFT/jobbers & passive index funds via `filter_smart_money_deals`, and return clean records.
    """
    rows: List[BulkDealRow] = []

    if force_refresh:
        # 1. Official static archive bulk.csv (zero Akamai bot-wall)
        try:
            req = urllib.request.Request(NSE_BULK_ARCHIVE_URL, headers=YF_HEADERS)
            with urllib.request.urlopen(req, timeout=15, context=_build_ssl_context()) as resp:
                raw = resp.read().decode("utf-8-sig", errors="replace")
            if "Symbol" in raw or "SYMBOL" in raw:
                BULK_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                BULK_CACHE_FILE.write_text(raw, encoding="utf-8")
                rows = load_bulk_deals_from_csv(BULK_CACHE_FILE)
        except Exception:
            pass

        # 2. Live NSE snapshot API fallback
        if not rows:
            try:
                rows = fetch_daily_bulk_deals()
            except Exception:
                pass

    if not rows and BULK_CACHE_FILE.exists():
        rows = load_bulk_deals_from_csv(BULK_CACHE_FILE)

    # 3. Local historical Bulk-Deals-*.csv fallback (latest 7 trading days)
    if not rows:
        local_csvs = sorted(config.BASE_DIR.glob("Bulk-Deals-*.csv"))
        if local_csvs:
            all_local = load_bulk_deals_from_csv(local_csvs[-1])
            if all_local:
                max_dt = max(r.trade_date for r in all_local)
                cutoff = max_dt - timedelta(days=10)
                rows = [r for r in all_local if r.trade_date >= cutoff]

    if not rows:
        return []

    # Filter out HFT/jobbers & passive index funds; show both institutional & large net delivery buys (>= Rs 5 Cr)
    cands = filter_smart_money_deals(rows, min_buy_value_cr=5.0, require_institutional=False)
    # Keep latest 40 highest-conviction deals
    cands.sort(key=lambda c: (c.trade_date, len(c.institutional_buyers) > 0, c.net_buy_value_cr), reverse=True)

    out: List[Dict[str, object]] = []
    for c in cands[:40]:
        bars = load_cached_bars(c.symbol, MCAP_OHLCV_DIR)
        close_px = bars[-1].close if bars else c.weighted_buy_price
        w52 = _calc_52w_fields(c.symbol, close_px, w52_map)
        out.append({
            "date": c.trade_date.strftime("%d %b %Y"),
            "symbol": c.symbol,
            "mcap_cr": round(mcap_map.get(c.symbol, 0.0), 1),
            "indices": _tags_for_symbol(c.symbol, index_sets),
            "net_buy_cr": round(c.net_buy_value_cr, 2),
            "watp": round(c.weighted_buy_price, 2),
            "close": round(close_px, 2),
            "buyers": ", ".join(c.institutional_buyers or c.buyers)[:65],
            "is_institutional": bool(c.institutional_buyers),
            "score": c.score,
            **w52,
        })

    print(f"Prepared Institutional/Smart-Money Bulk Deals: {len(out)} deals")
    return out


def load_all_bulk_deals_with_rvol(
    index_sets: Dict[str, Set[str]],
    w52_map: Dict[str, Tuple[float, str]],
    mcap_map: Dict[str, float],
) -> List[Dict[str, object]]:
    """Return ALL unique symbols from the latest NSE bulk.csv with 100D RVOL, EOD Chg %, and Deal summary."""
    rows: List[BulkDealRow] = []
    if BULK_CACHE_FILE.exists():
        rows = load_bulk_deals_from_csv(BULK_CACHE_FILE)
    if not rows:
        local_csvs = sorted(config.BASE_DIR.glob("Bulk-Deals-*.csv"))
        if local_csvs:
            all_local = load_bulk_deals_from_csv(local_csvs[-1])
            if all_local:
                max_dt = max(r.trade_date for r in all_local)
                rows = [r for r in all_local if r.trade_date == max_dt]
    if not rows:
        return []

    by_sym: Dict[str, List[BulkDealRow]] = {}
    for r in rows:
        by_sym.setdefault(r.symbol, []).append(r)

    out: List[Dict[str, object]] = []
    for sym, srows in by_sym.items():
        buy_cr = sum((r.quantity * r.price) / 1e7 for r in srows if r.side == "BUY")
        sell_cr = sum((r.quantity * r.price) / 1e7 for r in srows if r.side == "SELL")
        tot_qty = sum(r.quantity for r in srows)
        watp = (sum(r.quantity * r.price for r in srows) / tot_qty) if tot_qty > 0 else srows[0].price
        side = "BUY/SELL" if (buy_cr > 0 and sell_cr > 0) else ("BUY" if buy_cr > 0 else "SELL")
        latest_deal_dt = max(r.trade_date for r in srows)

        bars = load_cached_bars(sym, MCAP_OHLCV_DIR)
        if not bars:
            bars = load_cached_bars(sym, config.OHLCV_CACHE_DIR)
        close_px = bars[-1].close if bars else watp
        eod_chg_pct = 0.0
        rvol_val = 0.0
        streak = 0
        if bars:
            if len(bars) >= 2 and bars[-2].close > 0:
                eod_chg_pct = ((bars[-1].close - bars[-2].close) / bars[-2].close) * 100.0
            rvol_val = _rvol(bars[-1])
            for idx in range(len(bars) - 1, -1, -1):
                if _rvol(bars[idx]) > 1.0:
                    streak += 1
                else:
                    break

        uniq_clients: List[str] = []
        for r in sorted(srows, key=lambda x: -(x.quantity * x.price)):
            if r.client_name and r.client_name not in uniq_clients:
                uniq_clients.append(r.client_name)
        w52 = _calc_52w_fields(sym, close_px, w52_map)
        out.append({
            "date": latest_deal_dt.strftime("%d %b %Y"),
            "symbol": sym,
            "mcap_cr": round(mcap_map.get(sym, 0.0), 1),
            "indices": _tags_for_symbol(sym, index_sets),
            "side": side,
            "buy_cr": round(buy_cr, 2),
            "sell_cr": round(sell_cr, 2),
            "total_cr": round(buy_cr + sell_cr, 2),
            "deals_count": len(srows),
            "watp": round(watp, 2),
            "close": round(close_px, 2),
            "chg_pct": round(eod_chg_pct, 2),
            "rvol": round(rvol_val, 2),
            "streak": streak,
            "buyers": ", ".join(uniq_clients[:3])[:70],
            **w52,
        })

    out.sort(key=lambda x: (-x["rvol"], -x["total_cr"]))
    print(f"Prepared All NSE Bulk Deals with RVOL: {len(out)} symbols")
    return out


def _tags_for_symbol(sym: str, index_sets: Dict[str, Set[str]]) -> List[str]:
    return [k for k in ("NIFTY50", "NIFTY100", "NIFTY200", "NIFTY500") if sym in index_sets.get(k, set())]


def _compute_today_follow_throughs(
    latest_dt: date,
    index_sets: Dict[str, Set[str]],
    w52_map: Dict[str, Tuple[float, str]],
    mcap_map: Dict[str, float],
    max_pause_age: int = 3,
) -> List[Dict[str, object]]:
    triggered: List[Dict[str, object]] = []
    for sym, mc in mcap_map.items():
        bars = load_cached_bars(sym, MCAP_OHLCV_DIR)
        if len(bars) < 28:
            continue
        today_bar = bars[-1]
        prev_day = bars[-2]
        if today_bar.trade_date != latest_dt:
            continue
        if not (today_bar.close > today_bar.open and today_bar.close > prev_day.close):
            continue

        for age in range(1, max_pause_age + 1):
            red_idx = len(bars) - 1 - age
            if red_idx < 25:
                continue
            red_bar = bars[red_idx]
            if red_bar.close < 30.0:
                continue
            if not (red_bar.close < red_bar.open and _rvol(red_bar) > 1.0):
                continue

            trigger_px = round(red_bar.high * 1.001, 2)
            sl_px = round(red_bar.low * 0.997, 2)
            if today_bar.high < trigger_px:
                continue

            valid_mid = True
            for mid_idx in range(red_idx + 1, len(bars) - 1):
                mb = bars[mid_idx]
                if mb.high >= trigger_px or mb.close < sl_px or _rvol(mb) <= 1.0:
                    valid_mid = False
                    break
            if not valid_mid:
                continue

            streak = 0
            rvols = []
            prior_greens = 0
            for idx in range(red_idx, -1, -1):
                rv = _rvol(bars[idx])
                if rv > 1.0:
                    streak += 1
                    rvols.append(rv)
                    if idx < red_idx and streak <= 4 and bars[idx].close > bars[idx].open:
                        prior_greens += 1
                else:
                    break

            if streak < 3 or prior_greens == 0 or max(rvols[:5]) < 2.0:
                continue

            chg_pct = ((today_bar.close - prev_day.close) / prev_day.close) * 100.0 if prev_day.close > 0 else 0.0
            rv_today = _rvol(today_bar)
            w52 = _calc_52w_fields(sym, today_bar.close, w52_map)
            triggered.append({
                "symbol": sym,
                "mcap_cr": round(mc, 1),
                "indices": _tags_for_symbol(sym, index_sets),
                "pause_age": age,
                "red_date": red_bar.trade_date.strftime("%d %b"),
                "prev_red_date": red_bar.trade_date.strftime("%d %b"),
                "trigger_high": trigger_px,
                "today_close": round(today_bar.close, 2),
                "today_high": round(today_bar.high, 2),
                "chg_pct": round(chg_pct, 2),
                "rvol": round(rv_today, 2),
                "streak": streak + (age - 1) + (1 if rv_today > 1.0 else 0),
                "turnover_cr": round((today_bar.close * today_bar.volume) / 1e7, 1),
                **w52,
            })
            break

    triggered.sort(key=lambda x: (x["pause_age"], -x["chg_pct"], -x["rvol"]))
    return triggered


def build_web_bundle(sync_latest: bool = True, min_mcap_cr: float = 1000.0) -> Path:
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    index_sets = load_nifty_indices(force_refresh=sync_latest)
    w52_map = load_52w_high_low(force_refresh=sync_latest)

    pos_hits = run_screener(
        universe="mcap1000",
        min_mcap_cr=min_mcap_cr,
        min_rvol=1.0,
        min_streak=1,
        sync_latest=sync_latest,
        top_n=10,
    )

    mcap_map = fetch_mcap_universe(min_mcap_cr=min_mcap_cr, force_refresh=False)
    latest_dt, red_hits = build_red_pause_watchlist(min_mcap_cr=min_mcap_cr, max_pause_age=3)
    triggered_today = _compute_today_follow_throughs(latest_dt, index_sets, w52_map, mcap_map)
    bulk_deals = load_latest_institutional_bulk_deals(index_sets, w52_map, mcap_map, force_refresh=sync_latest)
    bulk_deals_all = load_all_bulk_deals_with_rvol(index_sets, w52_map, mcap_map)

    positive_records = []
    for h in pos_hits:
        w52 = _calc_52w_fields(h.symbol, h.close, w52_map)
        positive_records.append({
            "symbol": h.symbol,
            "mcap_cr": round(h.mcap_cr, 1),
            "indices": _tags_for_symbol(h.symbol, index_sets),
            "close": h.close,
            "chg_pct": h.day_chg_pct,
            "rvol": h.rvol_100,
            "streak": h.rvol_streak,
            "turnover_cr": h.turnover_cr,
            "high": h.high,
            "low": h.low,
            **w52,
        })

    red_pause_records = []
    for h in red_hits:
        w52 = _calc_52w_fields(h[0], round(h[2], 2), w52_map)
        red_pause_records.append({
            "symbol": h[0],
            "mcap_cr": round(h[1], 1),
            "indices": _tags_for_symbol(h[0], index_sets),
            "close": round(h[2], 2),
            "rvol": round(h[3], 2),
            "peak_rvol": round(h[4], 2),
            "streak": int(h[5]),
            "entry_above": round(h[6], 2),
            "sl_below": round(h[7], 2),
            "sl_pct": round(h[8], 2),
            "turnover_cr": round(h[9], 1),
            "pause_age": int(h[10]),
            "red_date": h[11],
            "is_mid_small": h[1] <= 20000.0,
            **w52,
        })

    # 52-Week High Breakouts: Positive + Green 100D RVOL within 3% of official NSE 52W High
    w52_breakouts = sorted(
        [
            r for r in positive_records
            if r.get("pct_from_52w") is not None and r["pct_from_52w"] >= -3.0
        ],
        key=lambda r: (-r["pct_from_52w"], -r["streak"], -r["rvol"]),
    )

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
            "red_pause_1d": sum(1 for r in red_pause_records if r["pause_age"] == 1),
            "red_pause_2d": sum(1 for r in red_pause_records if r["pause_age"] == 2),
            "red_pause_3d": sum(1 for r in red_pause_records if r["pause_age"] == 3),
            "red_pause_mid_small": sum(1 for r in red_pause_records if r["is_mid_small"]),
            "triggered_today_count": len(triggered_today),
            "triggered_1d": sum(1 for r in triggered_today if r["pause_age"] == 1),
            "triggered_2d": sum(1 for r in triggered_today if r["pause_age"] == 2),
            "triggered_3d": sum(1 for r in triggered_today if r["pause_age"] == 3),
            "positive_green_count": len(positive_records),
            "positive_rvol2x_count": sum(1 for r in positive_records if r["rvol"] >= 2.0),
            "w52_breakout_count": len(w52_breakouts),
            "bulk_deals_count": len(bulk_deals),
            "bulk_deals_all_count": len(bulk_deals_all),
        },
        "focus_tight_sl": focus_tight_sl,
        "focus_high_rvol": focus_high_rvol,
        "triggered_today": triggered_today,
        "red_pause": red_pause_records,
        "positive_green": positive_records,
        "w52_breakouts": w52_breakouts,
        "bulk_deals": bulk_deals,
        "bulk_deals_all": bulk_deals_all,
    }

    json_path = DOCS_DATA_DIR / "latest.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    with open(DOCS_DATA_DIR / "red_pause_latest.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Symbol", "Pause_Age", "Red_Date", "Indices", "Market_Cap_Cr", "Close", "From_52W_High_Pct",
            "RVOL_Today", "Peak_RVOL", "Streak_Days", "Entry_Above_High", "SL_Below_Low", "SL_Pct",
        ])
        for r in red_pause_records:
            w.writerow([
                r["symbol"], f"{r['pause_age']}D", r["red_date"], "/".join(r["indices"]), r["mcap_cr"],
                r["close"], r.get("pct_from_52w"), r["rvol"], r["peak_rvol"], r["streak"],
                r["entry_above"], r["sl_below"], f"{r['sl_pct']}%",
            ])

    with open(DOCS_DATA_DIR / "rvol_positive_latest.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "Symbol", "Indices", "Market_Cap_Cr", "Close", "From_52W_High_Pct", "Day_Chg_Pct",
            "RVOL_100", "Streak_Days", "Turnover_Cr",
        ])
        for r in positive_records:
            w.writerow([
                r["symbol"], "/".join(r["indices"]), r["mcap_cr"], r["close"], r.get("pct_from_52w"),
                f"{r['chg_pct']}%", r["rvol"], r["streak"], r["turnover_cr"],
            ])

    print(f"\nWeb bundle ready -> {json_path} | 52W Breakouts={len(w52_breakouts)} | Bulk Deals={len(bulk_deals)}")
    return json_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build static JSON & CSV bundle for GitHub Pages")
    parser.add_argument("--no-sync", action="store_true", help="Use cached NSE Bhavcopy without downloading")
    parser.add_argument("--min-mcap", type=float, default=1000.0)
    args = parser.parse_args()
    build_web_bundle(sync_latest=not args.no_sync, min_mcap_cr=args.min_mcap)


if __name__ == "__main__":
    main()
