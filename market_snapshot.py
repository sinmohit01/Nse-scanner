"""Build the dashboard's end-of-day market breadth and price series from cached bars."""

from __future__ import annotations

import csv
import json
from datetime import date
from pathlib import Path

import config
from ohlcv_fetcher import load_cached_bars
from rvol_screener import MCAP_CSV_PATH, MCAP_OHLCV_DIR, _rvol

HISTORY = 60
BREADTH_DAYS = 30


def company_names() -> dict[str, str]:
    names = {}
    for path, symbol, name in [
        (MCAP_CSV_PATH, "Symbol", "Security_Name"),
        (config.DATA_DIR / "nse_sme_equity_l.csv", "SYMBOL", "NAME OF COMPANY"),
        (config.DATA_DIR / "nse_equity_l.csv", "SYMBOL", "NAME OF COMPANY"),
    ]:
        if path.exists():
            with path.open(encoding="utf-8-sig", errors="replace") as file:
                for row in csv.DictReader(file):
                    key = (row.get(symbol) or "").strip().upper()
                    value = (row.get(name) or "").strip()
                    if key and value:
                        names[key] = value.title() if value.isupper() else value
    return names


def signals(bars, i):
    current = bars[i]
    previous = bars[i - 1].close if i else None
    return {
        "advances": previous is not None and current.close > previous,
        "declines": previous is not None and current.close < previous,
        "high_volume": _rvol(current) >= 2,
        "breakouts": i >= 20 and current.close > max(b.high for b in bars[i - 20:i]),
    }


def build_market_snapshot(output: Path, mcap_map, index_sets, as_of: date | None = None):
    """Use one session calendar. A missing close is null, never interpolated."""
    stocks = {}
    dates = set()
    for symbol in mcap_map:
        bars = load_cached_bars(symbol, MCAP_OHLCV_DIR)
        if as_of:
            bars = [bar for bar in bars if bar.trade_date <= as_of]
        if bars:
            stocks[symbol] = bars
            dates.update(b.trade_date for b in bars[-HISTORY:])

    if not dates:
        raise ValueError("No cached market prices available")
    calendar = sorted(dates)[-HISTORY:]
    session = calendar[-1]
    names = company_names()
    breadth = {day: dict(advances=0, declines=0, high_volume=0, breakouts=0)
               for day in calendar[-BREADTH_DAYS:]}
    rows = []
    for symbol, bars in stocks.items():
        last = bars[-1]
        if last.trade_date != session or last.close <= 0:
            continue
        latest_signals = signals(bars, len(bars) - 1)
        for i in range(max(0, len(bars) - BREADTH_DAYS), len(bars)):
            day = bars[i].trade_date
            if day not in breadth:
                continue
            flags = signals(bars, i)
            for key, matched in flags.items():
                breadth[day][key] += int(matched)

        streak = 0
        for bar in reversed(bars):
            if _rvol(bar) <= 1:
                break
            streak += 1
        closes = {b.trade_date: b.close for b in bars[-HISTORY:]}
        previous = bars[-2].close if len(bars) >= 2 else None
        rows.append({
            "symbol": symbol,
            "company_name": names.get(symbol, ""),
            "indices": [key for key, members in index_sets.items() if symbol in members],
            "mcap_cr": round(mcap_map[symbol], 1),
            "open": last.open, "high": last.high, "low": last.low, "close": last.close,
            "volume": last.volume,
            "turnover_cr": round(last.close * last.volume / 1e7, 2),
            "chg_pct": round((last.close / previous - 1) * 100, 4) if previous else None,
            "rvol": round(_rvol(last), 4) if last.avg_vol20 or last.rvol_100 is not None else None,
            "streak": streak,
            "signals": [key for key, matched in latest_signals.items() if matched],
            "history": [closes.get(day) for day in calendar],
        })

    payload = {
        "trade_date": session.isoformat(),
        "dates": [day.isoformat() for day in calendar],
        "breadth": list(breadth.values()),
        "stocks": rows,
    }
    output.write_text(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Prepared {len(rows)} market rows for {session} -> {output}")


if __name__ == "__main__":
    # Rebuild only the chart data offline, without running the daily scanner or live monitor.
    index_sets = {}
    for size in (50, 100, 200, 500):
        path = config.DATA_DIR / "indices" / f"nifty{size}.csv"
        if path.exists():
            with path.open(encoding="utf-8-sig") as stream:
                index_sets[f"NIFTY{size}"] = {r["Symbol"].strip() for r in csv.DictReader(stream)}
    with MCAP_CSV_PATH.open(encoding="utf-8-sig") as stream:
        mcap_map = {r["Symbol"]: float(r["Market_Cap_Cr"]) for r in csv.DictReader(stream)}
    build_market_snapshot(config.BASE_DIR / "docs/data/market.json", mcap_map, index_sets)
