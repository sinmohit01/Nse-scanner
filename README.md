# NSE Bulk Deal Institutional Swing Scanner & Backtester

Rule-based Python scanner aur event-driven historical backtester for the **NSE Bulk Deal Smart-Money Swing Strategy**. Pure Python standard library par chalta hai (zero mandatory pip installs).

## Folder Structure

- `config.py` — Strategy rules, HFT/jobber exclusion list, institutional buyer keywords, technical filters, aur risk parameters.
- `nse_bulk_fetcher.py` — Live NSE Bulk Deals API fetcher + official NSE CSV loader.
- `ohlcv_fetcher.py` — Daily NSE OHLCV fetcher (`<SYMBOL>.NS` via Yahoo Finance v8 API) with local CSV cache (`data/ohlcv/`) aur technical indicators (`10-EMA`, `20-EMA`, `50-SMA`, `200-SMA`, `20D Avg Volume/Turnover`).
- `filters.py` — Same-day HFT/jobber flipper elimination, competing sell-conflict filter, institutional conviction scoring (0–100), aur deal-day technical validation.
- `scanner.py` — Daily post-market scanner (6:30–8:00 PM IST) jo actionable `output/daily_watchlist_YYYY-MM-DD.csv` generate karta hai.
- `backtester.py` — Multi-month portfolio backtester with T+1 to T+5 Breakout/Retest entries, Stop Loss, +14% 50% partial booking, 10-EMA runner trail, 12-day time stop, aur monthly return breakdown (`output/backtest_trades.csv`, `output/monthly_returns.csv`).
- `demo_data.py` — Offline synthetic dataset generator for quick verification.

## Quick Start

### 1. Offline Demo Test (No Internet Needed)
```bash
python3 scanner.py --demo
python3 backtester.py --demo
```

### 2. Live Daily Scan (Post-Market)
```bash
# Optional: For reliable live NSE API access (bypasses Akamai TLS check)
pip3 install -r requirements.txt

python3 scanner.py
```

### 3. Live Historical Backtest (NSE API or Official NSE CSV)
Option A — Direct NSE API:
```bash
python3 backtester.py --from 01-05-2026 --to 26-11-2026 --capital 500000
```

Option B — Official NSE CSV (Most Reliable):
1. Download Bulk Deals CSV from `https://www.nseindia.com/report-detail/display-bulk-and-block-deals` (select 1M / 3M / 6M / Custom date range).
2. Save the CSV file(s) inside `data/bulk_deals/`.
3. Run:
```bash
python3 backtester.py --csv data/bulk_deals/ --capital 500000
python3 scanner.py --csv data/bulk_deals/
```

## AMX daily website update

The target is to publish the closing scan by 9 PM IST on trading days. The daily workflow requests weekday runs at 5:42, 6:12, 6:42, 7:12 and 8:12 PM IST, with a recovery check at 9:12 PM. GitHub can delay scheduled starts. Each run checks the latest commit on main and skips a completed session.

- A missing NSE Bhavcopy leaves the last trading date on the site. The next scheduled check tries again.
- Until 7:30 PM, the scan also waits for the bulk file. After that, the closing scan can publish first. A later run can add the missing deals with their actual date.
- The publication check requires matching dates for the market, strategy and IPO files and a snapshot of the day's breakout history. Open tabs detect a new scan through the existing quote feed.
- For recovery, use **Actions → Daily NSE 100D RVOL Screener → Run workflow** on main during the weekday evening window. This also permits rebuilding an already published session.
