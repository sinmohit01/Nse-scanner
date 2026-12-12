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
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import config
from market_snapshot import build_market_snapshot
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
BULK_HISTORY_FILE = DOCS_DATA_DIR / "bulk_history.json"
PRICE_BAND_CACHE_FILE = config.DATA_DIR / "nse_price_bands.csv"
NSE_EQ_LIST_CACHE = config.DATA_DIR / "nse_equity_l.csv"
NSE_SME_LIST_CACHE = config.DATA_DIR / "nse_sme_equity_l.csv"
IPO_QIB_CACHE = config.DATA_DIR / "ipo_qib_cache.json"
IST = timezone(timedelta(hours=5, minutes=30))

NSE_INDEX_URLS = {
    "NIFTY50": "https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv",
    "NIFTY100": "https://nsearchives.nseindia.com/content/indices/ind_nifty100list.csv",
    "NIFTY200": "https://nsearchives.nseindia.com/content/indices/ind_nifty200list.csv",
    "NIFTY500": "https://nsearchives.nseindia.com/content/indices/ind_nifty500list.csv",
}
NSE_52W_URL = "https://nsearchives.nseindia.com/content/CM_52_wk_High_low_{dmy}.csv"
NSE_BULK_ARCHIVE_URL = "https://nsearchives.nseindia.com/content/equities/bulk.csv"
NSE_PRICE_BAND_URL = "https://nsearchives.nseindia.com/content/equities/sec_list.csv"
NSE_EQ_LIST_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
NSE_SME_LIST_URL = "https://nsearchives.nseindia.com/content/equities/SME_EQUITY_L.csv"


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


def _summarize_bulk_day_rows(
    day_iso: str,
    raw_items: List[Dict[str, object]],
    index_sets: Dict[str, Set[str]],
    w52_map: Dict[str, Tuple[float, str]],
    mcap_map: Dict[str, float],
    repeat_map: Dict[str, List[str]],
) -> List[Dict[str, object]]:
    by_sym: Dict[str, List[Dict[str, object]]] = {}
    for r in raw_items:
        sym = str(r.get("symbol") or "").upper()
        if sym:
            by_sym.setdefault(sym, []).append(r)

    dt_obj = datetime.strptime(day_iso, "%Y-%m-%d").date()
    dt_disp = dt_obj.strftime("%d %b %Y")
    out: List[Dict[str, object]] = []

    for sym, srows in by_sym.items():
        buy_cr = sum((float(r["qty"]) * float(r["price"])) / 1e7 for r in srows if r["side"] == "BUY")
        sell_cr = sum((float(r["qty"]) * float(r["price"])) / 1e7 for r in srows if r["side"] == "SELL")
        tot_qty = sum(float(r["qty"]) for r in srows)
        watp = (sum(float(r["qty"]) * float(r["price"]) for r in srows) / tot_qty) if tot_qty > 0 else float(srows[0]["price"])
        side = "BUY/SELL" if (buy_cr > 0 and sell_cr > 0) else ("BUY" if buy_cr > 0 else "SELL")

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
        for r in sorted(srows, key=lambda x: -(float(x["qty"]) * float(x["price"]))):
            cname = str(r.get("client") or "").strip()
            if cname and cname not in uniq_clients:
                uniq_clients.append(cname)
        w52 = _calc_52w_fields(sym, close_px, w52_map)
        rep_dates = repeat_map.get((day_iso, sym), [])
        out.append({
            "date": dt_disp,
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
            "repeat_days": len(rep_dates),
            "repeat_dates": rep_dates,
            "buyers": ", ".join(uniq_clients[:3])[:70],
            **w52,
        })

    out.sort(key=lambda x: (-x["repeat_days"], -x["rvol"], -x["total_cr"]))
    return out


def load_3day_bulk_deals_with_rvol(
    index_sets: Dict[str, Set[str]],
    w52_map: Dict[str, Tuple[float, str]],
    mcap_map: Dict[str, float],
    max_days: int = 3,
    max_streak_days: int = 20,
) -> Tuple[List[Dict[str, object]], List[Dict[str, object]], Dict[str, List[str]]]:
    """
    Display ONLY the latest 3 Bulk Deal trading days in the UI, while tracking up to 20
    trading days of symbol history in `docs/data/bulk_history.json` so stocks repeating
    continuously for 2, 3, 4, 5+ consecutive days get the exact number of stars.
    """
    history_days: Dict[str, List[Dict[str, object]]] = {}
    symbol_dates: Dict[str, List[str]] = {}

    if BULK_HISTORY_FILE.exists():
        try:
            loaded = json.loads(BULK_HISTORY_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                if "days" in loaded and isinstance(loaded["days"], dict):
                    history_days = loaded["days"]
                    symbol_dates = loaded.get("symbol_dates") or {}
                else:
                    history_days = loaded
                    for iso, items in loaded.items():
                        if isinstance(items, list):
                            symbol_dates[iso] = sorted({str(r.get("symbol") or "").upper() for r in items if r.get("symbol")})
        except Exception:
            history_days = {}
            symbol_dates = {}

    def _ingest_rows(rows_in: List[BulkDealRow], store_full: bool = True) -> None:
        by_dt: Dict[str, List[Dict[str, object]]] = {}
        for r in rows_in:
            iso = r.trade_date.strftime("%Y-%m-%d")
            by_dt.setdefault(iso, []).append({
                "symbol": r.symbol,
                "client": r.client_name,
                "side": r.side,
                "qty": r.quantity,
                "price": r.price,
            })
        for iso, items in by_dt.items():
            if items:
                if store_full:
                    history_days[iso] = items
                symbol_dates[iso] = sorted({str(x["symbol"]).upper() for x in items if x.get("symbol")})

    if BULK_CACHE_FILE.exists():
        _ingest_rows(load_bulk_deals_from_csv(BULK_CACHE_FILE), store_full=True)

    if len(history_days) < max_days or len(symbol_dates) < 12:
        local_csvs = sorted(config.BASE_DIR.glob("Bulk-Deals-*.csv"))
        if local_csvs:
            all_local = load_bulk_deals_from_csv(local_csvs[-1])
            if all_local:
                all_dates = sorted({r.trade_date for r in all_local}, reverse=True)
                for dt_cand in all_dates[:max_streak_days]:
                    iso = dt_cand.strftime("%Y-%m-%d")
                    day_rows = [r for r in all_local if r.trade_date == dt_cand]
                    need_full = (iso not in history_days) and (len(history_days) < max_days)
                    if need_full or iso not in symbol_dates:
                        _ingest_rows(day_rows, store_full=need_full)

    if not history_days:
        return [], [], {}

    keep_dates = sorted(history_days.keys(), reverse=True)[:max_days]
    keep_sym_dates = sorted(symbol_dates.keys(), reverse=True)[:max_streak_days]
    trimmed_days = {d: history_days[d] for d in keep_dates}
    trimmed_syms = {d: symbol_dates[d] for d in keep_sym_dates}
    BULK_HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    BULK_HISTORY_FILE.write_text(
        json.dumps({"days": trimmed_days, "symbol_dates": trimmed_syms}),
        encoding="utf-8",
    )

    sym_sets = {iso: set(trimmed_syms.get(iso, [])) for iso in keep_sym_dates}
    repeat_map: Dict[Tuple[str, str], List[str]] = {}
    latest_repeat_map: Dict[str, List[str]] = {}
    for iso in keep_dates:
        if iso not in keep_sym_dates:
            continue
        start_pos = keep_sym_dates.index(iso)
        for sym in sym_sets.get(iso, set()):
            streak_labels: List[str] = []
            for pos in range(start_pos, len(keep_sym_dates)):
                d_iso = keep_sym_dates[pos]
                if sym in sym_sets.get(d_iso, set()):
                    streak_labels.append(datetime.strptime(d_iso, "%Y-%m-%d").strftime("%d %b"))
                else:
                    break
            repeat_map[(iso, sym)] = streak_labels
            if iso == keep_dates[0]:
                latest_repeat_map[sym] = streak_labels

    bulk_deal_days: List[Dict[str, object]] = []
    for idx, iso in enumerate(keep_dates, 1):
        lbl = datetime.strptime(iso, "%Y-%m-%d").strftime("%d %b")
        deals = _summarize_bulk_day_rows(iso, trimmed_days[iso], index_sets, w52_map, mcap_map, repeat_map)
        bulk_deal_days.append({
            "day_num": idx,
            "date": iso,
            "label": lbl,
            "count": len(deals),
            "deals": deals,
        })

    latest_all = bulk_deal_days[0]["deals"] if bulk_deal_days else []
    max_rep = max((len(v) for v in latest_repeat_map.values()), default=0)
    rep_2plus = sum(1 for v in latest_repeat_map.values() if len(v) >= 2)
    print(
        f"Prepared 3-Day NSE Bulk Deals (20D streak tracking): "
        + ", ".join(f"D{d['day_num']}({d['label']})={d['count']}" for d in bulk_deal_days)
        + f" | Repeated(2D+)={rep_2plus} | MaxStreak={max_rep}D"
    )
    return latest_all, bulk_deal_days, latest_repeat_map


def load_nse_price_bands(force_refresh: bool = False) -> Dict[str, float]:
    """Download official NSE sec_list.csv to get exact daily Upper Circuit band (2/5/10/20%)."""
    ctx = _build_ssl_context()
    if force_refresh or not PRICE_BAND_CACHE_FILE.exists():
        try:
            req = urllib.request.Request(NSE_PRICE_BAND_URL, headers=YF_HEADERS)
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                raw = resp.read().decode("utf-8-sig", errors="replace")
            if "Symbol" in raw or "SYMBOL" in raw:
                PRICE_BAND_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
                PRICE_BAND_CACHE_FILE.write_text(raw, encoding="utf-8")
        except Exception:
            pass

    bands: Dict[str, float] = {}
    if PRICE_BAND_CACHE_FILE.exists():
        with open(PRICE_BAND_CACHE_FILE, "r", encoding="utf-8-sig", errors="replace") as f:
            for rec in csv.DictReader(f):
                norm = {str(k).strip().lower(): str(v).strip() for k, v in rec.items() if k}
                sym = norm.get("symbol", "").upper()
                b_str = norm.get("band", "") or norm.get("price band", "")
                if sym and b_str and b_str.lower() != "no band":
                    b_val = _parse_float(b_str.replace("%", ""))
                    if b_val in (2.0, 5.0, 10.0, 20.0):
                        bands[sym] = b_val
    print(f"Loaded official NSE Price Bands: {len(bands)} symbols")
    return bands


def compute_upper_circuit_watchlist(
    latest_dt: date,
    index_sets: Dict[str, Set[str]],
    w52_map: Dict[str, Tuple[float, str]],
    mcap_map: Dict[str, float],
    band_map: Dict[str, float],
) -> List[Dict[str, object]]:
    """
    Detect MCAP > Rs 1,000 Cr NSE stocks that either LOCKED on Upper Circuit or
    TOUCHED Upper Circuit intraday on the latest session (for next-day 9:15 5m ORB breakout).
    """
    uc_list: List[Dict[str, object]] = []
    for sym, mc in mcap_map.items():
        bars = load_cached_bars(sym, MCAP_OHLCV_DIR)
        if len(bars) < 2:
            continue
        today_bar = bars[-1]
        prev_bar = bars[-2]
        if today_bar.trade_date != latest_dt or prev_bar.close <= 0:
            continue

        high_chg = ((today_bar.high - prev_bar.close) / prev_bar.close) * 100.0
        close_chg = ((today_bar.close - prev_bar.close) / prev_bar.close) * 100.0

        band = band_map.get(sym, 0.0)
        # Strictly 20% Upper Circuit stocks only (exclude 2%, 5%, and 10% bands)
        if band > 0 and band != 20.0:
            continue
        uc_status = ""
        if close_chg >= 19.6:
            band, uc_status = 20.0, "UC LOCKED"
        elif high_chg >= 19.6:
            band, uc_status = 20.0, "UC TOUCHED"

        if not uc_status:
            continue

        rv_today = _rvol(today_bar)
        streak = 0
        for idx in range(len(bars) - 1, -1, -1):
            if _rvol(bars[idx]) > 1.0:
                streak += 1
            else:
                break
        w52 = _calc_52w_fields(sym, today_bar.close, w52_map)
        uc_list.append({
            "symbol": sym,
            "mcap_cr": round(mc, 1),
            "indices": _tags_for_symbol(sym, index_sets),
            "close": round(today_bar.close, 2),
            "high": round(today_bar.high, 2),
            "low": round(today_bar.low, 2),
            "chg_pct": round(close_chg, 2),
            "high_chg_pct": round(high_chg, 2),
            "band_pct": int(band),
            "uc_status": uc_status,
            "rvol": round(rv_today, 2),
            "streak": streak,
            "turnover_cr": round((today_bar.close * today_bar.volume) / 1e7, 1),
            **w52,
        })

    uc_list.sort(key=lambda x: (0 if x["uc_status"] == "UC LOCKED" else 1, -x["band_pct"], -x["chg_pct"], -x["rvol"]))
    print(f"Prepared Upper Circuit Watchlist (MCAP>1K): {len(uc_list)} stocks")
    return uc_list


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


def _clean_html(text: str) -> str:
    s = re.sub(r"<a[^>]*__cf_email__[^>]*>.*?</a>", " ", str(text or ""), flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = s.replace("&amp;", "&").replace("&#160;", " ").replace("&nbsp;", " ")
    s = re.sub(r"\[?\s*email\s*protected\s*\]?", " ", s, flags=re.I)
    return re.sub(r"\s+", " ", s).strip()


def _parse_opt_num(val: object) -> Optional[float]:
    s = _clean_html(str(val or "")).replace(",", "").replace("x", "").replace("X", "").replace("%", "").strip()
    if not s or s in ("-", "--", "N/A", "NA"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def _norm_company(name: str) -> str:
    s = _clean_html(name)
    s = re.sub(r"\s*(?:GMP\s*:|@|email\s*160\s*protected).*$", "", s, flags=re.I)
    s = re.sub(r"\b(?:IPO|Mainboard|Mainline|SME|NSE|BSE)\b.*$", "", s, flags=re.I)
    s = s.lower()
    s = re.sub(
        r"\b(limited|ltd|india|indian|ipo|nse|bse|sme|private|pvt|industries|enterprises|technologies|solutions|infra|infrastructure|holdings|holding|co|corp|corporation|services|systems|ventures)\b",
        " ",
        s,
    )
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _parse_nse_dt(raw: str) -> Optional[date]:
    s = (raw or "").strip()
    for fmt in ("%d-%b-%Y", "%d-%B-%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def _fetch_url_text(url: str, timeout: int = 18) -> Optional[str]:
    hdr = dict(YF_HEADERS)
    hdr["Accept"] = "text/html,application/xhtml+xml,application/json,text/csv,text/plain,*/*"
    req = urllib.request.Request(url, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_build_ssl_context()) as resp:
            return resp.read().decode("utf-8-sig", errors="replace")
    except Exception:
        return None


def _parse_investorgain_sub_html(raw: str, qib_map: Dict[str, Dict[str, Optional[float]]]) -> int:
    """Parse InvestorGain HTML subscription tables dynamically using <th> column headers."""
    added = 0
    for tbl in re.findall(r"<table[^>]*>(.*?)</table>", raw, flags=re.S | re.I):
        ths = [_clean_html(x).lower() for x in re.findall(r"<th[^>]*>(.*?)</th>", tbl, flags=re.S | re.I)]
        qib_idx = next((i for i, h in enumerate(ths) if "qib" in h), None)
        tot_idx = next((i for i, h in enumerate(ths) if "total" in h), None)
        px_idx = next((i for i, h in enumerate(ths) if "price" in h), None)
        name_idx = next((i for i, h in enumerate(ths) if "ipo" in h or "company" in h or "name" in h), 0)
        if qib_idx is None:
            continue
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, flags=re.S | re.I):
            tds = [_clean_html(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S | re.I)]
            if len(tds) <= max(name_idx, qib_idx):
                continue
            cname = re.sub(r"\s*(?:GMP\s*:|@).*$", "", tds[name_idx], flags=re.I).strip()
            key = _norm_company(cname)
            if not key:
                continue
            qib_v = _parse_opt_num(tds[qib_idx])
            tot_v = _parse_opt_num(tds[tot_idx]) if (tot_idx is not None and tot_idx < len(tds)) else None
            px_v = _parse_opt_num(tds[px_idx]) if (px_idx is not None and px_idx < len(tds)) else None
            if qib_v is None and tot_v is None:
                continue
            prev = qib_map.get(key, {})
            qib_map[key] = {
                "qib": round(qib_v, 2) if qib_v is not None else prev.get("qib"),
                "total": round(tot_v, 2) if tot_v is not None else prev.get("total"),
                "issue_price": round(px_v, 2) if (px_v is not None and px_v > 0) else prev.get("issue_price"),
            }
            added += 1
    return added


def _load_ipo_qib_map(latest_dt: date, force_refresh: bool) -> Dict[str, Dict[str, Optional[float]]]:
    qib_map: Dict[str, Dict[str, Optional[float]]] = {}
    if IPO_QIB_CACHE.exists():
        try:
            loaded = json.loads(IPO_QIB_CACHE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for raw_k, v in loaded.items():
                    clean_k = _norm_company(raw_k)
                    if clean_k and isinstance(v, dict):
                        qib_map[clean_k] = v
        except Exception:
            qib_map = {}

    if force_refresh or len(qib_map) < 100:
        mon_names = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
        urls: List[str] = [
            "https://www.kotakneo.com/ipo/ipo-subscription-status/",
            "https://www.investorgain.com/report/ipo-subscription-live/333/",
        ]
        # Backfill last 13 months if cache has < 100 companies; otherwise refresh only last 2 months
        months_back = 13 if len(qib_map) < 100 else 2
        y, m = latest_dt.year, latest_dt.month
        for _ in range(months_back):
            urls.append(f"https://trendlyne.com/ipo/screener/year-{y}/mainline/{mon_names[m - 1]}/")
            m -= 1
            if m == 0:
                m = 12
                y -= 1
        total_parsed = 0
        for u in urls:
            raw = _fetch_url_text(u, timeout=18)
            if raw:
                total_parsed += _parse_investorgain_sub_html(raw, qib_map)
        if total_parsed > 0 or qib_map:
            IPO_QIB_CACHE.parent.mkdir(parents=True, exist_ok=True)
            IPO_QIB_CACHE.write_text(json.dumps(qib_map, indent=2, sort_keys=True), encoding="utf-8")
            print(f"Loaded IPO QIB subscription cache: {len(qib_map)} companies (parsed {total_parsed} rows)")
    return qib_map


def build_ipo_listed_bundle(
    sync_latest: bool,
    mcap_map: Dict[str, float],
    w52_map: Dict[str, Tuple[float, str]],
    latest_dt: date,
) -> List[Dict[str, object]]:
    """Build docs/data/ipo_listed.json and docs/data/ipo_listed.csv with QIB subscription (x)."""
    cutoff = latest_dt - timedelta(days=365)
    listings: List[Dict[str, object]] = []
    seen: Set[str] = set()

    for seg, url, cache_path in (
        ("Mainboard", NSE_EQ_LIST_URL, NSE_EQ_LIST_CACHE),
        ("SME", NSE_SME_LIST_URL, NSE_SME_LIST_CACHE),
    ):
        if sync_latest or not cache_path.exists():
            raw = _fetch_url_text(url, timeout=18)
            if raw and "SYMBOL" in raw.upper():
                cache_path.parent.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(raw, encoding="utf-8")
        if not cache_path.exists():
            continue
        with open(cache_path, "r", encoding="utf-8-sig", errors="replace") as f:
            for rec in csv.DictReader(f):
                norm = {str(k).strip().lower(): str(v).strip() for k, v in rec.items() if k}
                sym = norm.get("symbol", "").upper()
                if not sym or sym in seen or sym.endswith("BEES") or sym.endswith("ETF"):
                    continue
                srs = norm.get("series", "").upper()
                if seg == "Mainboard" and srs not in ("EQ", "BE", "BZ", ""):
                    continue
                dt = _parse_nse_dt(norm.get("date of listing", ""))
                if not dt or dt < cutoff:
                    continue
                seen.add(sym)
                listings.append({"symbol": sym, "company_name": norm.get("name of company", sym), "segment": seg, "listing_date": dt})

    if not listings and MCAP_OHLCV_DIR.exists():
        bar_counts = []
        max_bars = 0
        for fp in sorted(MCAP_OHLCV_DIR.glob("*.csv")):
            b = load_cached_bars(fp.stem.upper(), MCAP_OHLCV_DIR)
            if b:
                max_bars = max(max_bars, len(b))
                bar_counts.append((fp.stem.upper(), b))
        thresh = max(20, max_bars - 10)
        for sym, b in bar_counts:
            if len(b) < thresh and b[0].trade_date >= cutoff:
                listings.append({"symbol": sym, "company_name": sym, "segment": "Mainboard", "listing_date": b[0].trade_date})

    qib_map = _load_ipo_qib_map(latest_dt, force_refresh=sync_latest)

    def _find_qib(sym: str, cname: str) -> Dict[str, Optional[float]]:
        if not qib_map:
            return {}
        nk = _norm_company(cname)
        if nk in qib_map:
            return qib_map[nk]
        sk = sym.lower()
        if sk in qib_map:
            return qib_map[sk]
        nk_compact = nk.replace(" ", "")
        toks = [t for t in nk.split() if len(t) >= 3]
        best, best_sc = {}, 0.0
        for k, v in qib_map.items():
            kc = k.replace(" ", "")
            if sk and (sk == kc or (len(sk) >= 5 and sk in kc)):
                return v
            if nk_compact and kc and (nk_compact == kc or (len(kc) >= 6 and (kc in nk_compact or nk_compact in kc))):
                return v
            kt = [t for t in k.split() if len(t) >= 3]
            if toks and kt:
                common_set = set(toks) & set(kt)
                common = len(common_set)
                sc = common / min(len(set(toks)), len(set(kt)))
                if (common >= 2 and sc >= 0.6) or (common == 1 and len(toks) == 1 and len(next(iter(common_set))) >= 5):
                    if sc > best_sc:
                        best_sc, best = sc, v
        return best if best_sc >= 0.6 else {}

    records: List[Dict[str, object]] = []
    for item in listings:
        sym = str(item["symbol"])
        cname = str(item["company_name"])
        seg = str(item["segment"])
        list_dt: date = item["listing_date"]
        bars = load_cached_bars(sym, MCAP_OHLCV_DIR) or load_cached_bars(sym, config.OHLCV_CACHE_DIR)
        if not bars:
            continue
        first_b, last_b = bars[0], bars[-1]
        prev_c = bars[-2].close if len(bars) >= 2 else first_b.open
        day_chg = ((last_b.close - prev_c) / prev_c * 100.0) if prev_c > 0 else 0.0
        listing_hi = round(first_b.high, 2)
        listing_cl = round(first_b.close, 2)
        post_hi = round(max(b.high for b in bars), 2)
        if sym in w52_map and w52_map[sym][0] > post_hi:
            post_hi = round(w52_map[sym][0], 2)
        pct_from_hi = round(((last_b.close - post_hi) / post_hi) * 100.0, 2) if post_hi > 0 else None

        qinfo = _find_qib(sym, cname)
        qib_sub = qinfo.get("qib")
        tot_sub = qinfo.get("total")
        issue_px = qinfo.get("issue_price")
        base_ref = issue_px if (issue_px and issue_px > 0) else listing_cl
        gain_list = round(((last_b.close - base_ref) / base_ref) * 100.0, 2) if base_ref > 0 else 0.0
        rv_val = round(_rvol(last_b), 2)
        streak = 0
        for idx in range(len(bars) - 1, -1, -1):
            if _rvol(bars[idx]) > 1.0:
                streak += 1
            else:
                break
        records.append({
            "symbol": sym,
            "company_name": cname[:42],
            "segment": seg,
            "listing_date": list_dt.strftime("%Y-%m-%d"),
            "listing_date_disp": list_dt.strftime("%d %b %Y"),
            "days_listed": max(0, (latest_dt - list_dt).days),
            "mcap_cr": round(mcap_map.get(sym, 0.0), 1),
            "issue_price": issue_px,
            "qib_sub": qib_sub,
            "total_sub": tot_sub,
            "close": round(last_b.close, 2),
            "chg_pct": round(day_chg, 2),
            "listing_high": listing_hi,
            "listing_close": listing_cl,
            "post_ipo_high": post_hi,
            "pct_from_ipo_high": pct_from_hi,
            "gain_since_listing": gain_list,
            "above_listing_high": bool(last_b.close >= listing_hi),
            "rvol": rv_val,
            "streak": streak,
        })

    records.sort(key=lambda r: (r["listing_date"], r["rvol"]), reverse=True)
    ipo_payload = {
        "trade_date": latest_dt.strftime("%Y-%m-%d"),
        "trade_date_display": latest_dt.strftime("%d %b %Y"),
        "updated_ist": datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST"),
        "stats": {
            "total_count": len(records),
            "mainboard_count": sum(1 for r in records if r["segment"] == "Mainboard"),
            "sme_count": sum(1 for r in records if r["segment"] == "SME"),
            "near_ipo_high_count": sum(1 for r in records if r["pct_from_ipo_high"] is not None and r["pct_from_ipo_high"] >= -3.0),
            "high_qib_count": sum(1 for r in records if r["qib_sub"] is not None and r["qib_sub"] >= 50.0),
            "high_rvol_count": sum(1 for r in records if r["rvol"] >= 2.0),
            "positive_since_listing_count": sum(1 for r in records if r["gain_since_listing"] > 0),
        },
        "ipos": records,
    }
    (DOCS_DATA_DIR / "ipo_listed.json").write_text(json.dumps(ipo_payload, indent=2), encoding="utf-8")
    with open(DOCS_DATA_DIR / "ipo_listed.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Symbol", "Company", "Segment", "Listing_Date", "Days_Listed", "QIB_Sub_x", "Close", "Day_Chg_Pct", "Gain_Since_Listing_Pct", "Listing_High", "Post_IPO_High", "From_IPO_High_Pct", "RVOL", "Streak_Days", "Market_Cap_Cr"])
        for r in records:
            w.writerow([r["symbol"], r["company_name"], r["segment"], r["listing_date_disp"], r["days_listed"], f"{r['qib_sub']}x" if r["qib_sub"] is not None else "", r["close"], f"{r['chg_pct']}%", f"{r['gain_since_listing']}%", r["listing_high"], r["post_ipo_high"], r["pct_from_ipo_high"], r["rvol"], r["streak"], r["mcap_cr"]])
    print(f"Prepared IPO Listed Bundle -> ipo_listed.json | Total={len(records)} | QIB Matched={sum(1 for r in records if r['qib_sub'] is not None)}")
    return records


def build_web_bundle(sync_latest: bool = True, min_mcap_cr: float = 1000.0) -> Path:
    DOCS_DATA_DIR.mkdir(parents=True, exist_ok=True)
    index_sets = load_nifty_indices(force_refresh=sync_latest)
    w52_map = load_52w_high_low(force_refresh=sync_latest)
    band_map = load_nse_price_bands(force_refresh=sync_latest)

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
    build_market_snapshot(DOCS_DATA_DIR / "market.json", mcap_map, index_sets, latest_dt)
    triggered_today = _compute_today_follow_throughs(latest_dt, index_sets, w52_map, mcap_map)
    upper_circuit = compute_upper_circuit_watchlist(latest_dt, index_sets, w52_map, mcap_map, band_map)
    ipo_listed = build_ipo_listed_bundle(sync_latest=sync_latest, mcap_map=mcap_map, w52_map=w52_map, latest_dt=latest_dt)
    bulk_deals = load_latest_institutional_bulk_deals(index_sets, w52_map, mcap_map, force_refresh=sync_latest)
    bulk_deals_all, bulk_deal_days, bulk_repeat_map = load_3day_bulk_deals_with_rvol(index_sets, w52_map, mcap_map)
    for bd in bulk_deals:
        rd = bulk_repeat_map.get(bd["symbol"], [])
        bd["repeat_days"] = len(rd)
        bd["repeat_dates"] = rd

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
            "upper_circuit_count": len(upper_circuit),
            "ipo_listed_count": len(ipo_listed),
        },
        "focus_tight_sl": focus_tight_sl,
        "focus_high_rvol": focus_high_rvol,
        "triggered_today": triggered_today,
        "red_pause": red_pause_records,
        "positive_green": positive_records,
        "w52_breakouts": w52_breakouts,
        "bulk_deals": bulk_deals,
        "bulk_deals_all": bulk_deals_all,
        "bulk_deal_days": bulk_deal_days,
        "upper_circuit": upper_circuit,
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
